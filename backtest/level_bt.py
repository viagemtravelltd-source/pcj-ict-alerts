"""v3.11 LEVEL-card backtest (14 Dec 2026, PcJ): replays v311_scan.day_levels() at every H1 close with the live bar windows and
records each PDH / PDL status change to Swept / Accepted / Failed acceptance (one card per level, status and day, as live).
Expected direction: Accepted = continuation through the level; Swept / Failed acceptance = back the other way.
Tags each card with the H4 and D1 trend at that moment (v3.11 fractal trend) and scores the move from the card's H1 close
after 2 / 4 / 8 / 24 h in H1 ATR, plus whether +1 ATR came before -1 ATR within 24 h.
usage: level_bt.py DATA_DIR OUT.json SYMBOL"""
import bisect, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.join(HERE, ".."))
sys.argv = sys.argv[:1] + sys.argv[1:]; ARGS = list(sys.argv[1:])
import v311_scan as V
eng = V.eng
WIN = {"M15": 0, "H1": 1001, "H4": 1001, "D1": 600}


def main():
    d, outp, sym = ARGS
    dd = os.path.join(d, sym) if os.path.isdir(os.path.join(d, sym)) else d
    M = json.load(open(os.path.join(dd, "meta.json"))); C = json.load(open(os.path.join(dd, "candles.json")))
    T = {tf: [b["t"] for b in C[tf]] for tf in ("H1", "H4", "D1")}
    H1 = C["H1"]; point = (M.get("spec") or {}).get("point") or 0
    sp = sorted(b["s"] for b in H1 if b.get("s") is not None); spread = (sp[len(sp) // 2] if sp else 0) * point
    A1 = eng.atr14([dict(b, e=b["t"] + 3600) for b in H1]); seen = set(); rows = []
    start = H1[0]["t"] + 60 * 86400
    for k, b in enumerate(H1):
        now = b["t"] + 3600 + 60
        if b["t"] < start or k + 25 >= len(H1): continue
        sl = {"M15": []}
        for tf, n in (("H1", 1001), ("H4", 1001), ("D1", 600)):
            i = bisect.bisect_left(T[tf], now); sl[tf] = C[tf][max(0, i - n):i]
        try:
            E = eng.Engine(sl, now, sym); h1, h4, d1 = E.comp["H1"], E.comp["H4"], E.comp["D1"]
            V.NOW = now; lv = V.day_levels(E, h1, h4, max(spread, E.sp_pts * point if point else 0))
        except Exception as e:
            continue
        if not lv: continue
        tH4 = tD = None
        for nm in ("PDH", "PDL"):
            st = lv.get(nm + "_st")
            if st not in ("Swept", "Accepted", "Failed acceptance"): continue
            key = (lv["day"], nm, st)
            if key in seen: continue
            seen.add(key)
            if tH4 is None:
                tH4 = V.trend(V.fractals(h4[-400:], 3))[0]; tD = V.trend(V.fractals(d1[-400:], 2))[0]
            sg = (1 if nm == "PDH" else -1) * (1 if st == "Accepted" else -1)
            p0 = b["c"]; a = A1[k] or 1e-9
            mv = {h: round((H1[k + h]["c"] - p0) * sg / a, 3) for h in (2, 4, 8, 24) if k + h < len(H1)}
            hit = None
            for x in H1[k + 1:k + 25]:
                up = (x["h"] - p0) * sg >= a if sg == 1 else (p0 - x["l"]) >= a
                dn = (p0 - x["l"]) >= a if sg == 1 else (x["h"] - p0) >= a
                if dn: hit = -1; break
                if up: hit = 1; break
            al = lambda t: "with" if (t == "bullish" and sg == 1) or (t == "bearish" and sg == -1) else "against" if t in ("bullish", "bearish") else "range"
            rows.append(dict(t=now, lvl=nm, st=st, sg=sg, h4=al(tH4), d1=al(tD), mv=mv, hit=hit))
    json.dump({sym: rows}, open(outp, "w"))
    print(sym, "level cards", len(rows), file=sys.stderr)


if __name__ == "__main__":
    main()
