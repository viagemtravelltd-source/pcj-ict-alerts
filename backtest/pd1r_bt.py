"""1R vs 2R version (15 Dec 2026). Gold-style PDL / PDH sweep-and-reclaim backtest (V0 H1-close entry, V2 first M15 CHoCH entry) on one symbol. Usage: pd_bt.py SYMBOL DATA_DIR"""
import json, bisect, datetime as dt, importlib.util
sp = importlib.util.spec_from_file_location("eng", __import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__file__)), "..", "pcj_ict_engine.py")); eng = importlib.util.module_from_spec(sp); sp.loader.exec_module(eng)
import sys
SYM = sys.argv[1]
d = sys.argv[2] + "/" + SYM; m = json.load(open(d + "/meta.json")); C = json.load(open(d + "/candles.json"))
E = eng.Engine(C, m["pull_unix"], SYM); H1 = E.comp["H1"]; M = E.comp["M15"]; A = E.atr_h1
spd = E.sp_pts * m["spec"]["point"]; trH4, _ = eng.structure(E.comp["H4"]); h4e = E.ends["H4"]; me = [b["e"] for b in M]
def h4(t):
    k = bisect.bisect_right(h4e, t) - 1; return trH4[k] if k >= 0 else None
def sim(t0, sg, e, st, rm):
    e = e + (spd if sg == 1 else 0); risk = (e - st) * sg
    if risk <= 0: return None
    tp = e + sg * rm * risk; i = bisect.bisect_right(me, t0); end = t0 + 86400; last = None
    for b in M[i:]:
        if b["e"] > end: break
        last = b
        if (b["l"] <= st) if sg == 1 else (b["h"] + spd >= st): return -1.0
        if (b["h"] >= tp) if sg == 1 else (b["l"] + spd <= tp): return rm
    return ((last["c"] - (spd if sg == -1 else 0)) - e) * sg / risk if last else 0
start = H1[0]["t"] + 40 * 86400; rows = []
names, sig = E.ref_signals()
for j, gs in sig["PDL / PDH sweep reversal"].items():
    if H1[j]["t"] < start: continue
    for g in gs:
        if h4(H1[j]["e"]) == ("bear" if g["side"] == 1 else "bull"): continue
        rows.append(("V0 now (H1 close beyond sweep bar)", H1[j]["e"], {r_: sim(H1[j]["e"], g["side"], g["entry"], g["stop"], r_) for r_ in (1, 2)}))
for mn in ("Money Candle C3", "Turtle Soup"):
    for j, gs in sig.get(mn, {}).items():
        if H1[j]["t"] < start: continue
        for g in gs:
            if h4(H1[j]["e"]) == ("bear" if g["side"] == 1 else "bull"): continue
            rows.append(("REF " + mn, H1[j]["e"], {r_: sim(H1[j]["e"], g["side"], g["entry"], g["stop"], r_) for r_ in (1, 2)}))
# sweep bars
for j in range(41, len(H1)):
    x = H1[j]; p = E.prevday(x["t"])
    if not p or x["t"] < start or A[j] is None: continue
    for sg, ok, lev, ext in ((1, x["l"] < p["l"] < x["c"], p["l"], x["l"]), (-1, x["h"] > p["h"] > x["c"], p["h"], x["h"])):
        if not ok or h4(x["e"]) == ("bear" if sg == 1 else "bull"): continue
        st = ext - sg * 0.15 * A[j]
        rows.append(("V1 at the sweep H1 close", x["e"], {r_: sim(x["e"], sg, x["c"], st, r_) for r_ in (1, 2)}))
        # V2: first M15 CHoCH in direction after the sweep bar opened, within 24 h, before an H1/M15 close back beyond the level
        dn = "bull" if sg == 1 else "bear"; xt = ext
        for ev in E.m15_ev:
            if ev["e"] < x["e"] or ev["e"] > x["t"] + 86400: continue
            if ev["type"] != "CHoCH" or ev["dir"] != dn: continue
            k = bisect.bisect_right(me, ev["e"]) - 1
            seg = M[bisect.bisect_left(me, x["t"] + 900):k + 1]
            if any((b["c"] < lev) if sg == 1 else (b["c"] > lev) for b in seg if b["e"] > x["e"]): break
            xt = min(b["l"] for b in seg) if sg == 1 else max(b["h"] for b in seg)
            w1 = E.bias(ev["e"])["w1"] == dn
            rows.append(("V2 at the first M15 CHoCH", ev["e"], {r_: sim(ev["e"], sg, M[k]["c"], xt - sg * 0.15 * A[j], r_) for r_ in (1, 2)}, w1))
            break

mid = sorted(r[1] for r in rows)[len(rows) // 2] if rows else 0
def agg(sel, rm):
    res = []
    for f in (lambda t: True, lambda t: t < mid, lambda t: t >= mid):
        x = [r[2][rm] for r in rows if sel(r) and r[2][rm] is not None and f(r[1])]
        g = sum(a for a in x if a > 0); l = -sum(a for a in x if a < 0); res.append((len(x), round(g / l, 2) if l else 0, round(g - l, 1)))
    return res
out = {}
for rm in (1, 2):
    out["%dR V2 (live PD sweep)" % rm] = agg(lambda r: r[0].startswith("V2"), rm)
    out["%dR V2 W1 agrees" % rm] = agg(lambda r: r[0].startswith("V2") and r[3], rm)
    out["%dR V0 PDL/PDH ref" % rm] = agg(lambda r: r[0].startswith("V0"), rm)
    for mn in ("Money Candle C3", "Turtle Soup"): out["%dR REF %s" % (rm, mn)] = agg(lambda r, mn=mn: r[0] == "REF " + mn, rm)
print(json.dumps({SYM: out}))
