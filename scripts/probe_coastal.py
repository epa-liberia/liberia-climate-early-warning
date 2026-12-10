"""Look up the World Bank West Africa coastal database (dataset 0061332, CC BY 4.0) and list what its download holds.
Usage: python3 -I probe_coastal.py OUTDIR WORKDIR
Writes OUTDIR/coastal_probe.json: the catalog's resource links and the file list inside the zip (no data is kept)."""
import sys, json, zipfile, urllib.request, datetime
OUT, WORK = sys.argv[1], sys.argv[2]
UA = {"User-Agent": "Mozilla/5.0 (Liberia EPA El Nino platform)"}
res = {"run": datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ"), "tries": []}
def get(u, t=120):
    with urllib.request.urlopen(urllib.request.Request(u, headers=UA), timeout=t) as r: return r.read()
links = []
for u in ["https://datacatalogapi.worldbank.org/ddhxext/DatasetView?dataset_unique_id=0061332",
          "https://datacatalogapi.worldbank.org/ddhxext/DatasetDownload?dataset_unique_id=0061332"]:
    try:
        raw = get(u).decode("utf-8", "ignore"); res["tries"].append({"url": u, "ok": True, "head": raw[:3000]})
        def walk(o):
            if isinstance(o, dict):
                for k, v in o.items():
                    if isinstance(v, str) and v.startswith("http") and any(x in v.lower() for x in (".zip", "download", "ddh-openapi", "resource")): links.append(v)
                    else: walk(v)
            elif isinstance(o, list):
                for v in o: walk(v)
        try: walk(json.loads(raw))
        except Exception: pass
    except Exception as e: res["tries"].append({"url": u, "ok": False, "error": repr(e)})
res["links"] = sorted(set(links))
for u in res["links"]:
    if ".zip" not in u.lower(): continue
    try:
        p = f"{WORK}/coastal.zip"; urllib.request.urlretrieve(u, p)
        z = zipfile.ZipFile(p); res["zip"] = {"url": u, "files": [(i.filename, i.file_size) for i in z.infolist()][:400]}
        break
    except Exception as e: res.setdefault("zip_errors", []).append({"url": u, "error": repr(e)})
json.dump(res, open(f"{OUT}/coastal_probe.json", "w"), indent=1); print(json.dumps(res)[:3000])
