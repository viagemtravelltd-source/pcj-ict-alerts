"""WEIGHTY trend-continuation model backtest (10 Dec 2026). Usage: cont_bt.py SYMBOL DATA_DIR > rows.json
Rule: D1 and H4 trend agree; price pulls back into a D1 / H4 PD array of the trend's direction (order block or FVG);
an M15 CHoCH back in the trend's direction closes = entry at that close. Stop = pullback extreme -/+ 0.15 H1 ATR.
Room = distance to the first liquidity level ahead (PM / PW / PD / Asia high-low, H1 swing) in R. No sweep needed.
Exits tested: 1R, 1.5R, 2R single target (stop first in a bar, spread deducted, max to the end of the day / Friday close)."""
import bisect, datetime as dt, importlib.util, json, os, sys
sp = importlib.util.spec_from_file_location("eng", os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "pcj_ict_engine.py")); eng = importlib.util.module_from_spec(sp); sp.loader.exec_module(eng)
SYM = sys.argv[1]; d = os.path.join(sys.argv[2], SYM)
m = json.load(open(d + "/meta.json")); C = json.load(open(d + "/candles.json"))
E = eng.Engine(C, m["pull_unix"], SYM); M = E.comp["M15"]; H1 = E.comp["H1"]; A = E.atr_h1; h1e = E.ends["H1"]
spd = E.sp_pts * m["spec"]["point"]
trD, _ = eng.structure(E.comp["D1"]); trH4, _ = eng.structure(E.comp["H4"]); trH1, _ = eng.structure(H1)
def tr_at(tf, arr, t):
    i = bisect.bisect_right(E.ends[tf], t) - 1; return arr[i] if i >= 0 else None
def end_of(t):
    u = dt.datetime.fromtimestamp(t, dt.timezone.utc); fri = (u + dt.timedelta(days=(4 - u.weekday()) % 7)).replace(hour=21, minute=0, second=0, microsecond=0)
    if fri.timestamp() < t: fri += dt.timedelta(days=7)
    return min(t + 86400, int(fri.timestamp()))
def sim(j, sg, e, st, rm, end):
    e = e + (spd if sg == 1 else 0); risk = (e - st) * sg; tp = e + sg * rm * risk; last = None
    for b in M[j + 1:]:
        if b["e"] > end: break
        last = b
        if (b["l"] <= st) if sg == 1 else (b["h"] + spd >= st): return -1.0
        if (b["h"] >= tp) if sg == 1 else (b["l"] + spd <= tp): return rm
    return (((last["c"] - (spd if sg == -1 else 0)) - e) * sg / risk) if last else 0.0
def range20(t):
    d1 = [b for b in E.comp["D1"] if b["e"] <= t][-20:]
    if len(d1) < 10: return None
    hi, lo = max(b["h"] for b in d1), min(b["l"] for b in d1); return (hi, lo) if hi > lo else None
start = M[0]["t"] + 60 * 86400; ev = E.m15_ev; rows = []; last_j = -99
for n, e in enumerate(ev):
    if e["type"] != "CHoCH" or M[e["j"]]["t"] < start or e["j"] + 1 >= len(M): continue
    dn = e["dir"]; sg = 1 if dn == "bull" else -1; t = e["e"]
    if tr_at("D1", trD, t) != dn or tr_at("H4", trH4, t) != dn: continue
    j0 = next((x["j"] for x in reversed(ev[:n]) if x["dir"] != dn), None)                 # the pullback began at the last counter-trend M15 event
    if j0 is None or e["j"] - j0 > 96: continue
    seg = M[j0:e["j"] + 1]; ext = min(b["l"] for b in seg) if sg == 1 else max(b["h"] for b in seg)
    k = bisect.bisect_right(h1e, t) - 1
    if k < 30 or A[k] is None: continue
    x = E.bias(t)
    if not any(a[0] == dn and ext <= a[2] and max(b["h"] for b in seg) >= a[1] if sg == 1 else a[0] == dn and ext >= a[1] and min(b["l"] for b in seg) <= a[2] for a in x["arr"]): continue
    entry = M[e["j"]]["c"]; stop = ext - sg * 0.15 * A[k]; risk = (entry - stop) * sg
    if risk <= 0: continue
    lv = sorted({L for kind, side, L in E.levels_for(H1, k) if (L - entry) * sg > 0.1 * risk}, key=lambda L: abs(L - entry))
    room = abs(lv[0] - entry) / risk if lv else 0
    rp = range20(t); pos = (entry - rp[1]) / (rp[0] - rp[1]) * 100 if rp else 50
    ses = eng.session(M[e["j"]]["t"])
    sc = dict(W1=x["w1"] == dn, D1=True, H4=True, H1=tr_at("H1", trH1, t) == dn, zone=x["loc"] == ("discount" if sg == 1 else "premium"), M15=True, array=True,
              RR=room >= 1.5, session=ses in eng.KZ)
    end = end_of(t)
    rows.append(dict(t=t, sg=sg, room=round(room, 2), score=sum(sc.values()), w1=sc["W1"], h1=sc["H1"], zone=sc["zone"], kz=sc["session"],
                     r20=round(pos), risk=round(risk, 3), r1=sim(e["j"], sg, entry, stop, 1, end), r15=sim(e["j"], sg, entry, stop, 1.5, end), r2=sim(e["j"], sg, entry, stop, 2, end)))
print(json.dumps(dict(sym=SYM, rows=rows)))
