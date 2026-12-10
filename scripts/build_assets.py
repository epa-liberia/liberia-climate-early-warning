"""Elements at risk in Liberia's river flood zones: infrastructure from OpenStreetMap and building footprints from Overture Maps.
Usage: python3 -I build_assets.py DATADIR WORKDIR
DATADIR holds flood_map.json (JRC flood zones on the platform grid), counties.json, districts.json, clans.json; WORKDIR is scratch space.
Writes DATADIR/assets_areas.json (counts per county, district, clan: total and inside the 1-in-10, 100 and 500-year flood zones),
DATADIR/assets_points.json (facilities inside a flood zone, for the map) and DATADIR/assets_status.json.
The flood grid is the platform's display grid (about 280 m cells, the deepest class in each cell), so this is a screening count:
it can include assets near, not in, a flooded cell. Mapped assets only: OpenStreetMap coverage in Liberia is uneven."""
import sys, io, json, base64, math, datetime, subprocess, urllib.request, collections, numpy as np
from PIL import Image
from rasterio import features
from affine import Affine
DATA, WORK = sys.argv[1], sys.argv[2]
now = datetime.datetime.now(datetime.timezone.utc)
status = {"run": now.strftime("%Y-%m-%dT%H:%MZ"), "notes": []}
def save(name, obj): json.dump(obj, open(f"{DATA}/{name}", "w"), ensure_ascii=False, separators=(",", ":"))
# ---- flood grid ----
fm = json.load(open(f"{DATA}/flood_map.json"))
x0, y0, x1, y1 = fm["bbox"]; W, H = fm["width"], fm["height"]
T = Affine((x1 - x0) / W, 0, x0, 0, -(y1 - y0) / H, y1)
def grid(img):  # palette PNG: index = depth class (0 none, 1-4 depth, 5 permanent water)
    a = np.asarray(Image.open(io.BytesIO(base64.b64decode(img.split(",", 1)[1]))))
    assert a.shape == (H, W), a.shape
    return a
ZONE = {rp: grid(fm["images"][str(rp)]) for rp in (10, 100, 500)}
for rp in ZONE: ZONE[rp] = np.where(ZONE[rp] == 5, 0, ZONE[rp])   # permanent water is not a flood zone
# ---- area grids (county, district, clan ids on the same grid) ----
def idgrid(fn, keyf):
    fs = json.load(open(f"{DATA}/{fn}"))["features"]; keys = [keyf(f["properties"]) for f in fs]
    g = features.rasterize([(f["geometry"], i + 1) for i, f in enumerate(fs)], out_shape=(H, W), transform=T, fill=0, dtype="int32", all_touched=False)
    return g, keys
CG, CK = idgrid("counties.json", lambda p: "county:" + p["county"])
DG, DK = idgrid("districts.json", lambda p: "district:" + p["county"] + ":" + p["district"])
LG, LK = idgrid("clans.json", lambda p: "clan:" + p["county"] + ":" + p["district"] + ":" + str(p["clan_id"]))
def cell(lon, lat):
    c, r = ~T * (lon, lat); c, r = int(c), int(r)
    return (r, c) if 0 <= r < H and 0 <= c < W else None
def keys_at(rc):
    r, c = rc; out = []
    for g, K in ((CG, CK), (DG, DK), (LG, LK)):
        v = g[r, c]
        if v: out.append(K[v - 1])
    return out
def zones_at(rc):
    r, c = rc; return {rp: int(ZONE[rp][r, c]) for rp in (10, 100, 500)}
# ---- accumulators ----
CATS = ["buildings", "health", "schools", "bridges", "substations", "telecom", "power_towers", "roads_main_km", "roads_local_km", "power_lines_km"]
acc = collections.defaultdict(lambda: collections.defaultdict(float))
def add(cat, lon, lat, amount=1.0):
    rc = cell(lon, lat)
    if not rc: return None
    ks = keys_at(rc)
    if not ks: return None
    z = zones_at(rc)
    for k in ks:
        acc[k][cat] += amount
        for rp in (10, 100, 500):
            if z[rp]: acc[k][f"{cat}_rp{rp}"] += amount
    return z, ks
points = []
# ---- OpenStreetMap ----
PBF = sys.argv[3] if len(sys.argv) > 3 else f"{WORK}/liberia-latest.osm.pbf"   # optional local file, for testing
try:
    if len(sys.argv) <= 3: urllib.request.urlretrieve("https://download.geofabrik.de/africa/liberia-latest.osm.pbf", PBF)
    import osmium
    MAIN = {"motorway", "trunk", "primary", "secondary", "tertiary", "motorway_link", "trunk_link", "primary_link", "secondary_link", "tertiary_link"}
    LOCAL = {"unclassified", "residential", "living_street", "service", "track"}
    def seg_km(a, b): return math.hypot((b[0] - a[0]) * 111.32 * math.cos(math.radians((a[1] + b[1]) / 2)), (b[1] - a[1]) * 111.32)
    def along(coords, cat):
        # sample each segment every ~100 m and credit the length to the cell under each sample
        for a, b in zip(coords, coords[1:]):
            L = seg_km(a, b); n = max(1, int(L / 0.1))
            for i in range(n):
                t = (i + 0.5) / n; add(cat, a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t, L / n)
    def kind(tags):
        a = tags.get("amenity", ""); hc = tags.get("healthcare", ""); mm = tags.get("man_made", ""); pw = tags.get("power", "")
        if a in ("hospital", "clinic", "doctors") or hc in ("hospital", "clinic", "centre", "doctor", "health_post", "birthing_centre"): return "health"
        if a in ("school", "college", "university", "kindergarten"): return "schools"
        if pw == "substation": return "substations"
        if pw == "tower": return "power_towers"
        if mm in ("mast", "tower", "communications_tower") and (tags.get("tower:type") == "communication" or any(k.startswith("communication") for k in tags.keys()) or mm == "communications_tower"): return "telecom"
        if tags.get("telecom") in ("exchange", "data_center"): return "telecom"
        return None
    LABEL = {"health": "Health facility", "schools": "School", "substations": "Substation", "telecom": "Telecom tower", "bridges": "Bridge"}
    class H_(osmium.SimpleHandler):
        def __init__(s): super().__init__(); s.osm_buildings = 0
        def feature(s, k, lon, lat, tags):
            r = add(k, lon, lat)
            if r and k in LABEL and any(r[0].values()):
                z = r[0]; points.append({"type": k, "name": tags.get("name", "")[:80], "lon": round(lon, 5), "lat": round(lat, 5),
                                         "county": r[1][0].split(":", 1)[1], "district": r[1][1].split(":")[2] if len(r[1]) > 1 else "",
                                         "rp10": z[10], "rp100": z[100], "rp500": z[500]})
        def node(s, n):
            if not n.tags or not n.location.valid(): return
            k = kind(n.tags)
            if k: s.feature(k, n.location.lon, n.location.lat, n.tags)
        def way(s, w):
            t = w.tags
            try: coords = [(nd.lon, nd.lat) for nd in w.nodes if nd.location.valid()]
            except Exception: return
            if len(coords) < 1: return
            if "building" in t: s.osm_buildings += 1
            hw = t.get("highway", ""); pw = t.get("power", "")
            if hw in MAIN: along(coords, "roads_main_km")
            elif hw in LOCAL: along(coords, "roads_local_km")
            if hw and t.get("bridge") not in (None, "no") and len(coords) >= 2:
                m = coords[len(coords) // 2]; s.feature("bridges", m[0], m[1], t)
            if pw in ("line", "minor_line") and len(coords) >= 2: along(coords, "power_lines_km")
            k = kind(t)
            if k and k not in ("power_towers",):
                lon = sum(c[0] for c in coords) / len(coords); lat = sum(c[1] for c in coords) / len(coords)
                s.feature(k, lon, lat, t)
    h = H_(); h.apply_file(PBF, locations=True)
    status["osm"] = "Geofabrik liberia-latest.osm.pbf"; status["osm_buildings"] = h.osm_buildings
except Exception as e:
    status["error_osm"] = repr(e)
# ---- Buildings: Overture Maps (OpenStreetMap, Microsoft and Google footprints combined) ----
try:
    rel = subprocess.run(["aws", "s3", "ls", "--no-sign-request", "s3://overturemaps-us-west-2/release/"], capture_output=True, text=True, timeout=120).stdout
    rels = sorted(l.split()[-1].strip("/") for l in rel.splitlines() if l.strip().startswith("PRE"))
    release = rels[-1]
    import duckdb
    con = duckdb.connect(); con.execute("INSTALL httpfs; LOAD httpfs; SET s3_region='us-west-2';")
    q = f"""SELECT (bbox.xmin + bbox.xmax) / 2 AS lon, (bbox.ymin + bbox.ymax) / 2 AS lat
            FROM read_parquet('s3://overturemaps-us-west-2/release/{release}/theme=buildings/type=building/*', hive_partitioning=1)
            WHERE bbox.xmin > {x0} AND bbox.xmax < {x1} AND bbox.ymin > {y0} AND bbox.ymax < {y1}"""
    arr = con.execute(q).fetchnumpy()
    lon, lat = arr["lon"], arr["lat"]
    c, r = ~T * (lon, lat); c = c.astype(int); r = r.astype(int)
    ok = (r >= 0) & (r < H) & (c >= 0) & (c < W); r, c = r[ok], c[ok]
    for g, K in ((CG, CK), (DG, DK), (LG, LK)):
        ids = g[r, c]
        for rp in (None, 10, 100, 500):
            m = ids > 0 if rp is None else (ids > 0) & (ZONE[rp][r, c] > 0)
            cnt = np.bincount(ids[m], minlength=len(K) + 1)
            for i in np.nonzero(cnt)[0]:
                if i == 0: continue
                acc[K[i - 1]]["buildings" if rp is None else f"buildings_rp{rp}"] += float(cnt[i])
    status["buildings"] = f"Overture Maps {release}: {int(ok.sum())} footprints in the Liberia box"
except Exception as e:
    status["error_buildings"] = repr(e)
# ---- write ----
if not acc: status["error"] = "nothing counted"; save("assets_status.json", status); sys.exit(1)
rows = []
for K, lvl in ((CK, "county"), (DK, "district"), (LK, "clan")):
    for k in K:
        a = acc.get(k, {}); parts = k.split(":")
        row = {"key": k, "level": lvl, "county": parts[1], "district": parts[2] if len(parts) > 2 else "", "clan_id": parts[3] if len(parts) > 3 else ""}
        for cat in CATS:
            for suf in ("", "_rp10", "_rp100", "_rp500"):
                v = a.get(cat + suf, 0.0); row[cat + suf] = round(v, 1) if cat.endswith("_km") else int(round(v))
        rows.append(row)
save("assets_areas.json", rows)
points.sort(key=lambda p: (p["county"], p["type"], -p["rp10"], -p["rp100"]))
save("assets_points.json", points)
tot = {cat: sum(r[cat + "_rp100"] for r in rows if r["level"] == "county") for cat in CATS}
status.update({"in_rp100_zone": tot, "points": len(points)})
save("assets_status.json", status); print(json.dumps(status))
