#!/usr/bin/env python3
"""PcJ Trading Intelligence — XAUUSD H4 FVG BREAK alerts (28 Dec 2026, PcJ "yes" after backtest/fvg_bt.py).
Rule (backtest Jun 2025 - Dec 2026: 226 trades, 47% wins, +76R, PF 1.61; London/NY killzone part PF 1.97):
  an H4 fair value gap that points WITH both the H4 and D1 trend (cake_scan structure), first touch within 10 days of forming:
  trade THROUGH the gap at its near edge (bullish gap in an uptrend -> SELL at its top edge), stop 50 pips, target 100 pips,
  48 h max. Grade A when the touch is 3-12 New York (8 am - 5 pm WAT), else B.
Cards: ARMED (new qualifying gap: the stop order to place), TRIGGERED (first touch, trend still agrees), CANCELLED (trend changed
before the touch), RESULT. Alerts only to PcJ (FTMO notice channel, as ICT v2.4). READ-ONLY: GET calls to the price feed only;
never places an order. State: inst/data/fvg_state.json (committed by the scan loop). Settings: config.json "fvg_break"."""
import bisect, datetime as dt, json, os, sys, tempfile
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.argv = sys.argv[:1]; sys.path.insert(0, HERE)
import alert_scan as A
import cake_scan as K

CFG = A.CFG.get("fvg_break", {})
SYM = CFG.get("symbol", "XAUUSD"); P = 0.1; SL, TP = CFG.get("stop_pips", 50), CFG.get("target_pips", 100)
LIVE, HOLD = 10 * 86400, 48 * 3600
LABEL = "🟨 [H4 FVG BREAK]"
STATE = os.path.join(HERE, "inst", "data", "fvg_state.json")
NOW = A.NOW; NY = ZoneInfo("America/New_York"); WAT = ZoneInfo("Africa/Lagos")
wat = lambda t, f="%a %d %b %H:%M": dt.datetime.fromtimestamp(t, WAT).strftime(f)
px = lambda v: "%.2f" % v


def send(text):
    return A.PX.notify(text, label=LABEL + "\n")


def trend_fns(h4):
    hb = [dict(b, e=b["t"] + 14400) for b in h4]; tr = K.structure(hb); e4 = [b["e"] for b in hb]
    d1 = K.daily(hb); trd = K.structure(d1); ed = [b["e"] for b in d1]
    f = lambda T, E: (lambda t: (lambda k: {"bull": 1, "bear": -1}.get(T[k]) if k >= 0 else None)(bisect.bisect_right(E, t) - 1))
    return f(tr, e4), f(trd, ed)


def grade(t): return "A" if 3 <= dt.datetime.fromtimestamp(t, NY).hour < 12 else "B"


def order_lines(g):
    sd = -g["sg"]; e = g["edge"]
    return ("%s STOP %s (%s edge of the %s H4 gap %s – %s)\nSL %s (50 pips) · TP %s (100 pips) · 48 h max" % (
        "SELL" if sd == -1 else "BUY", px(e), "top" if g["sg"] == 1 else "bottom", "bullish" if g["sg"] == 1 else "bearish",
        px(g["lo"]), px(g["hi"]), px(e - sd * SL * P), px(e + sd * TP * P)))


def main():
    if CFG.get("paused") or not CFG.get("enabled", True): print("fvg break paused"); return
    u = dt.datetime.fromtimestamp(NOW, dt.timezone.utc)
    if u.weekday() == 5 or (u.weekday() == 4 and u.hour >= 21) or (u.weekday() == 6 and u.hour < 22): print("fvg break: market closed"); return
    try: st = json.load(open(STATE))
    except Exception: st = {}
    G = st.setdefault("gaps", {}); TR = st.setdefault("trades", [])
    fd, A.HDR = tempfile.mkstemp(); os.write(fd, ("x-api-key: " + A.KEY).encode()); os.close(fd); os.chmod(A.HDR, 0o600)
    try:
        bs = SYM + A.CFG["broker_suffix"]
        h4 = [b for b in A.bars(bs, "H4", [1001, 401]) if b["t"] + 14400 <= NOW]
        m15 = [b for b in A.bars(bs, "M15", [1001, 501]) if b["t"] + 900 <= NOW]
    finally:
        os.remove(A.HDR)
    if len(h4) < 100 or not m15: print("fvg break: no candles"); return
    t4, td = trend_fns(h4); mt = [b["t"] for b in m15]
    # ---- gaps of the last 10 days
    for i in range(2, len(h4)):
        a, c = h4[i - 2], h4[i]; born = c["t"] + 14400
        if born < NOW - LIVE or born < m15[0]["t"]: continue
        for sg, lo, hi in ((1, a["h"], c["l"]), (-1, c["h"], a["l"])):
            if hi <= lo: continue
            key = "%d|%d" % (sg, c["t"])
            g = G.get(key)
            if g is None:
                g = G[key] = dict(sg=sg, lo=lo, hi=hi, edge=hi if sg == 1 else lo, born=born, status="live")
            if g["status"] != "live": continue
            touch = None
            for b in m15[bisect.bisect_left(mt, born):]:
                if (sg == 1 and b["l"] <= hi) or (sg == -1 and b["h"] >= lo): touch = b; break
            aligned_now = t4(NOW) == sg and td(NOW) == sg
            if touch is None:
                if NOW - born > LIVE: g["status"] = "expired"; continue
                if aligned_now and not g.get("arm_sent") and not g.get("cancel_sent"):
                    g["arm_sent"] = NOW
                    send("⏳ ARMED · XAUUSD %s\n%s\n\nQualifies: %s H4 gap with the H4 and D1 trend %s. Price now %s.\n"
                         "Triggers on the FIRST touch of %s. Grade A if it triggers 8 am – 5 pm WAT, else B. Valid to %s WAT.\n"
                         "If the trend changes before the touch I will cancel it.\nBacktest: PF 1.61 (A-grade 1.97), 47%% wins at 2R. Alerts only, no FTMO." % (
                             "SELL" if sg == 1 else "BUY", order_lines(g), "bullish" if sg == 1 else "bearish", "up" if sg == 1 else "down",
                             px(m15[-1]["c"]), px(g["edge"]), wat(born + LIVE)))
                elif g.get("arm_sent") and not aligned_now and not g.get("cancel_sent"):
                    g["cancel_sent"] = NOW
                    send("🚫 CANCELLED · XAUUSD %s STOP %s\nThe H4/D1 trend no longer agrees with the gap. Remove the order." % ("SELL" if sg == 1 else "BUY", px(g["edge"])))
                continue
            # ---- touched: decide at the touch time, as the backtest
            g["status"] = "touched"; g["touch"] = touch["t"]
            gap_open = (sg == 1 and touch["o"] < hi) or (sg == -1 and touch["o"] > lo)
            ref = touch["o"] if gap_open else g["edge"]
            ok = t4(touch["t"]) == sg and td(touch["t"]) == sg
            if not ok or NOW - touch["t"] > 3 * 3600:
                if g.get("arm_sent") and not g.get("cancel_sent"):
                    g["cancel_sent"] = NOW
                    send("🚫 VOID · XAUUSD %s STOP %s\nTouched at %s WAT but the H4/D1 trend no longer agreed. No trade." % ("SELL" if sg == 1 else "BUY", px(g["edge"]), wat(touch["t"], "%H:%M")))
                continue
            sd = -sg; gr = grade(touch["t"])
            tr = dict(key=key, sd=sd, entry=ref, stop=ref - sd * SL * P, tp=ref + sd * TP * P, t=touch["t"], grade=gr, status="open")
            TR.append(tr)
            send("🔔 TRIGGERED · XAUUSD %s · Grade %s\nEntry %s (touched %s WAT) · SL %s · TP %s · close by %s WAT\nPrice now %s.\n"
                 "First touch of the %s H4 gap %s – %s with the H4 and D1 trend %s: trading through it.\nAlerts only, no FTMO." % (
                     "SELL" if sd == -1 else "BUY", gr, px(ref), wat(touch["t"], "%H:%M"), px(tr["stop"]), px(tr["tp"]), wat(touch["t"] + HOLD, "%a %H:%M"),
                     px(m15[-1]["c"]), "bullish" if sg == 1 else "bearish", px(lo), px(hi), "up" if sg == 1 else "down"))
    # ---- results
    for tr in TR:
        if tr["status"] != "open": continue
        sd = tr["sd"]; res = None
        for n, b in enumerate(m15[bisect.bisect_left(mt, tr["t"]):]):
            if b["t"] >= tr["t"] + HOLD: break
            if n == 0: b = dict(b, h=tr["entry"]) if sd == -1 else dict(b, l=tr["entry"])
            if (sd == 1 and b["l"] <= tr["stop"]) or (sd == -1 and b["h"] >= tr["stop"]): res = (-1.0, "stop", b["t"]); break
            if (sd == 1 and b["h"] >= tr["tp"]) or (sd == -1 and b["l"] <= tr["tp"]): res = (2.0, "target", b["t"]); break
        if res is None and NOW >= tr["t"] + HOLD:
            res = (round((m15[-1]["c"] - tr["entry"]) * sd / (SL * P), 2), "48 h close", NOW)
        if res:
            tr.update(status="closed", r=res[0], reason=res[1], closed=res[2])
            R = [x["r"] for x in TR if x["status"] == "closed"]
            send("%s RESULT · XAUUSD %s %s (grade %s): %s, %+.2fR\nRecord: %d trades, %d%% wins, %+.1fR." % (
                "✅" if res[0] > 0 else "❌", "SELL" if sd == -1 else "BUY", px(tr["entry"]), tr["grade"], res[1], res[0],
                len(R), round(100 * sum(r > 0 for r in R) / len(R)), sum(R)))
    st["gaps"] = {k: v for k, v in G.items() if v["born"] > NOW - 20 * 86400}
    st["trades"] = TR[-500:]; st["last_run"] = NOW
    os.makedirs(os.path.dirname(STATE), exist_ok=True); json.dump(st, open(STATE, "w"), indent=0, sort_keys=True)
    print("fvg break %s WAT | gaps %d live | open trades %d" % (wat(NOW), sum(1 for g in G.values() if g["status"] == "live"), sum(1 for t in TR if t["status"] == "open")))


if __name__ == "__main__":
    main()
