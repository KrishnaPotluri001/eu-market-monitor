#!/usr/bin/env python3
"""Fetch free market data for the European Manufacturing Market Monitor.

Sources (all free, attribute them on the site):
  - World Bank Commodity Price Data "Pink Sheet" (CC BY 4.0), monthly, USD
  - ECB euro reference rates (EUR/USD monthly average)
  - Eurostat producer prices (sts_inpp_m), steel NACE C241, via DBnomics
  - IMF PortWatch daily chokepoint transits (ArcGIS REST)
Each source is fetched independently: if one fails, its previous data is kept.
"""
import datetime as dt, io, json, os, pathlib, re, sys
import pandas as pd, requests

OUT = pathlib.Path(__file__).parent / "data" / "data.json"
UA = {"User-Agent": "eu-market-monitor/0.1 (open data dashboard)"}
METALS = {"aluminum": "Aluminium", "copper": "Copper", "iron ore": "Iron ore", "lead": "Lead",
          "nickel": "Nickel", "tin": "Tin", "zinc": "Zinc", "rubber": "Rubber", "platinum": "Platinum"}
STEEL_GEOS = ["EU27_2020", "DE", "FR", "IT", "ES", "BE", "NL"]
CHOKES = {"suez": "Suez Canal", "bab el": "Bab el-Mandeb", "good hope": "Cape of Good Hope",
          "panama": "Panama Canal", "malacca": "Strait of Malacca", "hormuz": "Strait of Hormuz"}
ARC = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/"
FROM_YM = "2005-01"


def get(url, **kw):
    r = requests.get(url, headers=UA, timeout=120, **kw)
    r.raise_for_status()
    return r


def fx():
    """USD per EUR, monthly average, keyed 'YYYY-MM'."""
    txt = get("https://data-api.ecb.europa.eu/service/data/EXR/M.USD.EUR.SP00.A",
              params={"format": "csvdata", "startPeriod": "2000-01"}).text
    df = pd.read_csv(io.StringIO(txt))
    return {str(t): float(v) for t, v in zip(df["TIME_PERIOD"], df["OBS_VALUE"])}


def pink_sheet(rates):
    url = os.environ.get("PINK_SHEET_URL")
    if not url:
        html = get("https://www.worldbank.org/en/research/commodity-markets").text
        m = re.search(r'https://thedocs\.worldbank\.org/[^"\'\s>]+CMO-Historical-Data-Monthly\.xlsx', html)
        if not m:
            raise RuntimeError("Pink Sheet link not found on page; set env PINK_SHEET_URL manually")
        url = m.group(0)
    raw = pd.read_excel(io.BytesIO(get(url).content), sheet_name="Monthly Prices", header=None)
    pat = r"\d{4}M\d{2}"
    first = next(i for i, v in enumerate(raw[0]) if re.fullmatch(pat, str(v).strip()))
    units_i = next(i for i in range(first - 1, max(first - 6, -1), -1)
                   if raw.iloc[i, 1:].astype(str).str.startswith("(").sum() > 3)
    names_i = next(i for i in range(units_i - 1, -1, -1) if raw.iloc[i, 1:].notna().sum() > 3)
    out = {}
    for key, label in METALS.items():
        col = next((c for c in range(1, raw.shape[1])
                    if str(raw.iloc[names_i, c]).strip().lower().startswith(key)), None)
        if col is None:
            print("Pink Sheet column not found:", label, file=sys.stderr)
            continue
        unit = str(raw.iloc[units_i, col]).strip("() ")
        rows = []
        for i in range(first, len(raw)):
            d = str(raw.iloc[i, 0]).strip()
            v = pd.to_numeric(raw.iloc[i, col], errors="coerce")
            if not re.fullmatch(pat, d) or pd.isna(v):
                continue
            ym = f"{d[:4]}-{d[5:]}"
            if ym < FROM_YM:
                continue
            r = rates.get(ym)
            rows.append([ym, round(float(v), 2), round(float(v) / r, 2) if r else None])
        out[label] = {"unit": unit, "series": rows}
    if not out:
        raise RuntimeError("no metals parsed")
    return out


def steel():
    out = {}
    for g in STEEL_GEOS:
        try:
            j = get(f"https://api.db.nomics.world/v22/series/Eurostat/sts_inpp_m/M.PRC_PRR.C241.NSA.I21.{g}",
                    params={"observations": 1}).json()
            d = j["series"]["docs"][0]
            out[g] = [[p, v] for p, v in zip(d["period"], d["value"])
                      if isinstance(v, (int, float)) and p >= FROM_YM]
        except Exception as e:
            print("steel", g, e, file=sys.stderr)
    if not out:
        raise RuntimeError("no steel series")
    return out


def arc(table, params):
    rows, off = [], 0
    while True:
        j = get(ARC + table + "/FeatureServer/0/query",
                params={**params, "f": "json", "resultOffset": off, "resultRecordCount": 1000}).json()
        feats = j.get("features", [])
        rows += [f["attributes"] for f in feats]
        if not feats or (len(feats) < 1000 and not j.get("exceededTransferLimit")):
            return rows
        off += len(feats)


def chokepoints():
    meta = arc("PortWatch_chokepoints_database", {"where": "1=1", "outFields": "portid,portname"})
    ids = {}
    for m in meta:
        for key, label in CHOKES.items():
            if key in str(m["portname"]).lower():
                ids[m["portid"]] = label
    if not ids:
        raise RuntimeError("no chokepoints matched")
    where = "(" + " OR ".join(f"portid = '{i}'" for i in ids) + ") AND date >= timestamp '2023-01-01 00:00:00'"
    rows = arc("Daily_Chokepoints_Data", {"where": where, "outFields": "date,portid,n_total,n_container",
                                          "orderByFields": "date"})
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["date"], unit="ms")
    df["name"] = df["portid"].map(ids)
    out = {}
    for name, g in df.groupby("name"):
        base = g[g["date"] < "2023-11-01"][["n_total", "n_container"]].mean()
        wk = g.set_index("date")[["n_total", "n_container"]].resample("W").mean().dropna()
        out[name] = {"baseline": {"n_total": round(float(base["n_total"]), 2),
                                  "n_container": round(float(base["n_container"]), 2)},
                     "series": [[d.strftime("%Y-%m-%d"), round(r.n_total, 1), round(r.n_container, 1)]
                                for d, r in wk.iterrows()]}
    return out


def main():
    old = json.loads(OUT.read_text()) if OUT.exists() else {}
    new = {**old, "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    new.pop("demo", None)
    ok = 0

    def step(name, fn):
        nonlocal ok
        try:
            new[name] = fn()
            ok += 1
            print("ok  ", name)
        except Exception as e:
            print("FAIL", name, "-", e, file=sys.stderr)

    rates = {}
    try:
        rates = fx()
        new["eur_usd"] = rates[max(rates)]
        print("ok   fx")
    except Exception as e:
        print("FAIL fx -", e, file=sys.stderr)
    if rates:
        step("metals", lambda: pink_sheet(rates))
    step("steel_ppi", steel)
    step("chokepoints", chokepoints)
    if not ok:
        sys.exit("Nothing could be fetched; data file left unchanged")
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(new, separators=(",", ":")))


if __name__ == "__main__":
    main()
