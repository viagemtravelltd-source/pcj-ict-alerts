"""TTA Cake backtest (28 Dec 2026, PcJ "let analyze cake alerts").
Replays the live cake_scan.py detection on ~17 months of candles, only data known at the time:
  S6G  sig_candle() engulfing at a level, plan hours (as s6g() FIRED)       entry at the H1 close
  S1   sig_swing() with H4 + D1 agreeing (as s1() FIRED)                    entry at the H4 close, BE at +1R
  S5   s5() replayed on every closed H1 candle (1001-bar window), pending stop order, 3 H1 candles to fill
  S2   s2() replayed on every closed M30 candle (600-bar window), FIRED only, BE at +1R
Exits as the live resolve(): stop, breakeven (S1/S2) or 2R, no time stop (capped at 30 days, marked at the close).
Also a 1R variant (target 1R, no breakeven). Exits walked on M15, stop first when a bar touches both.
Spread (median H1 spread) charged on every trade; S5 entries already carry it.
usage: cake_bt.py DATA_DIR OUT.json SYMBOL"""
import bisect, datetime as dt, json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, ".."))
sys.argv, ARGS = sys.argv[:1], sys.argv[1:]
import cake_scan as K

UTC = dt.timezone.utc


def m30_of(m15):
    out = []
    for b in m15:
        if b["t"] % 1800 == 0: out.append(dict(b, e=b["t"] + 1800))
        elif out and out[-1]["t"] == b["t"] - 900:
            o = out[-1]; o.update(h=max(o["h"], b["h"]), l=min(o["l"], b["l"]), c=b["c"])
    return out


def walk(M15, mt, t0, sg, e, st, tgt, be):
    risk = (e - st) * sg; stop = st; armed = False; last = None
    for b in M15[bisect.bisect_left(mt, t0):]:
        if b["t"] >= t0 + 30 * 86400: break
        last = b
        if (sg == 1 and b["l"] <= stop) or (sg == -1 and b["h"] >= stop): return (stop - e) * sg / risk, b["t"]
        if (sg == 1 and b["h"] >= tgt) or (sg == -1 and b["l"] <= tgt): return (tgt - e) * sg / risk, b["t"]
        if be and not armed and (b["h"] - e if sg == 1 else e - b["l"]) >= risk: armed = True; stop = e
    return ((last["c"] - e) * sg / risk if last else 0.0), (last["t"] if last else t0)


def main():
    d, outp, sym = ARGS[0], ARGS[1], ARGS[2]
    d = os.path.join(d, sym) if os.path.isdir(os.path.join(d, sym)) else d
    M = json.load(open(os.path.join(d, "meta.json"))); C = json.load(open(os.path.join(d, "candles.json")))
    t0 = time.time(); pt = M["spec"]["point"]
    h1 = [dict(b, e=b["t"] + 3600) for b in C["H1"]]; h4r = [dict(b, e=b["t"] + 14400) for b in C["H4"]]
    M15 = C["M15"]; mt = [b["t"] for b in M15]
    sp = sorted(b["s"] for b in h1 if b.get("s") is not None); spread = (sp[len(sp) // 2] if sp else 0) * pt
    h4 = K.merge_h4(h4r); tr4 = K.structure(h4); e4 = [b["e"] for b in h4]; d1 = K.daily(h4); trd = K.structure(d1); ed = [b["e"] for b in d1]
    at4 = lambda t: tr4[bisect.bisect_right(e4, t) - 1] if bisect.bisect_right(e4, t) else None
    atd = lambda t: trd[bisect.bisect_right(ed, t) - 1] if bisect.bisect_right(ed, t) else None
    tg = K.tagf(at4, atd); wk = K.weeks(h1)
    start = M15[0]["t"] + 45 * 86400; end_data = M15[-1]["t"]
    sig = []   # dict(setup, t, sg, entry, stop)
    for s in K.sig_candle(h1, wk, tg):
        if s["pat"] == "engulfing" and s["at"] and K.plan(s): sig.append(dict(setup="S6G", t=s["t"], sg=s["side"], entry=s["entry"], stop=s["stop"]))
    for s in K.sig_swing(h4, tr4, tg):
        if s["al"] and s["d1"]: sig.append(dict(setup="S1", t=s["t"], sg=s["side"], entry=s["entry"], stop=s["stop"]))
    # S5: replay each closed H1 candle
    for j in range(1001, len(h1)):
        if h1[j]["e"] < start: continue
        w = h1[j - 1000:j + 1]
        D = dict(sym=sym, h1=w, a1=K.atr14(w), spread=spread, tr4_at=at4)
        try:
            for x in K.s5(D):
                fill = None
                for b in h1[j + 1:j + 4]:
                    if b["t"] >= x["exp_t"]: break
                    if (x["sg"] == 1 and b["h"] >= x["entry"]) or (x["sg"] == -1 and b["l"] <= x["entry"]): fill = b["t"]; break
                if fill: sig.append(dict(setup="S5", t=fill, sg=x["sg"], entry=x["entry"], stop=x["stop"], nosp=True))
        except Exception as e: print("s5", j, e, file=sys.stderr)
    # S2: replay each closed M30 candle
    m30 = m30_of(M15)
    for j in range(600, len(m30)):
        if m30[j]["e"] < start: continue
        D = dict(m30=m30[j - 599:j + 1], wk=wk, tr4_at=at4)
        try:
            for x in K.s2(D):
                if x["stage"] == "FIRED": sig.append(dict(setup="S2", t=x["t"], sg=x["sg"], entry=x["entry"], stop=x["stop"]))
        except Exception as e: print("s2", j, e, file=sys.stderr)
    trades = []; seen = set()
    for s in sorted(sig, key=lambda z: z["t"]):
        if s["t"] < start or s["t"] >= end_data: continue
        k = (s["setup"], s["t"], s["sg"])
        if k in seen: continue
        seen.add(k)
        risk = (s["entry"] - s["stop"]) * s["sg"]
        if risk <= 0: continue
        cost = 0 if s.get("nosp") else spread / risk
        be = s["setup"] in ("S1", "S2")
        r2, tc = walk(M15, mt, s["t"], s["sg"], s["entry"], s["stop"], s["entry"] + s["sg"] * 2 * risk, be)
        r1, _ = walk(M15, mt, s["t"], s["sg"], s["entry"], s["stop"], s["entry"] + s["sg"] * risk, False)
        trades.append(dict(setup=s["setup"], t=s["t"], sg=s["sg"], entry=s["entry"], stop=s["stop"], R2=round(r2 - cost, 3), R1=round(r1 - cost, 3),
                           cost=round(cost, 3), closed=tc))
    json.dump(dict(symbol=sym, start=start, end=end_data, spread=spread, secs=round(time.time() - t0), trades=trades), open(outp, "w"))
    print(sym, len(trades), "trades", round(time.time() - t0), "s")


if __name__ == "__main__":
    main()
