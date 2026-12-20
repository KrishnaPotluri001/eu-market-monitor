def labour_lci():
    """Eurostat annual Labour Cost Index (NACE C Manufacturing, back to 1996/2000) + quarterly LCI."""
    out = {}
    for g in LABOUR_GEOS:
        s = []
        try:
            # Annual historical series (covers 2000–2025 for most EU countries)
            s = dbn_series(f"lc_lci_r2_a/A.D1_D4_MD5.C.I20.{g}")
        except Exception:
            pass
        if not s:
            try:
                s = dbn_series(f"lc_lci_r2_a/A.D1_D4_MD5.B-S_X_O.I20.{g}")
            except Exception:
                pass
        if not s:
            try:
                s = dbn_series(f"lc_lci_r2_q/Q.SCA.D1_D4_MD5.C.I20.{g}")
            except Exception as e:
                print("labour", g, e, file=sys.stderr)
        if s:
            out[g] = [r for r in s if r[0] >= "2000"]
    return out
