"""ICT v2.4 FIRED backtest on one symbol (check combinations, TP 1R / 2R, spread). Usage: ict_bt.py SYMBOL DATA_DIR"""
import json, bisect, sys, datetime as dt, importlib.util
from concurrent.futures import ProcessPoolExecutor
sp = importlib.util.spec_from_file_location("eng", __import__("os").path.join(__import__("os").path.dirname(__import__("os").path.abspath(__file__)), "..", "pcj_ict_engine.py")); eng = importlib.util.module_from_spec(sp); sp.loader.exec_module(eng)
SYMS = "XAUUSD EURUSD GBPUSD USDJPY USDCHF AUDUSD NZDUSD USDCAD".split()
def path(s): return sys.argv[2] + "/" + s
def end_of(t):
    d = dt.datetime.fromtimestamp(t, dt.timezone.utc); fri = (d + dt.timedelta(days=(4 - d.weekday()) % 7)).replace(hour=21, minute=0, second=0, microsecond=0)
    if fri.timestamp() < t: fri += dt.timedelta(days=7)
    return min(t + 86400, int(fri.timestamp()))
def sim(M, i0, sg, e, st, tp, end):
    risk = (e - st) * sg; last = None
    for b in M[i0:]:
        if b["e"] > end: break
        last = b
        if (b["l"] <= st) if sg == 1 else (b["h"] >= st): return -1.0
        if (b["h"] >= tp) if sg == 1 else (b["l"] <= tp): return (tp - e) * sg / risk
    return ((last["c"] - e) * sg / risk) if last else 0.0
def one(sym):
    d = path(sym); m = json.load(open(d + "/meta.json")); C = json.load(open(d + "/candles.json"))
    E = eng.Engine(C, m["pull_unix"], sym); M = E.comp["M15"]; out = []
    start = M[0]["t"] + 40 * 86400
    for j, g in sorted(E.setup_signals().items()):
        b = M[j]
        if b["t"] < start or j + 1 >= len(M): continue
        dn = "bull" if g["side"] == 1 else "bear"; x = E.bias(b["e"])
        al = x["dir"] == dn; w1 = x["w1"] == dn; htf = any(a[0] == dn and g["rl"] <= a[2] and g["rh"] >= a[1] for a in x["arr"]); plan = al and w1 and htf
        kz = eng.session(b["t"]) in eng.KZ; sg = g["side"]; e = g["entry"]; r0 = (e - g["stop"]) * sg
        if r0 <= 0: continue
        row = dict(sym=sym, plan=plan, kz=kz, al=al, w1=w1, htf=htf, t=b["t"], spr=E.sp_pts * m["spec"]["point"] / r0)
        for v, st, tp in (("tp2", g["stop"], g["tgt"]), ("tp1", g["stop"], e + sg * r0), ("tp15", g["stop"], e + sg * 1.5 * r0)):
            row[v] = sim(M, j + 1, sg, e, st, tp, end_of(b["e"]))
        out.append(row)
    return out
if __name__ == "__main__":
    if len(sys.argv) > 3: eng.CHOCH_BARS = int(sys.argv[3])                    # CHoCH window in M15 bars (4 = 1 h)
    rows = one(sys.argv[1]); rows.sort(key=lambda r: r["t"]); mid = rows[len(rows) // 2]["t"] if rows else 0
    def st(x, v):
        x = [r[v] - r["spr"] for r in x]; g = sum(a for a in x if a > 0); l = -sum(a for a in x if a < 0)
        return [len(x), round(g / l, 2) if l else 0, round(g - l, 1)]
    out = {}
    for nm, f in (("bias+KZ", lambda r: r["al"] and r["kz"]), ("all four", lambda r: r["al"] and r["w1"] and r["htf"] and r["kz"]), ("none", lambda r: True),
                  ("S1 W1 agrees", lambda r: r["al"] and r["w1"] and r["htf"]), ("S1 W1 not aligned", lambda r: r["al"] and r["htf"] and not r["w1"]),
                  ("S1 W1 optional", lambda r: r["al"] and r["htf"]),
                  ("KZ against bias", lambda r: r["kz"] and not r["al"]), ("KZ any bias", lambda r: r["kz"]),
                  ("bias+KZ W1 agrees", lambda r: r["al"] and r["kz"] and r["w1"]), ("bias+KZ W1 not aligned", lambda r: r["al"] and r["kz"] and not r["w1"])):
        x = [r for r in rows if f(r)]
        out[nm] = {v: [st(x, v), st([r for r in x if r["t"] < mid], v), st([r for r in x if r["t"] >= mid], v)] for v in ("tp1", "tp2")}
    print(json.dumps({sys.argv[1]: out}))
