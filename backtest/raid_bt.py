"""Liquidity Map raid-card backtest (reversal reads) — replays the live raid_scan() of lm_scan_v21.py every 15 minutes
with the same bar windows the live scan pulls (M15 / H1 / H4 1001 bars, D1 600), only data known at the time.

A trade is taken from the first scan that would send a SWEPT or FAILED ACCEPTANCE card (within 2 h of the stage, as live),
SELL after a high is raided / BUY after a low is raided, entry at the price at the card, stop 0.15 x H1 ATR beyond the
raid extreme (as the live card log). Exits tested: TP1 = 1R, 1.5R, 2R, opposite previous-day level; 24 h max (marked at
the close). Spread is charged on every trade. Stop first when a bar touches both.

usage: raid_bt.py DATA_DIR OUT.json SYMBOL [workers]
"""
import bisect, json, os, sys, time
from concurrent.futures import ProcessPoolExecutor
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "liquidity-map")); sys.path.insert(0, os.path.join(HERE, ".."))
import lm_scan_v21 as LM

WIN = {"M15": 1001, "H1": 1001, "H4": 1001, "D1": 600}
LEN = {"M15": 900, "H1": 3600, "H4": 14400, "D1": 86400}
C = M = T = M5E = M5T = None


def init(d):
    global C, M, T, M5E, M5T
    M = json.load(open(os.path.join(d, "meta.json"))); C = json.load(open(os.path.join(d, "candles.json")))
    T = {tf: [b["t"] for b in C[tf]] for tf in WIN}
    p = os.path.join(d, "m5.json")                                             # optional M5 bars (fetch_m5.py): M5 MSS test
    if os.path.exists(p):
        b5 = [dict(b, e=b["t"] + 300) for b in json.load(open(p))]
        M5E = [e for e in LM.eng.structure(b5)[1] if e["type"] == "CHoCH"]; M5T = [e["e"] for e in M5E]


def m5_mss(hit, now, dirn):
    """First M5 CHoCH in the reversal direction after the raid bar opened, completed by now (None without M5 data)."""
    if M5E is None or not M5T or M5T[0] > hit: return None
    for e in M5E[bisect.bisect_right(M5T, hit):bisect.bisect_right(M5T, now)]:
        if e["dir"] == dirn: return e["e"]
    return False


def scan(now):
    """raid_scan exactly as live at time `now` (bars that started before now; the engine keeps completed ones)."""
    sl = {}
    for tf, n in WIN.items():
        i = bisect.bisect_left(T[tf], now); sl[tf] = C[tf][max(0, i - n):i]
    if not sl["M15"] or now - sl["M15"][-1]["t"] > 3600: return []                 # market closed
    j = bisect.bisect_left(T["M15"], now)
    px = C["M15"][j]["o"] if j < len(C["M15"]) else sl["M15"][-1]["c"]
    meta = dict(M, quote=dict(bid=px, ask=px, time=now), pull_unix=now)
    rs, _ = LM.raid_scan(M["symbol"], sl, meta, now)
    out = []
    for r in late_reclaims(rs, sl, now): r["px"] = px; out.append(r)
    for r in rs:
        if r["status"] not in ("SWEPT", "FAILED ACCEPTANCE"): continue
        sig = ((r["rs"] >= 8) if r["sess_only"] else (bool(r["inside"]) or any(k in ("PW", "PM") for k in r["kinds"])))
        out.append(dict(key=f"{r['side']}|{round(r['L'], 6)}|{r['ds']}" + (f"|{r['status']}" if os.environ.get("RAID_STAGE_KEYS") else ""), now=now, ts=r["t_status"], side=r["side"], L=r["L"], ext=r["ext"], a1=r["a1"],
                        px=px, rs=r["rs"], cs=r["cs"], verdict=r["verdict"].split(" (")[0].split(":")[0], status=r["status"], sess=r["sess_only"],
                        inside=bool(r["inside"]), kinds=r["kinds"], mss=bool(r["mss"]), mse=r["mss"]["e"] if r["mss"] else None, m5=m5_mss(r["hit"], now, "bear" if r["side"] == 1 else "bull"), disp=bool(r["disp"]), opp=r["opp_lvl"], sig=sig, win=r["win"]))
    return out


def late_reclaims(rs, sl, now):
    """OPTION2 (11 Dec 2026): a SWEPT raid that later closed an H1 bar beyond the level (accepted) and then closed back inside
    (reclaimed). The live raid model keeps such a raid as SWEPT. Stage RECLAIM at the reclaim bar's close; M15 MSS counted only
    after the acceptance."""
    out = []; H1 = [b for b in sl["H1"] if b["t"] + 3600 <= now]; M15 = sl["M15"]
    for r in rs:
        if r["status"] != "SWEPT": continue
        L_, side = r["L"], r["side"]; after = [b for b in H1 if b["t"] + 3600 > r["t_status"]]
        acc = next((b for b in after if (b["c"] > L_ if side == 1 else b["c"] < L_)), None)
        if not acc: continue
        back = next((b for b in after if b["t"] > acc["t"] and (b["c"] < L_ if side == 1 else b["c"] > L_)), None)
        if not back: continue
        m = [dict(b, e=b["t"] + 900) for b in M15 if b["t"] + 900 <= now]
        ev = [e for e in LM.eng.structure(m)[1] if e["type"] == "CHoCH" and e["dir"] == ("bear" if side == 1 else "bull") and e["e"] > acc["t"] + 3600]
        rs2 = r["rs"] - int(bool(r["mss"])) + int(bool(ev))
        ext = max(b["h"] for b in M15 if b["t"] >= r["hit"]) if side == 1 else min(b["l"] for b in M15 if b["t"] >= r["hit"])
        out.append(dict(key=f"{side}|{round(L_, 6)}|{r['ds']}|RECLAIM", now=now, ts=back["t"] + 3600, side=side, L=L_, ext=ext, a1=r["a1"], px=None,
                        rs=rs2, cs=r["cs"], verdict="RECLAIM", status="RECLAIM", sess=r["sess_only"], inside=bool(r["inside"]), kinds=r["kinds"],
                        mss=bool(ev), mse=ev[0]["e"] if ev else None, m5=None, disp=bool(r["disp"]), opp=r["opp_lvl"], sig=True, win=r["win"]))
    return out


def chunk(times):
    out = []
    for t in times:
        try: out += scan(t)
        except Exception as e: print("scan failed", t, type(e).__name__, e, file=sys.stderr)
    return out


def walk(M15, j, sg, e, st, tgts, spread):
    """R for each target (None = opposite level not beyond 1R), stop first in a bar, 24 h max marked at the close."""
    risk = (e - st) * sg; res = {k: None for k in tgts}; end = M15[j]["t"] + 86400 if j < len(M15) else 0; last = None; mfe = 0.0
    for b in M15[j:]:
        if b["t"] >= end: break
        last = b
        for k, tg in tgts.items():
            if res[k] is not None or tg is None: continue
            if (sg == 1 and b["l"] <= st) or (sg == -1 and b["h"] >= st): res[k] = -1.0
            elif (sg == 1 and b["h"] >= tg) or (sg == -1 and b["l"] <= tg): res[k] = (tg - e) * sg / risk
        if all(v is not None or tgts[k] is None for k, v in res.items()): break
        if not ((sg == 1 and b["l"] <= st) or (sg == -1 and b["h"] >= st)): mfe = max(mfe, ((b["h"] if sg == 1 else b["l"]) - e) * sg / risk)
    for k in res:
        if res[k] is None and tgts[k] is not None: res[k] = (last["c"] - e) * sg / risk if last else 0.0
    return {k: (round(v - spread / risk, 3) if v is not None else None) for k, v in res.items()}, round(mfe, 2)


def main():
    d, outp, sym = sys.argv[1], sys.argv[2], sys.argv[3]; w = int(sys.argv[4]) if len(sys.argv) > 4 else os.cpu_count() or 2
    d = os.path.join(d, sym) if os.path.isdir(os.path.join(d, sym)) else d
    init(d); t0 = time.time()
    M15 = C["M15"]; start = (M15[0]["t"] // 900) * 900 + 45 * 86400; stop = M15[-1]["t"] + 900
    grid = list(range(start, stop, 900)); parts = [grid[i::w] for i in range(w)]
    with ProcessPoolExecutor(w, initializer=init, initargs=(d,)) as ex: ev = [x for p in ex.map(chunk, parts) for x in p]
    ev.sort(key=lambda x: x["now"]); first = {}
    for x in ev:
        if x["key"] in first: continue
        if x["now"] - x["ts"] > 2 * 3600: first[x["key"]] = None; continue          # stale stage: live records it, sends nothing
        first[x["key"]] = x
    # MSS-confirmed variant (OPTION2, 10 Dec 2026): per raid, the first scan where the M15 MSS is in (fresh: <= 2 h old), the stage is <= 12 h old
    # and price is still inside the raid extreme. Entry there.
    mfirst = {}
    for x in ev:
        if x["key"] in mfirst or not x["mss"]: continue
        mfirst[x["key"]] = x if (x["now"] - x["mse"] <= 2 * 3600 and x["now"] - x["ts"] <= 12 * 3600) else None
    H1 = C["H1"]; sp = sorted(b["s"] for b in H1 if b.get("s") is not None); spread = (sp[len(sp) // 2] if sp else 0) * M["spec"]["point"]
    mt = [b["t"] for b in M15]; rows = []
    for x in (v for v in first.values() if v):
        sg = -x["side"]; e = x["px"]; st = x["ext"] - sg * 0.15 * x["a1"]; risk = (e - st) * sg
        if risk <= 0: continue
        opp = x["opp"] if x["opp"] is not None and (x["opp"] - e) * sg >= risk else None
        R, mfe = walk(M15, bisect.bisect_left(mt, x["now"]), sg, e, st, {"R1": e + sg * risk, "R15": e + sg * 1.5 * risk, "R2": e + sg * 2 * risk, "Ropp": opp}, spread)
        rows.append(dict(sym=sym, t=x["now"], sg=sg, rs=x["rs"], cs=x["cs"], verdict=x["verdict"], status=x["status"], sess=x["sess"], sig=x["sig"], inside=x["inside"],
                         kinds=x["kinds"], mss=x["mss"], m5=x["m5"], disp=x["disp"], win=x["win"], entry=e, stop=st, risk=risk, spread_r=round(spread / risk, 3), mfe=mfe, **R))
    mrows = []
    for x in (v for v in mfirst.values() if v):
        sg = -x["side"]; e = x["px"]; st = x["ext"] - sg * 0.15 * x["a1"]; risk = (e - st) * sg
        if risk <= 0: continue
        R, mfe = walk(M15, bisect.bisect_left(mt, x["now"]), sg, e, st, {"R1": e + sg * risk, "R15": e + sg * 1.5 * risk, "R2": e + sg * 2 * risk, "Ropp": None}, spread)
        mrows.append(dict(sym=sym, t=x["now"], sg=sg, rs=x["rs"], sess=x["sess"], sig=x["sig"], win=x["win"], entry=e, stop=st, wait=x["now"] - x["ts"], mfe=mfe, **R))
    json.dump({sym: dict(rows=rows, mss_rows=mrows, scans=len(grid), secs=round(time.time() - t0))}, open(outp, "w"))
    print(sym, "raid reversal trades", len(rows), "scans", len(grid), "secs", round(time.time() - t0), file=sys.stderr)


if __name__ == "__main__":
    main()
