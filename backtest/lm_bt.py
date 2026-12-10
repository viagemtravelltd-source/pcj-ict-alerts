"""Liquidity Map Setup A / C backtest on one or more symbols (same rules as lm_scan.py). Writes trade rows (R multiples) only."""
import os, json, sys, math, bisect, datetime as dt, importlib.util
from concurrent.futures import ProcessPoolExecutor
sp = importlib.util.spec_from_file_location("eng", __import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__file__)), "..", "pcj_ict_engine.py")); eng = importlib.util.module_from_spec(sp); sp.loader.exec_module(eng)
PAIRS = "EURUSD GBPUSD AUDUSD NZDUSD USDCAD USDCHF USDJPY EURGBP EURAUD EURNZD EURCAD EURCHF EURJPY GBPAUD GBPNZD GBPCAD GBPCHF GBPJPY AUDNZD AUDCAD AUDCHF AUDJPY NZDCAD NZDCHF NZDJPY CADCHF CADJPY CHFJPY".split()
PIP = lambda s: 1.0 if s in ("BTCUSD", "USTEC") else 0.01 if s.endswith("JPY") or s in ("USOIL", "XAUUSD") else 0.0001
TPS = (10, 20, 30, 40, 50); NY = eng.NY; PRI = {"PM": 0, "PW": 1, "PD": 2, "ASIA": 3, "LON": 4}

def end_of(t):
    d = dt.datetime.fromtimestamp(t, dt.timezone.utc); fri = (d + dt.timedelta(days=(4 - d.weekday()) % 7)).replace(hour=21, minute=0, second=0, microsecond=0)
    if fri.timestamp() < t: fri += dt.timedelta(days=7)
    return min(t + 86400, int(fri.timestamp()))

DATA = None
def one(sym):
    d = os.path.join(DATA, sym)
    m = json.load(open(d + "/meta.json")); C = json.load(open(d + "/candles.json"))
    E = eng.Engine(C, m["pull_unix"], sym); comp = E.comp; M15, H1, H4 = comp["M15"], comp["H1"], comp["H4"]
    spread = E.sp_pts * m["spec"]["point"]; m15t = [b["t"] for b in M15]; m15e = [b["e"] for b in M15]; h1e = E.ends["H1"]
    lw = {}
    for b in M15:
        lt = dt.datetime.fromtimestamp(b["t"], NY)
        if 2 <= lt.hour < 5:
            x = lw.setdefault(lt.date(), dict(h=b["h"], l=b["l"], n=0, end=0)); x["h"] = max(x["h"], b["h"]); x["l"] = min(x["l"], b["l"]); x["n"] += 1; x["end"] = max(x["end"], b["e"])
    LON = [x for _, x in sorted(lw.items()) if x["n"] >= 10]; lon_e = [x["end"] for x in LON]
    def lon_at(t):
        i = bisect.bisect_right(lon_e, t) - 1
        return LON[i] if i >= 0 and t - LON[i]["end"] < 20 * 3600 else None
    def levels(t):
        lv = []
        for kind, x in (("PM", E.prevper(t, "MN")), ("PW", E.prevper(t, "W1")), ("PD", E.prevday(t)), ("ASIA", E.asia_at(t)), ("LON", lon_at(t))):
            if x: lv += [(kind, "H", x["h"]), (kind, "L", x["l"])]
        return lv
    def targets(t, entry, sg, risk):
        c = sorted({L for k, s_, L in levels(t) if (L - entry) * sg > 0}, key=lambda L: abs(L - entry)); o = []
        for L in c:
            if o and abs(L - o[-1]) < 0.1 * risk: continue
            o.append(L)
        return o[:3]
    TR = {}
    for tf in ("D1", "H4", "H1"):
        tr, _ = eng.structure(comp[tf]); TR[tf] = (E.ends[tf], tr)
    def trend(tf, t):
        ends, tr = TR[tf]; i = bisect.bisect_right(ends, t) - 1
        return tr[i] if i >= 0 else None
    def ses(t):
        lt = dt.datetime.fromtimestamp(t, NY); mm = lt.hour * 60 + lt.minute
        return "London" if 120 <= mm < 300 else "NY AM" if 570 <= mm < 720 else "other"
    sigs = []                                        # (setup, j_entry_m15, sg, entry, stop, flags)
    # --- Setup A (as in the backtest): H1 sweep of a mapped level, first M15 CHoCH within 40 bars
    raids = []
    for k in range(30, len(H1)):
        b = H1[k]; best = {}
        for kind, s_, L in levels(b["t"]):
            if s_ == "L" and b["l"] < L and b["c"] > L: sg = 1
            elif s_ == "H" and b["h"] > L and b["c"] < L: sg = -1
            else: continue
            if sg not in best or PRI[kind] < PRI[best[sg][0]]: best[sg] = (kind, L)
        for sg, (kind, L) in best.items(): raids.append(dict(k=k, side=sg, kind=kind, level=L, t=b["t"], close_t=b["e"], used=False))
    rt = [r["close_t"] for r in raids]
    for e in E.m15_ev:
        if e["type"] != "CHoCH": continue
        sg = 1 if e["dir"] == "bull" else -1; i = bisect.bisect_left(rt, e["e"]) - 1
        while i >= 0 and raids[i]["close_t"] >= e["e"] - 40 * 900:
            r = raids[i]; i -= 1
            if r["side"] != sg or r["used"]: continue
            if any((x["c"] < r["level"]) if sg == 1 else (x["c"] > r["level"]) for x in H1[r["k"] + 1:bisect.bisect_right(h1e, e["e"])]): continue
            a = E.atr_h1[r["k"]]
            if a is None: break
            seg = M15[bisect.bisect_left(m15t, r["t"]):e["j"] + 1]; ext = min(x["l"] for x in seg) if sg == 1 else max(x["h"] for x in seg)
            entry = M15[e["j"]]["c"]; stop = ext - sg * .15 * a; risk = (entry - stop) * sg
            if risk <= 0: break
            r["used"] = True; T = targets(e["e"], entry, sg, risk)
            sigs.append(("A", e["j"], sg, entry, stop, dict(gate=bool(T) and abs(T[0] - entry) / risk >= 1.5, kz=ses(M15[e["j"]]["t"]) != "other",
                                                          d1=trend("D1", e["e"]) == ("bull" if sg == 1 else "bear"), T=T, delay=e["e"] - r["close_t"])))
            break
    # --- Setup C: H4 Money Candle at a mapped level, entry at C3 close
    A4 = eng.atr14(H4)
    for j in range(3, len(H4)):
        c1, c2, c3 = H4[j - 2], H4[j - 1], H4[j]
        for sg in (1, -1):
            strong = (c1["c"] - c1["o"]) * -sg >= .5 * (c1["h"] - c1["l"]) > 0
            take = (c2["l"] < c1["l"]) if sg == 1 else (c2["h"] > c1["h"])
            recl = (c3["c"] > c2["h"] and c3["c"] > c3["o"]) if sg == 1 else (c3["c"] < c2["l"] and c3["c"] < c3["o"])
            if not (strong and take and recl) or A4[j] is None: continue
            ext = min(c2["l"], c3["l"]) if sg == 1 else max(c2["h"], c3["h"])
            if not [1 for k_, s_, L in levels(c2["t"]) if (s_ == "L" and sg == 1 and ext < L < c3["c"]) or (s_ == "H" and sg == -1 and c3["c"] < L < ext)]: continue
            jm = bisect.bisect_right(m15e, c3["e"]) - 1
            if jm < 0: continue
            sigs.append(("C", jm, sg, c3["c"], ext - sg * .15 * A4[j], dict(gate=True, kz=ses(c3["t"]) != "other", d1=trend("D1", c3["e"]) == ("bull" if sg == 1 else "bear"), T=[])))
    start = M15[800]["e"]; split = M15[int(len(M15) * 2 / 3)]["e"]; p = PIP(sym); rows = []
    def walk(j, sg, entry, stop, tps, T):
        tg = list(tps); left = 1.0; R = 0.0; last = None; be = False
        for y in M15[j + 1:]:
            if y["e"] > T: break
            last = y
            if (sg == 1 and y["l"] <= stop) or (sg == -1 and y["h"] >= stop): return R + left * (stop - entry) * sg - spread
            while tg and ((sg == 1 and y["h"] >= tg[0][0]) or (sg == -1 and y["l"] <= tg[0][0])):
                L, w = tg.pop(0); R += w * (L - entry) * sg; left -= w
                if be: stop = entry
            if left <= 1e-9: return R - spread
        return R + (left * (last["c"] - entry) * sg if last else 0) - spread
    for st, j, sg, entry, stop, fl in sigs:
        if M15[j]["e"] < start: continue
        T = end_of(M15[j]["e"]); risk = abs(entry - stop)
        if risk <= 0: continue
        dn = "bull" if sg == 1 else "bear"; xb = None
        try: xb = E.bias(M15[j]["e"]); w1 = xb["w1"] == dn
        except Exception: w1 = None
        te = M15[j]["e"]
        # live Liquidity Map score stamps (approximation, 10 Dec 2026): W1, D1, H4 not against, H1, zone, M15 CHoCH, array, room 1.5R+, London / NY AM
        h4t, h1t = trend("H4", te), trend("H1", te)
        zone = bool(xb) and xb.get("loc") == ("discount" if sg == 1 else "premium")
        arr = bool(xb) and any(a[0] == dn and min(entry, stop) <= a[2] and max(entry, stop) >= a[1] for a in xb.get("arr", []))
        d1b = [b for b in comp["D1"] if b["e"] <= te][-20:]
        r20 = ((entry - min(b["l"] for b in d1b)) / (max(b["h"] for b in d1b) - min(b["l"] for b in d1b)) * 100) if len(d1b) >= 10 and max(b["h"] for b in d1b) > min(b["l"] for b in d1b) else 50
        score = sum([bool(w1), bool(fl["d1"]), h4t != ("bear" if sg == 1 else "bull"), h1t == dn, zone, True, arr, bool(fl["gate"]), ses(M15[j]["t"]) in ("London", "NY AM")])
        r = dict(setup=st, sym=sym, ho=M15[j]["e"] >= split, kz=fl["kz"], d1=fl["d1"], w1=w1, gate=fl["gate"], sg=sg, t=M15[j]["e"], delay=fl.get("delay"),
                 score=score, r20=round(r20), r20ok=(r20 <= 50) if sg == 1 else (r20 >= 50),
                 rr1=(abs(fl["T"][0] - entry) / risk) if fl["T"] else None)
        if st == "A" and fl["T"]:
            w = [0.4, 0.35, 0.25][:len(fl["T"])]; w[-1] += 1 - sum(w)
            r["ORIG"] = walk(j, sg, entry, stop, list(zip(fl["T"], w)), T) / risk
        else:
            r["ORIG"] = walk(j, sg, entry, stop, [(entry + sg * 2 * risk, 1.0)], T) / risk
        r["F1"] = walk(j, sg, entry, stop, [(entry + sg * 1 * risk, 1.0)], T) / risk
        r["F15"] = walk(j, sg, entry, stop, [(entry + sg * 1.5 * risk, 1.0)], T) / risk
        r["F2"] = walk(j, sg, entry, stop, [(entry + sg * 2 * risk, 1.0)], T) / risk
        if sym == "XAUUSD":                                    # scalp grid (10 Dec 2026): pips of $0.10; TP 50 / 75 / 100 pips; stop structural or fixed; 4 h max
            Ts = min(T, M15[j]["e"] + 4 * 3600); r["risk_px"] = risk; r["room"] = (abs(fl["T"][0] - entry) if fl["T"] else None)
            sc = {}
            for tp in (50, 75, 100):
                for sl in ("S", 50, 75, 100):
                    stp = stop if sl == "S" else entry - sg * sl * 0.1
                    sc[f"{tp}_{sl}"] = round(walk(j, sg, entry, stp, [(entry + sg * tp * 0.1, 1.0)], Ts) / 0.1, 1)
            r["sc"] = sc
        rows.append(r)
    return sym, rows, spread / p

if __name__ == "__main__":
    import os
    DATA, OUT = sys.argv[1], sys.argv[2]
    syms = sys.argv[3:]
    res = [one(s) for s in syms]
    json.dump({s: dict(rows=r, spread=sp) for s, r, sp in res}, open(OUT, "w")); print("done", [(s, len(r)) for s, r, sp in res])
