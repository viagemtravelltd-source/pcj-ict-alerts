"""H4 FVG touch backtest on XAUUSD (28 Dec 2026, PcJ: "when price touches FVG H4 it always reaches 50 to 100 pips either way").
FVG: 3 H4 candles, bullish when low[i] > high[i-2] (zone high[i-2]..low[i]), bearish when high[i] < low[i-2]. Live from the close of
candle i for 10 days; only the FIRST touch counts (M15 candle trading into the zone). From the touched edge:
  - max move up / down within 4, 8, 24, 48 h; which of +/-50 and +/-100 pips is reached first (pip = 0.1 on gold)
  - baseline: the same numbers from every H4 open (does a touch move more than any random moment?)
  - trades at the touched edge, with the gap (bounce) and against it (break), stop 50 pips, TP 50 / 100 pips, 48 h max, spread charged
usage: fvg_bt.py DATA_DIR OUT.json SYMBOL [H4|H1]   (H1: gaps of 3 H1 candles, live 3 days)"""
import bisect, datetime as dt, json, os, statistics, sys

NY = None
try:
    from zoneinfo import ZoneInfo; NY = ZoneInfo("America/New_York")
except Exception: pass


def pipsz(sym): return 0.1 if sym == "XAUUSD" else 0.01 if sym in ("XAGUSD", "USOIL") or sym.endswith("JPY") else 1.0 if sym in ("BTCUSD", "USTEC") else 0.0001


def excursion(M15, mt, t0, ref, P, skip=0):
    """skip: on the touching candle, the side price came FROM happened before the touch: ignore it (1 = its high, -1 = its low)."""
    j = bisect.bisect_left(mt, t0); out = {}; first = {}
    up = dn = 0.0
    for n, b in enumerate(M15[j:]):
        if b["t"] >= t0 + 48 * 3600: break
        hi = ref if (n == 0 and skip == 1) else b["h"]; lo = ref if (n == 0 and skip == -1) else b["l"]
        u = (hi - ref) / P; d = (ref - lo) / P
        for lv in (50, 100):
            if lv not in first:
                hu, hd = u >= lv, d >= lv
                if hu and hd: first[lv] = "both"
                elif hu: first[lv] = "up"
                elif hd: first[lv] = "down"
        up = max(up, u); dn = max(dn, d)
        for h in (4, 8, 24, 48):
            if b["t"] < t0 + h * 3600: out[h] = (round(up, 1), round(dn, 1))
    return out, first


def trade(M15, mt, t0, e, sg, P, sl, tp, cost, skip=0):
    st = e - sg * sl * P; tg = e + sg * tp * P; last = None
    for n, b in enumerate(M15[bisect.bisect_left(mt, t0):]):
        if b["t"] >= t0 + 48 * 3600: break
        last = b
        if n == 0 and skip: b = dict(b, h=e) if skip == 1 else dict(b, l=e)
        if (sg == 1 and b["l"] <= st) or (sg == -1 and b["h"] >= st): return -1.0 - cost
        if (sg == 1 and b["h"] >= tg) or (sg == -1 and b["l"] <= tg): return tp / sl - cost
    return ((last["c"] - e) * sg / (sl * P) if last else 0) - cost


def ctx_fns(H4):
    """H4 and D1 trend (cake_scan.structure: break of the last confirmed swing), known at time t."""
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")); av = sys.argv; sys.argv = av[:1]
    import cake_scan as K; sys.argv = av
    h4 = [dict(b, e=b["t"] + 14400) for b in H4]; tr = K.structure(h4); e4 = [b["e"] for b in h4]
    d1 = K.daily(h4); trd = K.structure(d1); ed = [b["e"] for b in d1]
    f = lambda T, E: (lambda t: (lambda k: {"bull": 1, "bear": -1}.get(T[k]) if k >= 0 else None)(bisect.bisect_right(E, t) - 1))
    return f(tr, e4), f(trd, ed)


def main():
    d, outp, sym = sys.argv[1:4]; TF = sys.argv[4] if len(sys.argv) > 4 else "H4"
    TS = {"H4": 4 * 3600, "H1": 3600}[TF]; LIVE = {"H4": 10 * 86400, "H1": 3 * 86400}[TF]
    d = os.path.join(d, sym) if os.path.isdir(os.path.join(d, sym)) else d
    M = json.load(open(os.path.join(d, "meta.json"))); C = json.load(open(os.path.join(d, "candles.json")))
    P = pipsz(sym); H4 = C["H4"]; M15 = C["M15"]; mt = [b["t"] for b in M15]
    sp = sorted(b["s"] for b in C["H1"] if b.get("s") is not None); spread = (sp[len(sp) // 2] if sp else 0) * M["spec"]["point"]
    end = M15[-1]["t"] - 48 * 3600; touches = []; t4, td = ctx_fns(H4)
    G = C[TF]
    sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
    from cake_scan import atr14
    GA = atr14(G)
    for i in range(2, len(G)):
        a, c = G[i - 2], G[i]
        for sg, lo, hi in ((1, a["h"], c["l"]), (-1, c["h"], a["l"])):
            if hi <= lo: continue
            born = c["t"] + TS; size = (hi - lo) / P
            edge = hi if sg == 1 else lo
            for b in M15[bisect.bisect_left(mt, born):]:
                if b["t"] >= born + LIVE or b["t"] > end: break
                if (sg == 1 and b["l"] <= hi) or (sg == -1 and b["h"] >= lo):
                    # touched: from the edge. A candle that opens inside / beyond the zone (gap) uses its open
                    ref = edge if (sg == 1 and b["o"] >= hi) or (sg == -1 and b["o"] <= lo) else b["o"]
                    gap = (sg == 1 and b["o"] < hi) or (sg == -1 and b["o"] > lo)
                    skip = 0 if gap else sg
                    ex, first = excursion(M15, mt, b["t"], ref, P, skip)
                    cost = spread / P
                    tr = {f"{k}_{tp}": round(trade(M15, mt, b["t"], ref, s_, P, 50, tp, cost / 50, skip), 3)
                          for k, s_ in (("bounce", sg), ("break", -sg)) for tp in (50, 100)}
                    # confirmation: an M15 candle CLOSES through the far edge of the gap within 2 h of the touch: enter (break) at that close
                    far = lo if sg == 1 else hi; conf = {}
                    k0 = bisect.bisect_left(mt, b["t"])
                    for cb in M15[k0:k0 + 8]:
                        if (cb["c"] - far) * -sg > 0:
                            ct = cb["t"] + 900
                            conf = {f"conf_{tp}": round(trade(M15, mt, ct, cb["c"], -sg, P, 50, tp, cost / 50), 3) for tp in (50, 100)}
                            conf["conf_wait_m"] = (ct - b["t"]) // 60; break
                    # ATR-scaled version for other instruments: stop 0.25 x H4 ATR (about 50 pips on gold), target 2x stop
                    a_ = GA[i] or 0
                    if a_ > 0:
                        sl_p = 0.25 * a_ / P
                        conf["atr_stop_pips"] = round(sl_p, 1)
                        conf["batr_100"] = round(trade(M15, mt, b["t"], ref, -sg, P, sl_p, 2 * sl_p, cost / sl_p, skip), 3)
                        conf["batr_50"] = round(trade(M15, mt, b["t"], ref, -sg, P, sl_p, sl_p, cost / sl_p, skip), 3)
                    ny = dt.datetime.fromtimestamp(b["t"], NY).hour if NY else None
                    touches.append(dict(t=b["t"], born=born, sg=sg, size=round(size, 1), wait_h=round((b["t"] - born) / 3600, 1), ny_hour=ny,
                                        h4=t4(b["t"]), d1=td(b["t"]), **conf,
                                        ex={str(k): v for k, v in ex.items()}, first=first, **tr))
                    break
    base = []
    for b in H4:
        if b["t"] < M15[0]["t"] or b["t"] > end: continue
        ex, first = excursion(M15, mt, b["t"], b["o"], P); base.append(dict(t=b["t"], ex={str(k): v for k, v in ex.items()}, first=first))
    json.dump(dict(symbol=sym, tf=TF, pip=P, spread_pips=round(spread / P, 1), start=M15[0]["t"], end=M15[-1]["t"], touches=touches, base=base), open(outp, "w"))
    print(sym, len(touches), "touches", len(base), "baseline")


if __name__ == "__main__":
    main()
