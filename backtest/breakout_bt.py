"""Liquidity Map BREAKOUT CONFIRMED raid-card backtest (27 Dec 2026, PcJ). Replays the live raid_scan() every 15 minutes
(same windows, only data known at the time) and takes the first scan that would send a RETEST HELD card whose read is
BREAKOUT CONFIRMED (within 2 h of the stage, as live). Trade as the live card log: continuation, entry at the price at the
card, stop half an H1 ATR back through the level; exits 1R / 1.5R / 2R; 24 h max. Spread charged; stop first in a bar.
usage: breakout_bt.py DATA_DIR OUT.json SYMBOL [workers]"""
import bisect, json, os, sys, time
from concurrent.futures import ProcessPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import raid_bt as RB
LM = RB.LM


def scan(now):
    C, M, T = RB.C, RB.M, RB.T; sl = {}
    for tf, n in RB.WIN.items():
        i = bisect.bisect_left(T[tf], now); sl[tf] = C[tf][max(0, i - n):i]
    if not sl["M15"] or now - sl["M15"][-1]["t"] > 3600: return []
    j = bisect.bisect_left(T["M15"], now); px = C["M15"][j]["o"] if j < len(C["M15"]) else sl["M15"][-1]["c"]
    rs, _ = LM.raid_scan(M["symbol"], sl, dict(M, quote=dict(bid=px, ask=px, time=now), pull_unix=now), now)
    out = []
    for r in rs:
        if r["status"] != "RETEST HELD" or not r["verdict"].startswith("BREAKOUT"): continue
        sig = ((r["rs"] >= 8) if r["sess_only"] else (bool(r["inside"]) or any(k in ("PW", "PM") for k in r["kinds"])))
        out.append(dict(key=f"{r['side']}|{round(r['L'], 6)}|{r['ds']}", now=now, ts=r["t_status"], side=r["side"], L=r["L"], a1=r["a1"], px=px,
                        cs=r["cs"], rs=r["rs"], sess=r["sess_only"], kinds=r["kinds"], win=r["win"], sig=sig))
    return out


def chunk(times):
    out = []
    for t in times:
        try: out += scan(t)
        except Exception as e: print("scan failed", t, type(e).__name__, e, file=sys.stderr)
    return out


def main():
    d, outp, sym = sys.argv[1], sys.argv[2], sys.argv[3]; w = int(sys.argv[4]) if len(sys.argv) > 4 else os.cpu_count() or 2
    d = os.path.join(d, sym) if os.path.isdir(os.path.join(d, sym)) else d
    RB.init(d); t0 = time.time(); M15 = RB.C["M15"]
    start = (M15[0]["t"] // 900) * 900 + 45 * 86400; grid = list(range(start, M15[-1]["t"] + 900, 900)); parts = [grid[i::w] for i in range(w)]
    with ProcessPoolExecutor(w, initializer=RB.init, initargs=(d,)) as ex: ev = [x for p in ex.map(chunk, parts) for x in p]
    ev.sort(key=lambda x: x["now"]); first = {}
    for x in ev:
        if x["key"] in first: continue
        first[x["key"]] = None if x["now"] - x["ts"] > 2 * 3600 else x
    H1 = RB.C["H1"]; sp = sorted(b["s"] for b in H1 if b.get("s") is not None); spread = (sp[len(sp) // 2] if sp else 0) * RB.M["spec"]["point"]
    mt = [b["t"] for b in M15]; rows = []
    for x in (v for v in first.values() if v):
        sg = x["side"]; e = x["px"]; st = x["L"] - sg * 0.5 * x["a1"]; risk = (e - st) * sg
        if risk <= 0: continue
        R, mfe = RB.walk(M15, bisect.bisect_left(mt, x["now"]), sg, e, st, {"R1": e + sg * risk, "R15": e + sg * 1.5 * risk, "R2": e + sg * 2 * risk}, spread)
        rows.append(dict(sym=sym, t=x["now"], sg=sg, cs=x["cs"], rs=x["rs"], sess=x["sess"], sig=x["sig"], win=x["win"], kinds=x["kinds"], spread_r=round(spread / risk, 3), mfe=mfe, **R))
    json.dump({sym: dict(rows=rows, scans=len(grid), secs=round(time.time() - t0))}, open(outp, "w"))
    print(sym, "breakout trades", len(rows), "secs", round(time.time() - t0), file=sys.stderr)


if __name__ == "__main__":
    main()
