"""Liquidity Map ARMED limit-card backtest (17 Dec 2026, PcJ "test the armed limit card first").
Replays the live analyse() of lm_scan_v21.py every 15 minutes with the live bar windows, only data known at the time, and
takes every ARMED card the live scanner would send for Setup A (fired None, limit set, targets, within 30 min of the raid end,
not blocked, evidence not NOT SUPPORTED, score >= MIN_SCORE - 1, not late Friday). Trade as the live card log: limit at the
swept level, stop as the card, TP1 = the card's first target; also 1R / 2R from the limit. The limit must fill within 10 h
of the card; 24 h max from the card (marked at the close). Spread charged on every trade; stop first when a bar touches both.
usage: armed_bt.py DATA_DIR OUT.json SYMBOL [workers]"""
import bisect, datetime as dt, json, os, sys, time
from concurrent.futures import ProcessPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "liquidity-map")); sys.path.insert(0, os.path.join(HERE, ".."))
import lm_scan_v21 as LM

WIN = {"M15": 1001, "H1": 1001, "H4": 1001, "D1": 600}
C = M = T = None


def init(d):
    global C, M, T
    M = json.load(open(os.path.join(d, "meta.json"))); C = json.load(open(os.path.join(d, "candles.json")))
    T = {tf: [b["t"] for b in C[tf]] for tf in WIN}


def scan(now):
    sl = {}
    for tf, n in WIN.items():
        i = bisect.bisect_left(T[tf], now); sl[tf] = C[tf][max(0, i - n):i]
    if not sl["M15"] or now - sl["M15"][-1]["t"] > 3600: return []
    j = bisect.bisect_left(T["M15"], now)
    px = C["M15"][j]["o"] if j < len(C["M15"]) else sl["M15"][-1]["c"]
    meta = dict(M, quote=dict(bid=px, ask=px, time=now), pull_unix=now)
    nyn = dt.datetime.fromtimestamp(now, LM.NY)
    if nyn.weekday() == 4 and nyn.hour >= 12 and M["symbol"] not in LM.CRYPTO: return []
    out = []
    for c in LM.analyse(M["symbol"], sl, meta, now):
        if not (c["setup"] == "A" and c["fired"] is None and c.get("limit") and c["T"] and now - c["raid_end"] <= 30 * 60): continue
        if c["blocked"] or c["evidence"] == "NOT SUPPORTED" or not c["spread_ok"] or c["score"] < LM.MIN_SCORE - 1: continue
        out.append(dict(key=f"{c['sg']}|{c['raid_end']}", now=now, sg=c["sg"], level=c["level"], stop=c["stop"], tp1=c["T"][0],
                        score=c["score"], kind=c.get("kind"), sess=LM.session(now)))
    return out


def chunk(times):
    out = []
    for t in times:
        try: out += scan(t)
        except Exception as e: print("scan failed", t, type(e).__name__, e, file=sys.stderr)
    return out


def trade(M15, mt, x, spread):
    sg, e, st = x["sg"], x["level"], x["stop"]; risk = (e - st) * sg
    if risk <= 0: return None
    j = bisect.bisect_left(mt, x["now"]); end = x["now"] + 86400; fill_by = x["now"] + 10 * 3600
    tg = {"Rtp1": x["tp1"], "R1": e + sg * risk, "R2": e + sg * 2 * risk}; res = {k: None for k in tg}; filled = None; last = None
    for b in M15[j:]:
        if b["t"] >= end: break
        if filled is None:
            if b["t"] >= fill_by: return dict(filled=False)
            if (sg == 1 and b["l"] <= e) or (sg == -1 and b["h"] >= e): filled = b["t"]
            else: continue
        last = b
        for k, t_ in tg.items():
            if res[k] is not None: continue
            if (sg == 1 and b["l"] <= st) or (sg == -1 and b["h"] >= st): res[k] = -1.0
            elif (t_ - e) * sg > 0 and ((sg == 1 and b["h"] >= t_) or (sg == -1 and b["l"] <= t_)): res[k] = (t_ - e) * sg / risk
        if all(v is not None for v in res.values()): break
    if filled is None: return dict(filled=False)
    for k in res:
        if res[k] is None: res[k] = (last["c"] - e) * sg / risk if last else 0.0
    return dict(filled=True, fill_wait=filled - x["now"], tp1_r=round((x["tp1"] - e) * sg / risk, 2),
                **{k: round(v - spread / risk, 3) for k, v in res.items()})


def main():
    d, outp, sym = sys.argv[1], sys.argv[2], sys.argv[3]; w = int(sys.argv[4]) if len(sys.argv) > 4 else os.cpu_count() or 2
    d = os.path.join(d, sym) if os.path.isdir(os.path.join(d, sym)) else d
    init(d); t0 = time.time()
    M15 = C["M15"]; start = (M15[0]["t"] // 900) * 900 + 45 * 86400; stop = M15[-1]["t"] + 900
    grid = list(range(start, stop, 900)); parts = [grid[i::w] for i in range(w)]
    with ProcessPoolExecutor(w, initializer=init, initargs=(d,)) as ex: ev = [x for p in ex.map(chunk, parts) for x in p]
    ev.sort(key=lambda x: x["now"]); first = {}
    for x in ev: first.setdefault(x["key"], x)
    H1 = C["H1"]; sp = sorted(b["s"] for b in H1 if b.get("s") is not None); spread = (sp[len(sp) // 2] if sp else 0) * M["spec"]["point"]
    mt = [b["t"] for b in M15]; rows = []
    for x in first.values():
        r = trade(M15, mt, x, spread)
        if r is None: continue
        rows.append(dict(sym=sym, t=x["now"], sg=x["sg"], score=x["score"], kind=x["kind"], sess=x["sess"], **r))
    json.dump({sym: dict(rows=rows, scans=len(grid), secs=round(time.time() - t0))}, open(outp, "w"))
    print(sym, "armed cards", len(rows), "filled", sum(1 for r in rows if r.get("filled")), "secs", round(time.time() - t0), file=sys.stderr)


if __name__ == "__main__":
    main()
