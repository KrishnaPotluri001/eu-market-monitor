#!/usr/bin/env python3
"""Fetch free market data for the European Automotive Manufacturing Market Monitor."""
import datetime as dt, io, json, os, pathlib, re, sys
import pandas as pd, requests

OUT = pathlib.Path(__file__).parent / "data" / "data.json"
UA = {"User-Agent": "eu-market-monitor/0.4 (open data dashboard)"}

COMMODITIES = [
    ("aluminum", "Aluminium"), ("copper", "Copper"), ("iron ore", "Iron ore"),
    ("lead", "Lead"), ("nickel", "Nickel"), ("tin", "Tin"), ("zinc", "Zinc"),
    ("platinum", "Platinum"), ("silver", "Silver"), ("rubber, tsr20", "Rubber (TSR20)"),
    ("rubber, sgp/mys", "Rubber (RSS3)"), ("rubber", "Rubber (Natural)"),
    ("crude oil, brent", "Crude oil (Brent)"), ("natural gas, europe", "Natural gas (EU TTF)"),
    ("cotton", "Cotton"),
]
GEOS = ["EU27_2020", "DE", "FR", "IT", "ES", "BE", "NL", "PL", "CZ", "SK", "HU", "RO", "TR"]
FX_CURRENCIES = ["USD", "GBP", "TRY", "PLN", "CZK", "HUF", "RON", "JPY", "CNY", "KRW"]
CHOKES = {"suez": "Suez Canal", "bab el": "Bab el-Mandeb", "good hope": "Cape of Good Hope",
          "panama": "Panama Canal", "malacca": "Strait of Malacca", "hormuz": "Strait of Hormuz"}
ARC = "https://services9.arcgis.com/weJ1QsnbMYJlCHdG/arcgis/rest/services/"
FROM_YM = "2000-01"


def get(url, **kw):
    r = requests.get(url, headers=UA, timeout=120, **kw)
    r.raise_for_status()
    return r


def fx_all():
    monthly, latest = {}, {"EUR": 1.0}
    for cur in FX_CURRENCIES:
        try:
            txt = get(f"https://data-api.ecb.europa.eu/service/data/EXR/M.{cur}.EUR.SP00.A",
                      params={"format": "csvdata", "startPeriod": "2000-01"}).text
            df = pd.read_csv(io.StringIO(txt))
            s = {str(t): round(float(v), 5) for t, v in zip(df["TIME_PERIOD"], df["OBS_VALUE"])}
            monthly[cur] = s
            if s:
                latest[cur] = s[max(s)]
        except Exception as e:
            print("fx", cur, e, file=sys.stderr)
    try:
        rates = get("https://open.er-api.com/v6/latest/EUR").json().get("rates", {})
        for c in ["MAD", "EGP", "GBP", "TRY", "USD", "PLN", "CZK", "HUF", "RON", "JPY", "CNY", "KRW"]:
            if c in rates and (c not in latest or c in ("MAD", "EGP")):
                latest[c] = round(float(rates[c]), 5)
    except Exception as e:
        print("fx fallback", e, file=sys.stderr)
    return monthly, latest


def pink_sheet(usd_rates):
    url = os.environ.get("PINK_SHEET_URL")
    if not url:
        html = get("https://www.worldbank.org/en/research/commodity-markets").text
        m = re.search(r'https://thedocs\.worldbank\.org/[^"\'\s>]+CMO-Historical-Data-Monthly\.xlsx', html)
        if not m:
            raise RuntimeError("Pink Sheet link not found; set PINK_SHEET_URL env var")
        url = m.group(0)
    raw = pd.read_excel(io.BytesIO(get(url).content), sheet_name="Monthly Prices", header=None)
    pat = r"\d{4}M\d{2}"
    first = next(i for i, v in enumerate(raw[0]) if re.fullmatch(pat, str(v).strip()))
    units_i = next(i for i in range(first - 1, max(first - 6, -1), -1)
                   if raw.iloc[i, 1:].astype(str).str.startswith("(").sum() > 3)
    names_i = next(i for i in range(units_i - 1, -1, -1) if raw.iloc[i, 1:].notna().sum() > 3)
    out, used = {}, set()
    for needle, label in COMMODITIES:
        col = next((c for c in range(1, raw.shape[1])
                    if c not in used and needle in str(raw.iloc[names_i, c]).strip().lower()), None)
        if col is None:
            continue
        used.add(col)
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
            r = usd_rates.get(ym)
            rows.append([ym, round(float(v), 2), round(float(v) / r, 2) if r else None])
        if rows:
            out[label] = {"unit": unit, "series": rows}
    if not out:
        raise RuntimeError("no commodities parsed")
    return out


def dbn_series(code):
    j = get(f"https://api.db.nomics.world/v22/series/Eurostat/{code}", params={"observations": 1}).json()
    d = j["series"]["docs"][0]
    return [[p, round(float(v), 4)] for p, v in zip(d["period"], d["value"]) if isinstance(v, (int, float))]


def labour_lci():
    out = {}
    for g in GEOS:
        s = []
        for code in [f"lc_lci_r2_a/A.D1_D4_MD5.C.I20.{g}", f"lc_lci_r2_a/A.D1_D4_MD5.B-S_X_O.I20.{g}",
                     f"lc_lci_r2_q/Q.SCA.D1_D4_MD5.C.I20.{g}"]:
            try:
                s = dbn_series(code)
                if s:
                    break
            except Exception:
                continue
        if s:
            out["EU27" if g == "EU27_2020" else g] = [r for r in s if r[0] >= "1996"]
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
    ids = {m["portid"]: label for m in meta for key, label in CHOKES.items() if key in str(m["portname"]).lower()}
    if not ids:
        raise RuntimeError("no chokepoints matched")
    where = "(" + " OR ".join(f"portid = '{i}'" for i in ids) + ") AND date >= timestamp '2022-01-01 00:00:00'"
    rows = arc("Daily_Chokepoints_Data", {"where": where, "outFields": "date,portid,n_total,n_container", "orderByFields": "date"})
    df = pd.DataFrame(rows)
    df["date"] = pd.to_datetime(df["date"], unit="ms")
    df["name"] = df["portid"].map(ids)
    out = {}
    for name, g in df.groupby("name"):
        base = g[(g["date"] >= "2023-01-01") & (g["date"] < "2023-11-01")][["n_total", "n_container"]].mean()
        wk = g.set_index("date")[["n_total", "n_container"]].resample("W").mean().dropna()
        yr = g.assign(year=g["date"].dt.year).groupby("year")[["n_total", "n_container"]].mean()
        out[name] = {
            "baseline": {"n_total": round(float(base["n_total"]), 2), "n_container": round(float(base["n_container"]), 2)},
            "annual": {str(int(y)): round(float(r.n_total), 1) for y, r in yr.iterrows()},
            "series": [[d.strftime("%Y-%m-%d"), round(r.n_total, 1), round(r.n_container, 1)] for d, r in wk.iterrows()],
        }
    return out


def main():
    old = json.loads(OUT.read_text()) if OUT.exists() else {}
    new = {**old, "generated": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    new.pop("demo", None)
    ok = 0

    def step(name, fn):
        nonlocal ok
        try:
            res = fn()
            if res:
                new[name] = res
                ok += 1
                print("ok  ", name)
        except Exception as e:
            print("FAIL", name, "-", e, file=sys.stderr)

    monthly_fx, latest_fx = fx_all()
    if latest_fx:
        new["fx_rates"] = latest_fx
        new["eur_usd"] = latest_fx.get("USD")
        new["fx_history"] = {k: [[ym, v] for ym, v in sorted(d.items())] for k, d in monthly_fx.items()}
        ok += 1
        print("ok   fx")
    if monthly_fx.get("USD"):
        step("metals", lambda: pink_sheet(monthly_fx["USD"]))
    step("labour_lci", labour_lci)
    step("chokepoints", chokepoints)

    if not ok:
        sys.exit("Nothing could be fetched; data file left unchanged")
    OUT.parent.mkdir(exist_ok=True)
    OUT.write_text(json.dumps(new, separators=(",", ":")))


if __name__ == "__main__":
    main()
