#!/usr/bin/env python3
"""PcJ Trading Intelligence — TTA Cake Setup alert scanner (Universal v3.0, section 10A). Runs after v311_scan.py in each slot.

Sends a Telegram / WhatsApp message (same chat as the other scanners, first line 🍰 [TTA CAKE]) when a graded Cake setup
forms on closed candles of the same MetaTrader feed:

  S6G  Gold engulfing at a level, 2R (XAUUSD)              GET READY  last H1 candle reached a level against the H4 trend
                                                           FIRED      H1 engulfing closed back on the right side: enter at the close
  S1   Cake swing, H4 fractal, 2R + BE at +1R              GET READY  confirmed 3-candle H4 fractal against the trend, H4 + D1 agree
       (XAUUSD, XAGUSD, EURUSD)                            FIRED      2nd / 3rd H4 candle closed beyond the post-fractal candle
  S5   Trendline bounce, pending stop, 2R                  SETUP      first touch of a gentle H1 line with the H4 trend: stop order
       (XAGUSD, EURUSD)                                    FILLED     the stop order was hit within 3 H1 candles
  S2   WPSR break-and-retest, M30, BE at 1R, 2R (XAGUSD)   GET READY  M30 closed through the WPSR zone edge / Friday high-low
                                                           FIRED      retest held and the trigger candle closed
  RESULT  every FIRED / FILLED card is logged as a paper trade (cake_alerts.json) and its stop / target / breakeven is reported.

S6G and S1 detection is cake_test.py from the prompt, unchanged (the code behind runs 8-9). S5 and S2 follow the run 7
mechanisation written in section 12 (their test code is not in the prompt).
READ-ONLY: GET calls to the price feed only. It never places, changes or closes an order. No credentials in this file.
Settings: config.json "cake" (paused, equity, risk_pct, get_ready_alerts, setups -> instruments).
"""
import bisect, datetime as dt, json, os, statistics, sys, tempfile
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.argv = sys.argv[:1]
sys.path.insert(0, HERE)
import alert_scan as A                                   # shares the feed calls, Telegram / WhatsApp send and config

CFG = A.CFG.get("cake", {})
A.LABEL = "🍰 [TTA CAKE]"
STATE = os.path.join(HERE, "cake_state.json"); LOGP = os.path.join(HERE, "cake_alerts.json")
NOW = A.NOW
NY = ZoneInfo("America/New_York"); WAT = ZoneInfo("Africa/Lagos"); UTC = dt.timezone.utc
utc = lambda t: dt.datetime.fromtimestamp(t, UTC)
wat = lambda t, f="%a %d %b, %I:%M %p": dt.datetime.fromtimestamp(t, WAT).strftime(f).replace(" 0", " ").lstrip("0")
px = A.px
DEFAULT_SETUPS = {"S6G": ["XAUUSD"], "S1": ["XAUUSD", "XAGUSD", "EURUSD"], "S5": ["XAGUSD", "EURUSD"], "S2": ["XAGUSD"]}
NAME = {"S6G": "Gold engulfing at a level", "S1": "Cake swing (H4 fractal)", "S5": "Trendline bounce", "S2": "WPSR break-and-retest"}
STATUS = {  # section 10A status lines, copied onto every card as the prompt requires
    "S6G": "PAPER CANDIDATE (run 8): 509 trades over 7.5 years of XAUUSD, 40% wins, +0.17R/trade; +0.15R on the years not used to design it. Losing runs of 6-8 are normal.",
    "S1": "WEAK PAPER CANDIDATE (run 9): with D1 agreeing +0.11R over 7.5 years of gold (312 trades); 18 months: XAUUSD +0.32R, XAGUSD +0.26R, EURUSD +0.25R.",
    "S5": "NOT QUALIFIED overall (run 7, -0.12R); positive only on XAGUSD +0.26R (44) and EURUSD +0.29R (38), 18 months: paper-log only.",
    "S2": "NOT QUALIFIED (runs 1-7, -0.04R over 643); XAGUSD the only positive instrument (+0.26R, 101). Paper only, grade B at most."}
BAR = "━━━━━━━━━━━━━━━━"


def pip(sym): return 0.1 if sym == "XAUUSD" else 0.01 if sym in ("XAGUSD", "USOIL") or sym.endswith("JPY") else 1.0 if sym in ("BTCUSD", "USTEC", "US30") else 0.0001


# ------------------------------------------------------------------ cake_test.py (prompt PART B), unchanged
def is_sh(b, i): return b[i]["h"] > max(b[i-2]["h"], b[i-1]["h"], b[i+1]["h"], b[i+2]["h"])
def is_sl(b, i): return b[i]["l"] < min(b[i-2]["l"], b[i-1]["l"], b[i+1]["l"], b[i+2]["l"])
def structure(b):
    n = len(b); trend = None; sh = sl = None; tr = [None] * n
    for j in range(n):
        c = b[j]["c"]
        if sh is not None and c > sh: trend = "bull"; sh = None
        elif sl is not None and c < sl: trend = "bear"; sl = None
        i = j - 2
        if i >= 2:
            if is_sh(b, i): sh = b[i]["h"]
            if is_sl(b, i): sl = b[i]["l"]
        tr[j] = trend
    return tr
def atr14(b):
    n = len(b); a = [None] * n; tr = [0.0] * n
    for i in range(n): tr[i] = b[i]["h"] - b[i]["l"] if i == 0 else max(b[i]["h"] - b[i]["l"], abs(b[i]["h"] - b[i-1]["c"]), abs(b[i]["l"] - b[i-1]["c"]))
    if n >= 14:
        a[13] = sum(tr[:14]) / 14
        for i in range(14, n): a[i] = (a[i-1] * 13 + tr[i]) / 14
    return a
def merge_h4(src):
    o = []; carry = None
    for b in src:
        u = utc(b["t"])
        if u.weekday() == 6: carry = b; continue
        if carry is not None: b = dict(b, o=carry["o"], h=max(b["h"], carry["h"]), l=min(b["l"], carry["l"])); carry = None
        if u.weekday() == 4 and u.hour == 20 and o and dt.datetime(u.year, u.month, u.day, 17, tzinfo=NY).astimezone(UTC).hour <= 21:
            p = o[-1]; o[-1] = dict(p, h=max(p["h"], b["h"]), l=min(p["l"], b["l"]), c=b["c"], e=b["e"]); continue
        o.append(b)
    return o
def daily(h4):
    dd = {}
    for b in h4:
        k = utc(b["t"]).date(); x = dd.get(k)
        if x is None: dd[k] = dict(t=b["t"], o=b["o"], h=b["h"], l=b["l"], c=b["c"], e=b["e"])
        else: x["h"] = max(x["h"], b["h"]); x["l"] = min(x["l"], b["l"]); x["c"] = b["c"]; x["e"] = b["e"]
    return [dd[k] for k in sorted(dd)]
def weeks(h1):
    W = []; st = 0
    for i in range(1, len(h1) + 1):
        if i == len(h1) or h1[i]["t"] - h1[i-1]["t"] > 40 * 3600: W.append((st, i - 1)); st = i
    out = []
    for n in range(1, len(W)):
        a, z = W[n]; pa, pz = W[n-1]; t0 = h1[a]["t"]
        zb = [b for b in h1[a:z+1] if b["t"] < t0 + 8 * 3600]; fb = [b for b in h1[pa:pz+1] if b["t"] >= h1[pz]["t"] - 24 * 3600]
        if len(zb) < 6 or len(fb) < 10: continue
        out.append(dict(ready=t0 + 8 * 3600, end=h1[z]["e"], ZH=max(b["h"] for b in zb), ZL=min(b["l"] for b in zb), FH=max(b["h"] for b in fb), FL=min(b["l"] for b in fb)))
    return out
def tagf(trend_at, d1_at):
    def f(t, sd):
        n = dt.datetime.fromtimestamp(t, NY); want = "bull" if sd == 1 else "bear"
        return dict(al=trend_at(t) == want, d1=d1_at(t) == want, wd=n.weekday(), ses=3 <= n.hour < 16)
    return f
def sig_candle(h1, wk, tg):
    A = atr14(h1); S = []; wr = [w["ready"] for w in wk]; day = {}
    for b in h1:
        k = utc(b["t"]).date(); x = day.setdefault(k, [b["h"], b["l"]]); x[0] = max(x[0], b["h"]); x[1] = min(x[1], b["l"])
    days = sorted(day)
    for j in range(20, len(h1)):
        a = A[j]
        if not a: continue
        x, p, q = h1[j], h1[j-1], h1[j-2]
        for sd in (1, -1):
            body = lambda b: (b["c"] - b["o"]) * sd; rng = x["h"] - x["l"]; pat = None
            lw = (min(x["o"], x["c"]) - x["l"]) if sd == 1 else (x["h"] - max(x["o"], x["c"])); uw = (x["h"] - max(x["o"], x["c"])) if sd == 1 else (min(x["o"], x["c"]) - x["l"]); bd = abs(x["c"] - x["o"])
            prior = (h1[j-1]["c"] - h1[j-5]["c"]) * sd < 0
            if body(p) < 0 and body(x) > 0 and (x["c"] - p["o"]) * sd >= 0 and (x["o"] - p["c"]) * sd <= 0 and bd > 0.3 * a: pat = "engulfing"
            elif prior and bd > 0 and lw >= 2 * bd and uw <= bd and rng > 0.6 * a: pat = "hammer / shooting star"
            elif body(q) < -0.5 * a and abs(p["c"] - p["o"]) < 0.3 * abs(q["c"] - q["o"]) and body(x) > 0 and (x["c"] - (q["o"] + q["c"]) / 2) * sd > 0: pat = "morning / evening star"
            if not pat: continue
            seg = (x, p, q) if pat.startswith("morning") else (x, p) if pat == "engulfing" else (x,)
            ext = min(b["l"] for b in seg) if sd == 1 else max(b["h"] for b in seg); stop = ext - sd * 0.15 * a; risk = (x["c"] - stop) * sd
            if risk <= 0: continue
            lv = []; k = bisect.bisect_right(wr, x["t"]) - 1
            if k >= 0 and x["t"] < wk[k]["end"]: lv += [wk[k][nm] for nm in ("ZH", "ZL", "FH", "FL")]
            i = bisect.bisect_left(days, utc(x["t"]).date())
            if i > 0: lv += day[days[i-1]]
            at = any((ext - L) * sd <= 0.25 * a and (x["c"] - L) * sd >= 0 for L in lv)
            S.append(dict(t=x["e"], side=sd, entry=x["c"], stop=stop, risk=risk, pat=pat, at=at, **tg(x["t"], sd)))
    return sorted(S, key=lambda s: s["t"])
def sig_swing(h4, tr, tg):
    A = atr14(h4); S = []
    for m in range(20, len(h4)):
        for sd in (1, -1):
            for i in (m - 2, m - 3):
                lo = (lambda k: h4[k]["l"]) if sd == 1 else (lambda k: -h4[k]["h"])
                if not (lo(i) < lo(i-1) and lo(i) < lo(i+1)): continue
                if i == m - 3 and (h4[m-1]["c"] - h4[m-1]["o"]) * sd > 0 and (h4[m-1]["c"] - (h4[i+1]["h"] if sd == 1 else h4[i+1]["l"])) * sd > 0: continue
                x = h4[m]; ref = h4[i+1]["h"] if sd == 1 else h4[i+1]["l"]
                if (x["c"] - x["o"]) * sd > 0 and (x["c"] - ref) * sd > 0 and A[m]:
                    ext = h4[i]["l"] if sd == 1 else h4[i]["h"]; c = x["c"]
                    stop = min(c - 2 * A[m], ext - 0.15 * A[m]) if sd == 1 else max(c + 2 * A[m], ext + 0.15 * A[m]); risk = (c - stop) * sd
                    g = tg(x["t"], sd); g["al"] = tr[m] == ("bull" if sd == 1 else "bear")
                    S.append(dict(t=x["e"], side=sd, entry=c, stop=stop, risk=risk, **g)); break
    return sorted(S, key=lambda s: s["t"])
# ------------------------------------------------------------------ end of cake_test.py code


def plan(s): return s["al"] and s["wd"] in (0, 1, 2, 3) and s["ses"]          # cake_test.py ROWS: H4 trend, Mon-Thu, London / NY


def levels_at(h1, wk, t):
    """The S6G levels in force for an H1 candle opening at t, with names (same set as sig_candle)."""
    out = []; k = bisect.bisect_right([w["ready"] for w in wk], t) - 1
    if k >= 0 and t < wk[k]["end"]:
        w = wk[k]; out += [("WPSR zone high", w["ZH"]), ("WPSR zone low", w["ZL"]), ("Friday high", w["FH"]), ("Friday low", w["FL"])]
    d0 = utc(t).date(); prev = [b for b in h1 if utc(b["t"]).date() < d0]
    if prev:
        pd_ = utc(prev[-1]["t"]).date(); pb = [b for b in prev if utc(b["t"]).date() == pd_]
        out += [("previous day high", max(b["h"] for b in pb)), ("previous day low", min(b["l"] for b in pb))]
    return out


# ------------------------------------------------------------------ S6G
def s6g(D):
    """FIRED: the last closed H1 candle is an S6G engulfing. GET READY: it reached a level against the H4 trend in plan hours."""
    h1, wk, tg = D["h1"], D["wk"], D["tg"]; x = h1[-1]; out = []
    for s in sig_candle(h1, wk, tg):
        if s["t"] == x["e"] and s["pat"] == "engulfing" and s["at"] and plan(s):
            sd = s["side"]; ext = s["stop"] + sd * 0.15 * D["a1"][-1]
            lv = [nm + " " + px(L) for nm, L in levels_at(h1, wk, x["t"]) if (ext - L) * sd <= 0.25 * D["a1"][-1] and (x["c"] - L) * sd >= 0]
            out.append(dict(setup="S6G", stage="FIRED", sg=sd, t=x["e"], entry=s["entry"], stop=s["stop"], risk=s["risk"], rr=2.0, be=False,
                            why="H1 %s engulfing at %s · H4 trend %s" % ("bullish" if sd == 1 else "bearish", ", ".join(lv) or "a level", "up" if sd == 1 else "down"),
                            exp="enter at this close only: if missed, the setup is gone"))
    a = D["a1"][-1]
    if a and not out:
        for sd in (1, -1):
            g = D["tg"](x["t"], sd); nxt = D["tg"](x["e"], sd)
            if not (plan(g) and plan(nxt)) or (x["c"] - x["o"]) * sd >= 0: continue
            ext = x["l"] if sd == 1 else x["h"]
            lv = [(nm, L) for nm, L in levels_at(h1, wk, x["e"]) if (ext - L) * sd <= 0.25 * a and (x["c"] - L) * sd >= -0.25 * a]
            if not lv: continue
            nm, L = min(lv, key=lambda z: abs(z[1] - ext))
            close_at = max(x["o"], L) if sd == 1 else min(x["o"], L)
            out.append(dict(setup="S6G", stage="GET READY", sg=sd, t=x["e"], level=(nm, L),
                            text="The H1 candle that closed %s WAT ran into the %s %s against the H4 trend (%s).\nS6G FIRES if the next H1 candle opens at or %s %s, closes at or %s %s with a body over %s (0.3 ATR) and back %s the level." % (
                                wat(x["e"], "%I:%M %p"), nm, px(L), "up" if sd == 1 else "down", "below" if sd == 1 else "above", px(x["c"]),
                                "above" if sd == 1 else "below", px(close_at), px(0.3 * a), "above" if sd == 1 else "below")))
    return out


# ------------------------------------------------------------------ S1
def s1(D):
    """FIRED: an S1 trigger on the last closed H4 candle with H4 and D1 agreeing. GET READY: the last H4 close confirmed a fractal."""
    h4, tr4, tg = D["h4"], D["tr4"], D["tg"]; L = len(h4) - 1; out = []
    for s in sig_swing(h4, tr4, tg):
        if s["t"] == h4[-1]["e"] and s["al"] and s["d1"]:
            sd = s["side"]
            out.append(dict(setup="S1", stage="FIRED", sg=sd, t=s["t"], entry=s["entry"], stop=s["stop"], risk=s["risk"], rr=2.0, be=True,
                            why="H4 fractal %s, trigger candle closed beyond it · H4 and D1 trend %s" % ("low" if sd == 1 else "high", "up" if sd == 1 else "down"),
                            exp="no time stop: exit only at the stop, breakeven or 2R"))
    i = L - 1; a = D["a4"][-1]
    if a and i >= 2:
        for sd in (1, -1):
            lo = (lambda k: h4[k]["l"]) if sd == 1 else (lambda k: -h4[k]["h"])
            if not (lo(i) < lo(i-1) and lo(i) < lo(i+1)): continue
            g = tg(h4[L]["t"], sd)
            if not (tr4[L] == ("bull" if sd == 1 else "bear") and g["d1"]): continue
            ref = h4[L]["h"] if sd == 1 else h4[L]["l"]; ext = h4[i]["l"] if sd == 1 else h4[i]["h"]
            stop = min(ref - 2 * a, ext - 0.15 * a) if sd == 1 else max(ref + 2 * a, ext + 0.15 * a)
            out.append(dict(setup="S1", stage="GET READY", sg=sd, t=h4[L]["e"],
                            text="Confirmed H4 fractal %s %s · H4 and D1 trend %s.\nS1 FIRES if one of the next two H4 candles (closing about %s and %s WAT) is a %s candle that closes %s %s.\nRough stop if it fires near there: %s (2 x H4 ATR or beyond the fractal); 2R target, breakeven at +1R.\nCancelled by an H4 close %s %s (BMS) or if the 2nd candle does not trigger." % (
                                "low" if sd == 1 else "high", px(ext), "up" if sd == 1 else "down", wat(h4[L]["e"] + 14400, "%I:%M %p"), wat(h4[L]["e"] + 28800, "%I:%M %p"),
                                "bull" if sd == 1 else "bear", "above" if sd == 1 else "below", px(ref), px(stop), "below" if sd == 1 else "above", px(D["bms"].get(sd) or ext))))
    return out


# ------------------------------------------------------------------ S5 (run 7 mechanisation)
def s5(D):
    """First touch of a gentle H1 trend line (two 5-candle fractals) with the H4 trend: a pending stop order card."""
    h1, a1 = D["h1"], D["a1"]; P = pip(D["sym"]); sp = D["spread"]; j = len(h1) - 1; x = h1[j]; out = []
    lows = [i for i in range(2, j - 1) if is_sl(h1, i)]; highs = [i for i in range(2, j - 1) if is_sh(h1, i)]
    for sd, piv in ((1, lows), (-1, highs)):
        if D["tr4_at"](x["t"]) != ("bull" if sd == 1 else "bear") or len(piv) < 2: continue
        i1, i2 = piv[-2], piv[-1]; v = (lambda k: h1[k]["l"]) if sd == 1 else (lambda k: h1[k]["h"])
        a = a1[i2]
        if not a or j < i2 + 3: continue
        slope = (v(i2) - v(i1)) / (i2 - i1)
        if not (0 < slope * sd <= 0.1 * a): continue                              # with the trend and gentle
        line = lambda k: v(i1) + slope * (k - i1)
        if any((h1[k]["c"] - line(k)) * sd < 0 for k in range(i1, j + 1)): continue   # closed through: broken
        reach = lambda k: (h1[k]["l"] if sd == 1 else h1[k]["h"])
        touch = [k for k in range(i2 + 3, j + 1) if (reach(k) - line(k)) * sd <= P]
        if not touch or touch[0] != j: continue                                  # the first touch must be this candle
        entry = (x["h"] + 2 * P + sp) if sd == 1 else (x["l"] - 2 * P - sp)
        stop = (x["l"] - 5 * P) if sd == 1 else (x["h"] + 5 * P)
        if (entry - stop) * sd < 12 * P: stop = entry - sd * 12 * P
        risk = (entry - stop) * sd
        opp = [h1[k]["h"] if sd == 1 else h1[k]["l"] for k in (highs if sd == 1 else lows) if k > j - 120]
        if any(0 < (o - entry) * sd <= risk for o in opp): continue              # opposing high / low within 1R
        out.append(dict(setup="S5", stage="SETUP", sg=sd, t=x["e"], entry=entry, stop=stop, risk=risk, rr=2.0, be=False, exp_t=x["e"] + 3 * 3600,
                        why="first touch of the H1 trend line through %s %s and %s (now %s), slope %.2f ATR a bar · H4 trend %s" % (
                            "lows" if sd == 1 else "highs", px(v(i1)), px(v(i2)), px(line(j)), abs(slope) / a, "up" if sd == 1 else "down")))
    return out


def s5_fill(r, h1):
    """A pending S5 order: filled, expired or still waiting (3 H1 candles)."""
    sd = r["sg"]
    for b in h1:
        if b["t"] < r["t"] or b["t"] >= r["exp_t"]: continue
        if (sd == 1 and b["h"] >= r["entry"]) or (sd == -1 and b["l"] <= r["entry"]): return "filled", b["t"]
    return ("expired", None) if h1[-1]["e"] >= r["exp_t"] else ("waiting", None)


# ------------------------------------------------------------------ S2 (run 7 mechanisation, M30)
def s2(D):
    m30 = D["m30"]
    if not m30: return []
    A30 = atr14(m30); wk = D["wk"]; out = []; j = len(m30) - 1
    w = next((w for w in reversed(wk) if w["ready"] <= m30[j]["t"] < w["end"] + 3600), None)
    if not w: return []
    L_ = [("WPSR zone high", w["ZH"]), ("WPSR zone low", w["ZL"]), ("Friday high", w["FH"]), ("Friday low", w["FL"])]
    for nm, L in L_:
        for sd in (1, -1):
            # break candles of this level in the last 16 + 6 + 1 M30 candles
            for b in range(max(1, j - 23), j + 1):
                if m30[b]["t"] < w["ready"]: continue
                if not ((m30[b]["c"] - L) * sd > 0 and (m30[b - 1]["c"] - L) * sd <= 0): continue
                n = dt.datetime.fromtimestamp(m30[b]["t"], NY)
                if not (n.weekday() <= 3 and 3 <= n.hour < 16) or D["tr4_at"](m30[b]["t"]) != ("bull" if sd == 1 else "bear"): continue
                end = dt.datetime(n.year, n.month, n.day, 16, tzinfo=NY).timestamp()
                a = A30[b]
                if not a: continue
                if b == j:
                    out.append(dict(setup="S2", stage="GET READY", sg=sd, t=m30[j]["e"],
                                    text="M30 closed %s the %s %s with the H4 trend %s.\nS2 FIRES on a retest of %s (within %s) in the next 16 M30 candles that holds, then a %s candle closing %s the retest candle's %s within 6 candles.\nCancelled by an M30 close %s %s, or at the session end %s WAT." % (
                                        "above" if sd == 1 else "below", nm, px(L), "up" if sd == 1 else "down", px(L), px(0.1 * a), "bull" if sd == 1 else "bear",
                                        "above" if sd == 1 else "below", "high" if sd == 1 else "low", "below" if sd == 1 else "above", px(L - sd * 0.1 * a), wat(end, "%I:%M %p"))))
                    continue
                rt = None
                for k in range(b + 1, min(b + 17, j + 1)):
                    if (m30[k]["c"] - L) * sd < -0.1 * a: break                    # closed back through: cancelled
                    if (m30[k]["l"] - L <= 0.1 * a) if sd == 1 else (L - m30[k]["h"] <= 0.1 * a): rt = k; break
                if rt is None: continue
                for k in range(rt + 1, min(rt + 7, j + 1)):
                    if (m30[k]["c"] - L) * sd < -0.1 * a: break
                    if m30[k]["e"] > end: break
                    if (m30[k]["c"] - m30[k]["o"]) * sd > 0 and (m30[k]["c"] - (m30[rt]["h"] if sd == 1 else m30[rt]["l"])) * sd > 0:
                        if k == j:
                            seg = m30[rt:k + 1]; ext = min(z["l"] for z in seg) if sd == 1 else max(z["h"] for z in seg)
                            aa = A30[k]; stop = ext - sd * 0.5 * aa; entry = m30[k]["c"]; risk = (entry - stop) * sd
                            if risk > 0:
                                out.append(dict(setup="S2", stage="FIRED", sg=sd, t=m30[k]["e"], entry=entry, stop=stop, risk=risk, rr=2.0, be=True,
                                                why="M30 broke the %s %s %s, retested and held, trigger candle closed · H4 trend %s" % (
                                                    nm, px(L), wat(m30[b]["e"], "at %I:%M %p"), "up" if sd == 1 else "down"),
                                                exp="session end %s WAT" % wat(end, "%I:%M %p"), level=(nm, L)))
                        break
                break
    return out


# ------------------------------------------------------------------ data
def closed(bs, tf, ns, sec):
    return [dict(b, e=b["t"] + sec) for b in A.bars(bs, tf, ns) if b["t"] + sec <= NOW]


def m30_from_m15(m15):
    out = []
    for b in m15:
        if b["t"] % 1800 == 0: out.append(dict(b, e=b["t"] + 1800))
        elif out and out[-1]["t"] == b["t"] - 900:
            o = out[-1]; o.update(h=max(o["h"], b["h"]), l=min(o["l"], b["l"]), c=b["c"])
    return [b for b in out if b["e"] <= NOW]


def load(sym, need):
    bs = sym + A.CFG["broker_suffix"]
    h1 = closed(bs, "H1", [1001, 401], 3600); h4r = closed(bs, "H4", [1001, 401], 14400)
    if not h1 or not h4r: return None, "no candles"
    if NOW - h1[-1]["e"] > 3 * 3600: return None, "market closed"
    q = A.api("GetQuote", symbol=bs); p = A.api("SymbolParams", symbol=bs)
    if not (isinstance(q, dict) and q.get("bid")) or not (isinstance(p, dict) and p.get("symbolInfo")): return None, "no quote / spec"
    si = p["symbolInfo"]; pt = si.get("points") or 0
    h4 = merge_h4(h4r); tr4 = structure(h4); e4 = [b["e"] for b in h4]; d1 = daily(h4); trd = structure(d1); ed = [b["e"] for b in d1]
    at4 = lambda t: tr4[bisect.bisect_right(e4, t) - 1] if bisect.bisect_right(e4, t) else None
    atd = lambda t: trd[bisect.bisect_right(ed, t) - 1] if bisect.bisect_right(ed, t) else None
    sp = [b["s"] for b in h1[-400:] if b.get("s") is not None]
    D = dict(sym=sym, h1=h1, h4=h4, tr4=tr4, tr4_at=at4, tg=tagf(at4, atd), wk=weeks(h1), a1=atr14(h1), a4=atr14(h4),
             price=q["bid"], spread=q["ask"] - q["bid"], normal=(statistics.median(sp) * pt) if sp and pt else None,
             tick=si.get("tickSize"), tickv=si.get("tickValue"), trD=trd[-1] if trd else None, m30=[])
    D["bms"] = bms_points(h4)
    if "S2" in need:
        D["m30"] = closed(bs, "M30", [600, 300], 1800) or m30_from_m15(closed(bs, "M15", [1000, 500], 900))
    return D, "ok"


def indicators(D):
    """14 Dec 2026, PcJ Live page (Cake view): the prompt's tools as they stand now, for drawing. Read-only, no effect on alerts."""
    h1, h4, a1 = D["h1"], D["h4"], D["a1"]; out = dict(d1=D.get("trD"))
    try:
        wk = [w for w in D["wk"] if w["ready"] <= NOW]; w = wk[-1] if wk else None
        if w: out["wpsr"] = dict(ZH=w["ZH"], ZL=w["ZL"], FH=w["FH"], FL=w["FL"], ready=w["ready"], live=NOW < w["end"] + 3 * 86400)
        out["levels"] = [[nm, L] for nm, L in levels_at(h1, D["wk"], h1[-1]["t"] + 3600)]
        out["bms"] = {str(k): v for k, v in (D.get("bms") or {}).items() if v is not None}
        fr = []
        for i in range(max(1, len(h4) - 40), len(h4) - 1):
            if h4[i]["l"] < h4[i-1]["l"] and h4[i]["l"] < h4[i+1]["l"]: fr.append([h4[i]["t"], h4[i]["l"], 1])
            if h4[i]["h"] > h4[i-1]["h"] and h4[i]["h"] > h4[i+1]["h"]: fr.append([h4[i]["t"], h4[i]["h"], -1])
        out["fractals"] = fr[-10:]
        tl = []; j = len(h1) - 1
        for sd in (1, -1):
            piv = [i for i in range(2, j - 1) if (is_sl(h1, i) if sd == 1 else is_sh(h1, i))]
            if len(piv) < 2: continue
            i1, i2 = piv[-2], piv[-1]; v = (lambda k: h1[k]["l"]) if sd == 1 else (lambda k: h1[k]["h"]); a = a1[i2] or a1[-1]
            slope = (v(i2) - v(i1)) / (i2 - i1); line = lambda k: v(i1) + slope * (k - i1)
            broken = any((h1[k]["c"] - line(k)) * sd < 0 for k in range(i1, j + 1))
            tl.append(dict(sg=sd, t1=h1[i1]["t"], v1=v(i1), t2=h1[j]["t"], v2=line(j), gentle=bool(a and 0 < slope * sd <= 0.1 * a), broken=broken))
        out["trendlines"] = tl
        out["patterns"] = [[x["t"] - 3600, x["side"], x["pat"], bool(x["at"])] for x in sig_candle(h1[-300:], D["wk"], D["tg"]) if x["t"] > NOW - 72 * 3600][-12:]
        out["atr_h1"] = a1[-1]; out["atr_h4"] = D["a4"][-1]
        # section 13A chart marks, made by the prompt's own renderer code (cake_render.py, extracted from the prompt, checksum checked)
        import cake_render as CR
        prev = [b for b in h1 if utc(b["t"]).date() < utc(h1[-1]["t"]).date()]
        if prev:
            pd_ = utc(prev[-1]["t"]).date(); pb = [b for b in prev if utc(b["t"]).date() == pd_]
            out["pivot_d"] = (max(b["h"] for b in pb) + min(b["l"] for b in pb) + pb[-1]["c"]) / 3          # section 4A
        if w:
            wb = [b for b in h1 if b["t"] < w["ready"] - 8 * 3600][-120:]
            wk_ = [b for b in wb if b["t"] >= wb[-1]["t"] - 5 * 86400] if wb else []
            if wk_: out["pivot_w"] = (max(b["h"] for b in wk_) + min(b["l"] for b in wk_) + wk_[-1]["c"]) / 3; out["wpsr"]["FC"] = wk_[-1]["c"]
        lv = [x for x in ([w["ZH"], w["ZL"], w["FH"], w["FL"]] if w else []) + [L for _, L in out.get("levels", [])]]
        rnd = {"XAUUSD": 50.0, "XAGUSD": 0.5, "EURUSD": 0.005}.get(D["sym"])
        if rnd: c_ = h1[-1]["c"]; base_ = round(c_ / rnd) * rnd; out["round"] = [round(base_ + k * rnd, 6) for k in (-2, -1, 0, 1, 2)]
        pk = lambda bs: [[b["t"], b["o"], b["h"], b["l"], b["c"]] for b in bs]
        H4b, H1b = [dict(t=b["t"], o=b["o"], h=b["h"], l=b["l"], c=b["c"]) for b in h4[-120:]], [dict(t=b["t"], o=b["o"], h=b["h"], l=b["l"], c=b["c"]) for b in h1[-150:]]
        out["bars"] = {"H4": pk(H4b), "H1": pk(H1b)}
        out["marks"] = {"H4": CR.annotate(H4b, lv), "H1": CR.annotate(H1b, lv)}
    except Exception as e: out["error"] = type(e).__name__
    return out


def bms_points(h4):
    """The level whose close flips the H4 trend now, as structure() tracks it: {1: swing low under an uptrend, -1: swing high}."""
    sh = sl = None
    for j in range(len(h4)):
        c = h4[j]["c"]
        if sh is not None and c > sh: sh = None
        elif sl is not None and c < sl: sl = None
        i = j - 2
        if i >= 2:
            if is_sh(h4, i): sh = h4[i]["h"]
            if is_sl(h4, i): sl = h4[i]["l"]
    return {1: sl, -1: sh}


# ------------------------------------------------------------------ messages
def lots(D, risk, eq, rp):
    if not (D.get("tick") and D.get("tickv")) or risk <= 0: return 0
    return int(eq * rp / 100 / (risk / D["tick"] * D["tickv"]) * 100) / 100


def news_line(sym):
    try:
        ev = A.NG.window(sym, NOW)
        return "⚠️ NEWS: %s %s at %s WAT is inside the hold window: check before acting." % (ev[1], ev[2], wat(ev[0], "%I:%M %p")) if ev else ""
    except Exception: return ""


def card(D, x, eq, rp, stage_word=None):
    sym = D["sym"]; sd = x["sg"]; side = "BUY" if sd == 1 else "SELL"; P = pip(sym); unit = "points" if P == 1.0 else "pips"
    tgt = x["entry"] + sd * x["rr"] * x["risk"]; lt = lots(D, x["risk"], eq, rp)
    pending = x["stage"] == "SETUP"
    head = "%s %s %s %s — %s · %s" % ("\U0001F7E2" if sd == 1 else "\U0001F534", x["setup"], side, sym, stage_word or x["stage"], NAME[x["setup"]])
    order = ("ORDER: %s STOP at %s · cancel if not filled by %s WAT" % (side, px(x["entry"]), wat(x["exp_t"])) if pending else
             "ENTRY: the %s STOP at %s filled %s WAT; the trade is live (price now %s)" % (side, px(x["entry"]), wat(x["filled"]), px(D["price"])) if x["stage"] == "FILLED" else
             "ENTRY: %s at market — the trigger candle closed at %s (%s WAT); price now %s" % (side, px(x["entry"]), wat(x["t"]), px(D["price"])))
    mg = {"S6G": "fixed 2R · no breakeven move, no partials", "S1": "fixed 2R · stop to breakeven when price touches +1R (%s)" % px(x["entry"] + sd * x["risk"]),
          "S2": "TP1 1R %s → stop to breakeven + 1-2 pips · TP2 2R" % px(x["entry"] + sd * x["risk"]), "S5": "2R · trail behind new swings once at 1R"}[x["setup"]]
    spread = ""
    if D.get("normal"):
        hi = D["spread"] > 2 * D["normal"]
        spread = "%sSpread now %s (normal %s)%s" % ("⚠️ " if hi else "", px(D["spread"]), px(D["normal"]), " — over 2x normal: skip (section 10A)" if hi else "")
    L = [head, BAR, order,
         "STOP LOSS: %s (%.1f %s)" % (px(x["stop"]), x["risk"] / P, unit),
         "TAKE PROFIT: %s (2R) · %s" % (px(tgt), mg),
         "SIZE: %s at %.1f%% of $%s (paper)" % (("%.2f lots" % lt) if lt >= 0.01 else "below the minimum lot", rp, format(int(eq), ",")),
         "EXPIRY: " + (x.get("exp") or "pending order: 3 H1 candles"), BAR,
         "Why: " + x["why"], spread, news_line(sym),
         "STATUS: " + STATUS[x["setup"]], "Paper only. Not financial advice."]
    return "\n".join(l for l in L if l)


def ready_card(D, x):
    head = "\U0001F7E1 %s %s %s — GET READY · %s" % (x["setup"], "BUY" if x["sg"] == 1 else "SELL", D["sym"], NAME[x["setup"]])
    return "\n".join(l for l in (head, BAR, x["text"], news_line(D["sym"]), "STATUS: " + STATUS[x["setup"]], "Not a trade yet: wait for the FIRED message.") if l)


# ------------------------------------------------------------------ paper log
def resolve(log, D):
    """Stop / target / breakeven on H1 candles after entry (stop first when both are in one candle, as in the backtests)."""
    done = []
    for r in log:
        if r["sym"] != D["sym"] or r["status"] != "open": continue
        sd = r["sg"]; stop = r["stop"]; tgt = r["entry"] + sd * r["rr"] * r["risk"]; one = r["entry"] + sd * r["risk"]; mv = r.get("be_moved", False)
        if mv: stop = r["entry"]
        for b in D["h1"]:
            if b["e"] <= r["filled"]: continue
            if (sd == 1 and b["l"] <= stop) or (sd == -1 and b["h"] >= stop):
                r.update(status="closed", result_r=0.0 if mv else -1.0, reason="breakeven" if mv else "stop", closed=b["e"]); break
            if (sd == 1 and b["h"] >= tgt) or (sd == -1 and b["l"] <= tgt):
                r.update(status="closed", result_r=r["rr"], reason="target", closed=b["e"]); break
            if r.get("be") and not mv and ((sd == 1 and b["h"] >= one) or (sd == -1 and b["l"] <= one)): mv = True; stop = r["entry"]; r["be_moved"] = True
        if r["status"] == "closed": done.append(r)
    return done


def main():
    if CFG.get("paused"):
        print("cake paused (config.json cake.paused: true): nothing scanned or sent"); return
    try: st = json.load(open(STATE))
    except Exception: st = {}
    try: log = json.load(open(LOGP))
    except Exception: log = []
    sent = st.setdefault("sent", {})
    if not (A.KEY and A.UID): print("MT_API_KEY / MT_ACCOUNT_ID are not set"); sys.exit(1)
    u = dt.datetime.fromtimestamp(NOW, UTC)
    if u.weekday() == 5 or (u.weekday() == 4 and u.hour >= 21) or (u.weekday() == 6 and u.hour < 22):
        print("cake: weekend, no metals / FX to scan"); return
    setups = CFG.get("setups", DEFAULT_SETUPS); eq = float(CFG.get("equity", 10000)); rp = float(CFG.get("risk_pct", 1.0))
    ready_on = CFG.get("get_ready_alerts", True)
    bysym = {}
    for k, syms in setups.items():
        for s in syms: bysym.setdefault(s, []).append(k)
    fd, A.HDR = tempfile.mkstemp(); os.write(fd, ("x-api-key: " + A.KEY).encode()); os.close(fd); os.chmod(A.HDR, 0o600)
    n = 0; notes = []
    def push(key, text):
        nonlocal n
        if key in sent: return False
        if A.send(text): sent[key] = NOW; n += 1; return True
        return False
    try:
        for sym, need in sorted(bysym.items()):
            try:
                D, note = load(sym, need)
                notes.append((sym, note))
                if not D: continue
                # paper trades: S5 pending orders, then stops / targets
                for r in log:
                    if r["sym"] == sym and r["status"] == "pending":
                        stt, ft = s5_fill(r, D["h1"])
                        if stt == "filled":
                            r.update(status="open", filled=ft)
                            push("cake|F|%s" % r["id"], card(D, dict(r, stage="FILLED", exp="no time stop: stop or 2R"), eq, rp, "FILLED %s WAT" % wat(ft, "%I:%M %p")))
                        elif stt == "expired": r.update(status="expired", reason="not filled within 3 H1 candles")
                for r in resolve(log, D):
                    push("cake|R|%s" % r["id"], "%s %s %s %s closed: %s (%+.1fR) at %s WAT · entry %s, stop %s\nPaper log: %s" % (
                        "✅" if r["result_r"] > 0 else "➖" if r["result_r"] == 0 else "❌", r["setup"], "BUY" if r["sg"] == 1 else "SELL", sym,
                        r["reason"], r["result_r"], wat(r["closed"]), px(r["entry"]), px(r["stop"]), scoreline(log, r["setup"])))
                open_now = any(r["sym"] == sym and r["status"] in ("open", "pending") for r in log)
                found = []
                for k in need:
                    try: found += {"S6G": s6g, "S1": s1, "S5": s5, "S2": s2}[k](D)
                    except Exception as e: print(sym, k, "failed:", type(e).__name__, e)
                try:                                                                   # 14 Dec 2026: snapshot for the PcJ Live page (Cake view)
                    lv_ = st.setdefault("live", {}); old = [i for i in (lv_.get(sym) or {}).get("items", []) if i["t"] > NOW - 48 * 3600]
                    seen = {(i["setup"], i["stage"], i["t"], i["sg"]) for i in old}
                    for x in found:
                        if (x["setup"], x["stage"], x["t"], x["sg"]) in seen: continue
                        old.append({k: (list(v) if isinstance(v, tuple) else v) for k, v in x.items() if isinstance(v, (int, float, str, bool, tuple)) or v is None})
                    h4_ = D.get("h4") or []; tr_ = D.get("tr4") or []
                    lv_[sym] = dict(updated=NOW, price=h4_[-1]["c"] if h4_ else None, h4=tr_[-1] if tr_ else None, setups=need, items=sorted(old, key=lambda i: i["t"])[-12:],
                                    ind=indicators(D))
                except Exception as e: print(sym, "live snapshot failed:", type(e).__name__, e)
                for x in found:
                    key = "cake|%s|%s|%s|%d|%d" % (x["setup"], x["stage"], sym, x["t"], x["sg"])
                    if NOW - x["t"] > 2 * 3600: continue                              # only fresh candles
                    if x["stage"] == "GET READY":
                        if ready_on: push(key, ready_card(D, x))
                        continue
                    extra = "\n⚠️ Another Cake trade on %s is still open: one position per instrument (section 10A)." % sym if open_now else ""
                    if push(key, card(D, x, eq, rp) + extra):
                        log.append(dict(id=key, sym=sym, setup=x["setup"], sg=x["sg"], entry=x["entry"], stop=x["stop"], risk=x["risk"], rr=x["rr"], be=x["be"], why=x["why"],
                                        t=x["t"], created=NOW, status="pending" if x["stage"] == "SETUP" else "open", exp_t=x.get("exp_t"),
                                        filled=None if x["stage"] == "SETUP" else x["t"], result_r=None, reason=None))
            except Exception as e:
                notes.append((sym, "error " + type(e).__name__)); print(sym, "failed:", type(e).__name__, e)
    finally:
        os.remove(A.HDR)
    st["sent"] = {k: v for k, v in sent.items() if v > NOW - 14 * 86400}
    st["health"] = dict(last_run=NOW, symbols=len(notes), errors=[s for s, x in notes if str(x).startswith("error")], sent_last=n)
    json.dump(st, open(STATE, "w"), indent=0, sort_keys=True); json.dump(log[-2000:], open(LOGP, "w"), indent=1)
    print("cake scan %s WAT | %s | alerts %d" % (wat(NOW, "%d %b %H:%M"), notes, n))


def scoreline(log, setup):
    R = [r["result_r"] for r in log if r["setup"] == setup and r["status"] == "closed"]
    if not R: return "first closed %s trade" % setup
    return "%s: %d trade(s), %d%% wins, %+.1fR total" % (setup, len(R), round(100 * sum(r > 0 for r in R) / len(R)), sum(R))


if __name__ == "__main__":
    main()
