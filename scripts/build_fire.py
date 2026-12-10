"""Satellite fire activity for the Liberia El Nino platform (NASA FIRMS, VIIRS 375 m active fire detections).
Usage:
  python3 -I build_fire.py OUTDIR            daily: last 7 days of detections, by county and district, against normal
  python3 -I build_fire.py OUTDIR baseline   once: build the 2012-2025 normal from FIRMS yearly country files
Writes fire_areas.json, fire_points.json, fire_daily.json (rolling archive) and fire_status.json; baseline mode writes fire_baseline.json.
Detections are fires burning at the time of a satellite pass. In Liberia most are farm clearing, so this is fire activity, not wildfire damage.
The normal comes from VIIRS S-NPP (2012-2025); current detections from VIIRS NOAA-20, the same instrument type, for a like-for-like count."""
import sys, io, csv, json, datetime, urllib.request, statistics, collections
from shapely.geometry import shape, Point
from shapely.prepared import prep
OUT = sys.argv[1]; MODE = sys.argv[2] if len(sys.argv) > 2 else "daily"
UA = {"User-Agent": "Mozilla/5.0 (Liberia EPA El Nino platform)"}
BBOX = (-11.6, 4.2, -7.3, 8.6)
F = "https://firms.modaps.eosdis.nasa.gov"
NRT = [F + "/data/active_fire/noaa-20-viirs-c2/csv/J1_VIIRS_C2_Northern_and_Central_Africa_7d.csv",
       F + "/data/active_fire/noaa-20-viirs-c2/csv/J1_VIIRS_C2_Global_7d.csv"]
YEARLY = F + "/data/country/viirs-snpp/{y}/viirs-snpp_{y}_Liberia.csv"
now = datetime.datetime.now(datetime.timezone.utc)
status = {"run": now.strftime("%Y-%m-%dT%H:%MZ"), "mode": MODE, "notes": []}
def save(name, obj): json.dump(obj, open(f"{OUT}/{name}", "w"), ensure_ascii=False, separators=(",", ":"))
def get_csv(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=300) as r:
        return list(csv.DictReader(io.StringIO(r.read().decode("utf-8", "ignore"))))
cty = [(f["properties"]["county"], prep(shape(f["geometry"]))) for f in json.load(open(f"{OUT}/counties.json"))["features"]]
dst = [(f["properties"]["county"], f["properties"]["district"], prep(shape(f["geometry"]))) for f in json.load(open(f"{OUT}/districts.json"))["features"]]
def locate(lon, lat):
    if not (BBOX[0] <= lon <= BBOX[2] and BBOX[1] <= lat <= BBOX[3]): return None
    p = Point(lon, lat)
    for c, d, g in dst:
        if g.contains(p): return c, d
    for c, g in cty:
        if g.contains(p): return c, ""
    return None
def week(d): return min(d.timetuple().tm_yday // 7, 51)   # 52 weeks; the 7 days ending on date d
def finish(code=0):
    save("fire_status.json", status); print(json.dumps(status)); sys.exit(code)

if MODE == "baseline":
    # daily counts per area for each year, then 7-day totals ending on each day, grouped by week of year
    per = collections.defaultdict(lambda: collections.defaultdict(int))   # key -> date -> n
    years = []
    for y in range(2012, 2026):
        try: rows = get_csv(YEARLY.format(y=y))
        except Exception as e: status["notes"].append(f"{y}: {e}"); continue
        years.append(y); n = 0
        for r in rows:
            if r.get("confidence", "").lower() in ("l", "low"): continue
            loc = locate(float(r["longitude"]), float(r["latitude"]))
            if not loc: continue
            per["county:" + loc[0]][r["acq_date"]] += 1
            if loc[1]: per["district:" + loc[0] + ":" + loc[1]][r["acq_date"]] += 1
            n += 1
        status["notes"].append(f"{y}: {n} detections in Liberia")
    if len(years) < 8: status["error"] = "too few years downloaded for a normal"; finish(1)
    base = {}
    for key, days in per.items():
        wk = collections.defaultdict(list)
        for y in years:
            d0 = datetime.date(y, 1, 7)
            while d0.year == y:
                tot = sum(days.get((d0 - datetime.timedelta(days=i)).isoformat(), 0) for i in range(7))
                wk[week(d0)].append(tot); d0 += datetime.timedelta(days=1)
        rowz = []
        for w in range(52):
            v = sorted(wk.get(w, [0]))
            q = lambda p: v[min(len(v) - 1, int(round(p * (len(v) - 1))))]
            rowz.append([round(statistics.median(v), 1), q(0.8), q(0.95)])
        base[key] = rowz
    save("fire_baseline.json", {"years": years, "sensor": "VIIRS S-NPP 375 m", "weeks": "7-day totals ending in each week of the year; [median, 80th percentile, 95th percentile]", "areas": base})
    status["baseline_years"] = years; finish()

# ---- daily ----
rows = None
for u in NRT:
    try: rows = get_csv(u); status["source"] = u; break
    except Exception as e: status["notes"].append(f"{u}: {e}")
if rows is None: status["error"] = "no FIRMS file could be downloaded"; finish(1)
try: base = json.load(open(f"{OUT}/fire_baseline.json"))
except Exception: base = None; status["notes"].append("no baseline yet: levels need fire_baseline.json")
pts = {}
for r in rows:
    if r.get("confidence", "").lower() in ("l", "low"): continue
    lon, lat = float(r["longitude"]), float(r["latitude"])
    loc = locate(lon, lat)
    if not loc: continue
    k = (round(lat, 4), round(lon, 4), r["acq_date"], r["acq_time"])
    pts[k] = {"lat": round(lat, 4), "lon": round(lon, 4), "date": r["acq_date"], "time": r["acq_time"], "frp": float(r.get("frp") or 0), "county": loc[0], "district": loc[1]}
pts = sorted(pts.values(), key=lambda p: (p["date"], p["time"]))
last = max((p["date"] for p in pts), default=now.date().isoformat())
end = datetime.date.fromisoformat(last); start = end - datetime.timedelta(days=6)
pts = [p for p in pts if p["date"] >= start.isoformat()]
# rolling daily archive (keeps a history the site can build on)
try: arch = json.load(open(f"{OUT}/fire_daily.json"))
except Exception: arch = []
fresh = collections.Counter((p["date"], p["county"], p["district"]) for p in pts)
keep = {(a["date"], a["county"], a["district"]): a["n"] for a in arch if a["date"] < start.isoformat()}
keep.update(fresh)
cut = (end - datetime.timedelta(days=400)).isoformat()
save("fire_daily.json", [{"date": d, "county": c, "district": s, "n": n} for (d, c, s), n in sorted(keep.items()) if d >= cut])
wk = week(end)
def area_row(level, county, district, n7):
    key = f"{level}:{county}" + (f":{district}" if district else "")
    b = base["areas"].get(key) if base else None
    med, p80, p95 = (b[wk] if b else [None, None, None])
    if base is None: lv = "No data"
    elif n7 > (p95 or 0) and n7 >= 10: lv = "Warning"
    elif n7 > (p80 or 0) and n7 >= 5: lv = "Watch"
    else: lv = "Low"
    return {"key": key, "level": level, "county": county, "district": district, "fires_7d": n7, "normal_7d": med, "p80_7d": p80, "p95_7d": p95,
            "fire_level": lv, "period_start": start.isoformat(), "period_end": end.isoformat()}
cc = collections.Counter(p["county"] for p in pts); dc = collections.Counter((p["county"], p["district"]) for p in pts)
areas = [area_row("county", c, "", cc.get(c, 0)) for c, _ in cty] + [area_row("district", c, d, dc.get((c, d), 0)) for c, d, _ in dst]
save("fire_areas.json", areas)
save("fire_points.json", [{k: p[k] for k in ("lat", "lon", "date", "frp", "county", "district")} for p in pts])
status.update({"period": [start.isoformat(), end.isoformat()], "detections": len(pts),
               "counties": {lv: sorted(r["county"] for r in areas if r["level"] == "county" and r["fire_level"] == lv) for lv in ("Warning", "Watch")}})
finish()
