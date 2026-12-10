"""Build FAO ASIS drought files for the Liberia El Nino platform.
Usage: python3 -I build_fao.py OUTDIR
Writes fao_county.json, fao_rain.json, fao_asi_annual.json, county_watch.json."""
import sys, io, csv, json, urllib.request, collections, datetime
OUT = sys.argv[1]
B = "https://www.fao.org/giews/earthobservation/asis/data/country/LBR/"
def rows(path):
    req = urllib.request.Request(B + path, headers={"User-Agent": "Mozilla/5.0 (Liberia EPA El Nino platform)"})
    with urllib.request.urlopen(req, timeout=180) as r: txt = r.read().decode("utf-8", "ignore")
    seen = set(); out = []
    for x in csv.DictReader(io.StringIO(txt)):
        x = {k.strip(): (v or "").strip() for k, v in x.items() if k}
        key = tuple(x.items())
        if key in seen: continue
        seen.add(key); out.append(x)
    return out
num = lambda v: None if v in ("", None) else float(v)
asi = rows("MAP_ASI/DATA/ASI_Dekad_Season1_data.csv")
vhi = rows("MAP_NDVI_ANOMALY/DATA/vhi_adm1_dekad_data.csv")
rain = rows("GRAPH_RAIN_AGRI/rain_adm1_data.csv")
ann = rows("MAP_ASI/DATA/ASI_AnnualSummary_Season1_data.csv")
def latest(rs, field="Data"):
    by = {}
    for r in rs:
        p = r["Province"]
        if p not in by or r["Date"] > by[p]["Date"]: by[p] = r
    return by
la, lv = latest(asi), latest(vhi)
year = max(r["Date"] for r in rain)[:4]
rain_y = [r for r in rain if r["Date"].startswith(year)]
last_date = max(r["Date"] for r in rain_y)
dates = sorted(set(r["Date"] for r in rain_y))
last3 = dates[-3:]
season_start = f"{year}-03-01"
def pct(a, b): return None if not b else round(100 * a / b)
# --- Standardized Precipitation Index (WMO-No. 1090, 2012; McKee et al. 1993) ---
# Gamma distribution fitted per county and calendar dekad on the WMO 1991-2020 normal period, zeros handled as a mixed distribution.
import math, statistics
BASE = (1991, 2020)
def _gser(a, x):
    s = t = 1.0 / a; ap = a
    for _ in range(500):
        ap += 1; t *= x / ap; s += t
        if abs(t) < abs(s) * 1e-12: break
    return s * math.exp(-x + a * math.log(x) - math.lgamma(a))
def _gcf(a, x):
    b = x + 1 - a; c = 1e300; d = 1 / b; h = d
    for i in range(1, 500):
        an = -i * (i - a); b += 2; d = an * d + b; d = d if abs(d) > 1e-300 else 1e-300
        c = b + an / c; c = c if abs(c) > 1e-300 else 1e-300; d = 1 / d; dl = d * c; h *= dl
        if abs(dl - 1) < 1e-12: break
    return 1 - math.exp(-x + a * math.log(x) - math.lgamma(a)) * h
def gamma_p(a, x): return 0.0 if x <= 0 else (_gser(a, x) if x < a + 1 else _gcf(a, x))
def spi_value(x, sample):
    nz = [v for v in sample if v > 0]
    if len(sample) < 25 or len(nz) < 10: return None
    q = 1 - len(nz) / len(sample); m = sum(nz) / len(nz)
    A = math.log(m) - sum(math.log(v) for v in nz) / len(nz)
    if A <= 0: return None
    al = (1 + math.sqrt(1 + 4 * A / 3)) / (4 * A); be = m / al
    H = q + (1 - q) * gamma_p(al, x / be)
    return round(statistics.NormalDist().inv_cdf(min(max(H, 1e-6), 1 - 1e-6)), 2)
def spi_latest(series, n):
    """series: list of (date, mm) for consecutive dekads, oldest first. SPI of the n-dekad total ending at the last dekad."""
    vals = [v for _, v in series]; ds = [d for d, _ in series]
    if len(vals) < n or any(v is None for v in vals[-n:]): return None, None
    end = ds[-1]; key = end[5:]
    sample = []
    for i in range(n - 1, len(vals)):
        if ds[i][5:] == key and BASE[0] <= int(ds[i][:4]) <= BASE[1]:
            w = vals[i - n + 1:i + 1]
            if all(v is not None for v in w): sample.append(sum(w))
    x = sum(vals[-n:]); return spi_value(x, sample), round(sum(sample) / len(sample)) if sample else None
by_prov = collections.defaultdict(dict)
for r in rain:
    v = num(r["Data"])
    if v is not None: by_prov[r["Province"]][r["Date"]] = v
all_dates = sorted(set(r["Date"] for r in rain))
county = []
for p in sorted(la):
    rr = [r for r in rain_y if r["Province"] == p]
    s = sum(num(r["Data"]) for r in rr if r["Date"] >= season_start); sl = sum(num(r["Data_long_term_Average"]) for r in rr if r["Date"] >= season_start)
    t = sum(num(r["Data"]) for r in rr if r["Date"] in last3); tl = sum(num(r["Data_long_term_Average"]) for r in rr if r["Date"] in last3)
    ser = [(d, by_prov[p].get(d)) for d in all_dates if d <= last_date] if p in by_prov else []
    spi1, _ = spi_latest(ser, 3); spi3, n90 = spi_latest(ser, 9)
    r90 = round(sum(v for _, v in ser[-9:])) if len(ser) >= 9 and all(v is not None for _, v in ser[-9:]) else None
    a = num(la[p]["Data"])
    level = "Warning" if a >= 25 else "Watch" if a >= 10 else "Low"
    county.append({"county": p, "asi_date": la[p]["Date"], "asi_pct": round(a, 1), "level": level,
                   "vhi": num(lv[p]["Data"]) if p in lv else None, "vhi_date": lv[p]["Date"] if p in lv else None,
                   "rain_season_mm": round(s), "rain_season_normal_mm": round(sl), "rain_season_pct": pct(s, sl),
                   "rain_30d_mm": round(t), "rain_30d_normal_mm": round(tl), "rain_30d_pct": pct(t, tl), "rain_to": last_date,
                   "spi1": spi1, "spi3": spi3, "rain_90d_mm": r90, "rain_90d_normal_mm": n90, "rain_90d_pct": pct(r90, n90) if r90 is not None else None})
rain_rows = [{"county": r["Province"], "date": r["Date"], "rain_mm": round(num(r["Data"]), 1), "normal_mm": round(num(r["Data_long_term_Average"]), 1)}
             for r in sorted(rain_y, key=lambda r: (r["Province"], r["Date"]))]
ann_rows = [{"county": r["PROVINCE"], "year": int(r["YEAR"]), "asi_pct": round(num(r["DATA"]), 1)} for r in ann if r["PROVINCE"] and r["DATA"]]
ann_rows.sort(key=lambda r: (r["county"], r["year"]))
FLOOD_WATCH = {"Grand Cape Mount", "Bomi", "Montserrado", "Gbarpolu"}
# Dryness: Standardized Precipitation Index (SPI), the WMO-recommended drought index, from FAO's rainfall series (1991-2020 normal).
# SPI-1 = last 30 days (3 dekads), SPI-3 = last 90 days (9 dekads). Levels follow WMO SPI classes and the European Drought
# Observatory's watch rule: Warning when SPI-3 <= -1.5 (severely dry or worse); Watch when SPI-3 <= -1.0 (moderately dry)
# or SPI-1 <= -2.0 (extremely dry month); otherwise Low. In the dry season (normal 90-day rain under 150 mm) a rain
# shortfall is not a drought signal, so the level is "Dry season". FAO's Agricultural Stress Index only covers cropland,
# so it is a separate crop-stress level.
DRY_SEASON_MM = 150
def dry_level(c):
    s1, s3, n90 = c["spi1"], c["spi3"], c["rain_90d_normal_mm"]
    if s3 is None or s1 is None: return "No data"
    if n90 is not None and n90 < DRY_SEASON_MM: return "Dry season"
    return "Warning" if s3 <= -1.5 else "Watch" if s3 <= -1.0 or s1 <= -2.0 else "Low"
def spi_word(v): return "extremely dry" if v <= -2 else "severely dry" if v <= -1.5 else "moderately dry" if v <= -1 else "near normal" if v < 1 else "wet"
watch = []
for c in county:
    p = c["county"]
    dl = dry_level(c)
    dry_basis = ("FAO publishes no rainfall series for this county, so dryness can't be assessed from rainfall; see crop stress."
                 if dl == "No data" else
                 f"Standardized Precipitation Index (FAO satellite rainfall, 1991–2020 normal) to {c['rain_to']}: last 90 days SPI {c['spi3']:+.2f} ({spi_word(c['spi3'])}; {c['rain_90d_mm']} mm, {c['rain_90d_pct']}% of normal), "
                 f"last 30 days SPI {c['spi1']:+.2f} ({spi_word(c['spi1'])}; {c['rain_30d_pct']}% of normal). "
                 + ("Normal 90-day rain here is under 150 mm (dry season), so a shortfall is not treated as drought. " if dl == "Dry season" else "")
                 + "Warning: 90-day SPI -1.5 or lower. Watch: 90-day SPI -1.0 or lower, or 30-day SPI -2.0 or lower (WMO SPI classes).")
    watch.append({"county": p, "dryness": dl, "dryness_basis": dry_basis,
      "crop_stress": c["level"],
      "crop_stress_basis": f"FAO Agricultural Stress Index: {c['asi_pct']:g}% of cropland under drought stress (10 days to {c['asi_date']}). Covers cropland only, not forest or other land. Warning at 25% or more, Watch at 10–25%.",
      "flood": "Watch" if p in FLOOD_WATCH else "Low",
      "flood_basis": ("Heavy rain forecast for parts of western Liberia (NOAA/FEWS NET, 29 Oct–4 Nov) and AGRHYMET's coastal excess-rain signal." if p in FLOOD_WATCH else "No heavy-rain signal in current bulletins."),
      "heat": "Watch", "heat_basis": "Warmer-than-normal temperatures forecast across West Africa (AGRHYMET Aug–Oct update).",
      "confidence": "Dryness medium (satellite rainfall, SPI); crop stress high (FAO index); flood and heat low"})
json.dump(county, open(f"{OUT}/fao_county.json", "w"), ensure_ascii=False)
json.dump(rain_rows, open(f"{OUT}/fao_rain.json", "w"), ensure_ascii=False)
json.dump(ann_rows, open(f"{OUT}/fao_asi_annual.json", "w"), ensure_ascii=False)
json.dump(watch, open(f"{OUT}/county_watch.json", "w"), ensure_ascii=False)
print("asi", max(c["asi_date"] for c in county), "rain", last_date, "counties", len(county), "rain rows", len(rain_rows), "annual", len(ann_rows))
