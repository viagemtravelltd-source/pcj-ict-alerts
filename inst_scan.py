#!/usr/bin/env python3
"""PcJ Institutional Analyst — data feed, brief delivery and scenario-trigger alerts (added 16 Dec 2026).

Runs in each 15-minute slot of scan.yml (after cake_scan.py), and once on request (inst-now.yml).
  1. DATA     fetches closed D1 / H4 / H1 / M15 candles + quote for the instruments in config.json "institutional.symbols"
              from the MetaTrader feed (GET only) and writes the facts the analyst prompt needs to inst/data/<SYM>.json:
              price vs open / high / low / previous close, 5D / 1M / YTD / 1Y performance, ATR and ATR%, SMA 50/100/200,
              RSI 14, Fibonacci of the last D1 swing, W1 / D1 / H4 / H1 structure, swing highs / lows, equal highs / lows,
              PDH / PDL / PWH / PWL / PMH / PML, Asia range, recent liquidity sweeps, unfilled FVGs, order blocks, round numbers,
              and the last H4 / H1 candles for the dashboard charts.
  2. BRIEF    the analysis itself is written by the scheduled Claude task (07:00 / 12:30 WAT weekdays, Sunday weekly) from
              those files, into inst/briefs/latest.json. When a new brief id appears, its Telegram text goes to PcJ's chat.
  3. TRIGGERS each slot, every scenario's entry trigger (H1 / M15 close above / below a level, or a touch) is checked on candles
              closed after the brief; a hit sends one alert card with entry, stop, targets and RR from the live price.
              Scenarios stay live until the next brief replaces them; an alert whose price is already past the stop says skip.
READ-ONLY: GET calls to the price feed only. Never places, changes or closes an order. No credentials in this file.
"""
import calendar, datetime as dt, json, math, os, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.argv = sys.argv[:1]
sys.path.insert(0, HERE)
import alert_scan as A

CFG = A.CFG.get("institutional", {})
A.LABEL = "🏛 [INSTITUTIONAL]"
NOW = A.NOW
UTC = dt.timezone.utc
DDIR = os.path.join(HERE, "inst", "data"); BDIR = os.path.join(HERE, "inst", "briefs")
STATE = os.path.join(HERE, "inst", "state.json")
SYMS = CFG.get("symbols", ["XAUUSD", "USTEC", "GBPJPY", "EURUSD", "USOIL"])
px = A.px
iso = lambda t: dt.datetime.fromtimestamp(t, UTC).strftime("%Y-%m-%d %H:%M UTC")
wat = lambda t, f="%a %d %b %H:%M": dt.datetime.fromtimestamp(t + 3600, UTC).strftime(f)


# ------------------------------------------------------------------ indicators
def sma(c, n): return sum(c[-n:]) / n if len(c) >= n else None
def rsi(c, n=14):
    if len(c) < n + 1: return None
    g = l = 0.0
    for i in range(1, n + 1):
        d = c[i] - c[i - 1]; g += max(d, 0); l += max(-d, 0)
    g /= n; l /= n
    for i in range(n + 1, len(c)):
        d = c[i] - c[i - 1]; g = (g * (n - 1) + max(d, 0)) / n; l = (l * (n - 1) + max(-d, 0)) / n
    return 100.0 if l == 0 else 100 - 100 / (1 + g / l)
def atr(b, n=14):
    if len(b) < n + 1: return None
    tr = [max(b[i]["h"] - b[i]["l"], abs(b[i]["h"] - b[i - 1]["c"]), abs(b[i]["l"] - b[i - 1]["c"])) for i in range(1, len(b))]
    a = sum(tr[:n]) / n
    for x in tr[n:]: a = (a * (n - 1) + x) / n
    return a
def swings(b, k=2):
    """Confirmed fractal swing highs / lows: (index, time, price)."""
    hi, lo = [], []
    for i in range(k, len(b) - k):
        if all(b[i]["h"] > b[j]["h"] for j in range(i - k, i + k + 1) if j != i): hi.append((i, b[i]["t"], b[i]["h"]))
        if all(b[i]["l"] < b[j]["l"] for j in range(i - k, i + k + 1) if j != i): lo.append((i, b[i]["t"], b[i]["l"]))
    return hi, lo
def structure(b, k=2):
    """Trend from closes beyond the last confirmed swing: bull / bear / None, plus the last BOS / CHoCH event."""
    trend = None; sh = sl = None; ev = None
    for j in range(len(b)):
        c = b[j]["c"]
        if sh is not None and c > sh[2]:
            ev = dict(kind="BOS" if trend == "bull" else "CHoCH", dir="bull", level=sh[2], t=b[j]["t"]); trend = "bull"; sh = None
        elif sl is not None and c < sl[2]:
            ev = dict(kind="BOS" if trend == "bear" else "CHoCH", dir="bear", level=sl[2], t=b[j]["t"]); trend = "bear"; sl = None
        i = j - k
        if i >= k:
            if all(b[i]["h"] > b[x]["h"] for x in range(i - k, i + k + 1) if x != i): sh = (i, b[i]["t"], b[i]["h"])
            if all(b[i]["l"] < b[x]["l"] for x in range(i - k, i + k + 1) if x != i): sl = (i, b[i]["t"], b[i]["l"])
    return trend, ev
def group(d1, key):
    out = {}
    for b in d1:
        u = dt.datetime.fromtimestamp(b["t"], UTC); g = key(u)
        if g not in out: out[g] = dict(t=b["t"], o=b["o"], h=b["h"], l=b["l"], c=b["c"])
        else: o = out[g]; o.update(h=max(o["h"], b["h"]), l=min(o["l"], b["l"]), c=b["c"])
    return [out[k] for k in sorted(out)]
def fvgs(b, tf, n_scan=120, keep=4):
    """Unfilled fair value gaps in the last n_scan candles, nearest first."""
    out = []; s = max(2, len(b) - n_scan)
    for i in range(s, len(b)):
        a, c = b[i - 2], b[i]
        for side, lo, hi in (("bull", a["h"], c["l"]), ("bear", c["h"], a["l"])):
            if hi <= lo: continue
            later = b[i + 1:]
            filled = any(x["l"] <= lo for x in later) if side == "bull" else any(x["h"] >= hi for x in later)
            if not filled: out.append(dict(tf=tf, side=side, lo=lo, hi=hi, t=b[i - 1]["t"]))
    p = b[-1]["c"]
    return sorted(out, key=lambda z: abs((z["lo"] + z["hi"]) / 2 - p))[:keep]
def order_blocks(b, tf, keep=4):
    """Last opposite candle before a displacement close beyond the prior swing (simple ICT order block), not yet traded through."""
    hi, lo = swings(b); out = []
    a_ = atr(b) or 0
    for i in range(3, len(b)):
        x = b[i]; body = abs(x["c"] - x["o"])
        if body < 1.2 * a_: continue
        prev_hi = [s for s in hi if s[0] < i - 1]; prev_lo = [s for s in lo if s[0] < i - 1]
        if x["c"] > x["o"] and prev_hi and x["c"] > prev_hi[-1][2]:
            j = next((k for k in range(i - 1, max(i - 6, 0), -1) if b[k]["c"] < b[k]["o"]), None)
            if j is not None and not any(y["l"] < b[j]["l"] for y in b[i + 1:]): out.append(dict(tf=tf, side="bull", lo=b[j]["l"], hi=b[j]["h"], t=b[j]["t"]))
        if x["c"] < x["o"] and prev_lo and x["c"] < prev_lo[-1][2]:
            j = next((k for k in range(i - 1, max(i - 6, 0), -1) if b[k]["c"] > b[k]["o"]), None)
            if j is not None and not any(y["h"] > b[j]["h"] for y in b[i + 1:]): out.append(dict(tf=tf, side="bear", lo=b[j]["l"], hi=b[j]["h"], t=b[j]["t"]))
    p = b[-1]["c"]
    return sorted(out, key=lambda z: abs((z["lo"] + z["hi"]) / 2 - p))[:keep]
def equal_levels(sw, tol):
    out = []
    for i in range(len(sw)):
        for j in range(i + 1, len(sw)):
            if abs(sw[i][2] - sw[j][2]) <= tol: out.append(round((sw[i][2] + sw[j][2]) / 2, 6))
    return sorted(set(out))
def round_step(p):
    return 10.0 ** math.floor(math.log10(p)) / (2 if p / 10.0 ** math.floor(math.log10(p)) < 3 else 1) / 10


# ------------------------------------------------------------------ data
def closed(bs, tf, ns, sec):
    return [dict(b, e=b["t"] + sec) for b in A.bars(bs, tf, ns) if b["t"] + sec <= NOW]


def facts(sym):
    bs = sym + A.CFG.get("broker_suffix", "")
    d1 = closed(bs, "D1", [1001, 600], 86400); h4 = closed(bs, "H4", [600, 300], 14400)
    h1 = closed(bs, "H1", [600, 300], 3600); m15 = closed(bs, "M15", [400, 200], 900)
    if not (d1 and h4 and h1): return None, "no candles"
    q = A.api("GetQuote", symbol=bs)
    bid = q.get("bid") if isinstance(q, dict) else None; ask = q.get("ask") if isinstance(q, dict) else None
    p = bid or h1[-1]["c"]
    c = [b["c"] for b in d1]
    # the forming D1 bar (today) from H1 candles since the D1 open
    d_open_t = d1[-1]["t"] + 86400
    today = [b for b in h1 if b["t"] >= d_open_t]
    day = dict(o=today[0]["o"], h=max(b["h"] for b in today), l=min(b["l"] for b in today)) if today else dict(o=d1[-1]["c"], h=None, l=None)
    perf = lambda n: round((p / c[-n - 1] - 1) * 100, 2) if len(c) > n else None
    y0 = dt.datetime.fromtimestamp(NOW, UTC).year
    ytd_base = next((b["c"] for b in reversed(d1) if dt.datetime.fromtimestamp(b["t"], UTC).year < y0), None)
    wk = group(d1, lambda u: u.strftime("%G-%V")); mo = group(d1, lambda u: u.strftime("%Y-%m"))
    a_d = atr(d1); a_h1 = atr(h1); a_h4 = atr(h4)
    # D1 swing for the Fibonacci: the largest move of the last 60 D1 candles
    seg = d1[-60:]; i_hi = max(range(len(seg)), key=lambda i: seg[i]["h"]); i_lo = min(range(len(seg)), key=lambda i: seg[i]["l"])
    H, L = seg[i_hi]["h"], seg[i_lo]["l"]; up = i_lo < i_hi
    fib = {f: round(H - (H - L) * f if up else L + (H - L) * f, 6) for f in (0.236, 0.382, 0.5, 0.618, 0.705, 0.786)}
    out = dict(sym=sym, feed="Exness MT5 via metatraderapi.net", updated=NOW, updated_utc=iso(NOW),
               last_h1_closed=iso(h1[-1]["e"]), last_d1_closed=iso(d1[-1]["e"]),
               price=p, bid=bid, ask=ask, spread=(ask - bid) if bid and ask else None,
               today=dict(open=day["o"], high=day["h"], low=day["l"], prev_close=c[-1]),
               perf=dict(d5=perf(5), m1=perf(21), ytd=round((p / ytd_base - 1) * 100, 2) if ytd_base else None, y1=perf(252)),
               atr=dict(d1=a_d, d1_pct=round(a_d / p * 100, 2) if a_d else None, h4=a_h4, h1=a_h1,
                        d1_5d_vs_20d=round((atr(d1[-25:], 5) or 0) / (atr(d1[-40:], 20) or 1), 2)),
               sma=dict(d50=sma(c, 50), d100=sma(c, 100), d200=sma(c, 200)),
               rsi=dict(d1=rsi(c), h4=rsi([b["c"] for b in h4]), h1=rsi([b["c"] for b in h1])),
               fib=dict(swing_high=H, swing_low=L, direction="up (retracement from the high)" if up else "down (retracement from the low)", levels=fib),
               trend={})
    for tf, b in (("MN", mo), ("W1", wk), ("D1", d1), ("H4", h4), ("H1", h1), ("M15", m15)):
        if len(b) < 10: continue
        tr, ev = structure(b); hi, lo = swings(b)
        out["trend"][tf] = dict(trend=tr or "range", last_event=ev and dict(ev, t=iso(ev["t"])),
                                swing_highs=[round(x[2], 6) for x in hi[-4:]], swing_lows=[round(x[2], 6) for x in lo[-4:]])
    pd_ = d1[-1]; pw = wk[-2] if len(wk) > 1 else None; pm = mo[-2] if len(mo) > 1 else None
    asia = [b for b in h1 if b["t"] >= d_open_t - 3600 and dt.datetime.fromtimestamp(b["t"], UTC).hour < 6]   # 23:00-06:00 UTC
    out["levels"] = dict(PDH=pd_["h"], PDL=pd_["l"], PWH=pw and pw["h"], PWL=pw and pw["l"], PMH=pm and pm["h"], PML=pm and pm["l"],
                         asia_high=max((b["h"] for b in asia), default=None), asia_low=min((b["l"] for b in asia), default=None),
                         week_open=wk[-1]["o"], month_open=mo[-1]["o"], year_high_52w=max(b["h"] for b in d1[-252:]), year_low_52w=min(b["l"] for b in d1[-252:]))
    tol = (a_h1 or 0) * 0.15
    hi1, lo1 = swings(h1[-200:])
    out["liquidity"] = dict(equal_highs_h1=equal_levels(hi1[-8:], tol), equal_lows_h1=equal_levels(lo1[-8:], tol),
                            buy_side_above=sorted({round(x[2], 6) for x in hi1 if x[2] > p})[:4],
                            sell_side_below=sorted({round(x[2], 6) for x in lo1 if x[2] < p}, reverse=True)[:4])
    st = round_step(p); base = math.floor(p / st) * st
    out["round_numbers"] = [round(base + k * st, 6) for k in (-2, -1, 0, 1, 2, 3)]
    # liquidity sweeps in the last 48 H1 candles: wick beyond a prior H1 swing / PDH / PDL, close back inside
    sw = []
    refs = [("H1 swing high", x[2], 1, x[1]) for x in hi1] + [("H1 swing low", x[2], -1, x[1]) for x in lo1]
    for b in h1[-48:]:
        pdx = next((d for d in reversed(d1) if d["e"] <= b["t"]), None)          # the previous day as seen from this candle
        for name, lv, sd, ts in refs + ([("PDH", pdx["h"], 1, 0), ("PDL", pdx["l"], -1, 0)] if pdx else []):
            if ts and ts + 2 * 3600 >= b["t"]: continue                          # the swing must be confirmed before this candle
            if (sd == 1 and b["h"] > lv > b["c"]) or (sd == -1 and b["l"] < lv < b["c"]):
                sw = [z for z in sw if z["level"] != round(lv, 6)]
                sw.append(dict(t=iso(b["t"]), what=name, level=round(lv, 6), side="buy-side swept (bearish)" if sd == 1 else "sell-side swept (bullish)"))
    out["sweeps_h1_48h"] = sw[-6:]
    out["fvg"] = fvgs(h4, "H4") + fvgs(h1, "H1")
    out["order_blocks"] = order_blocks(h4[-200:], "H4") + order_blocks(h1[-200:], "H1")
    for z in out["fvg"] + out["order_blocks"]: z["t"] = iso(z["t"])
    out["bars"] = dict(D1=[[b["t"], b["o"], b["h"], b["l"], b["c"]] for b in d1[-120:]],
                       H4=[[b["t"], b["o"], b["h"], b["l"], b["c"]] for b in h4[-120:]],
                       H1=[[b["t"], b["o"], b["h"], b["l"], b["c"]] for b in h1[-150:]])
    return out, "ok"


# ------------------------------------------------------------------ brief delivery + triggers
def pr(p): return ("%s%%" % p) if isinstance(p, (int, float)) else str(p)   # numeric prob -> "60%"; text likelihood as is


def fmt_brief(B):
    L = ["%s — %s" % (B.get("title", "Institutional brief"), wat(B.get("generated", NOW), "%a %d %b %H:%M WAT")), "━━━━━━━━━━━━━━━━"]
    for it in B.get("items", []):
        L.append("%s %s — %s · key level %s" % ({"Bullish": "🟢", "Bearish": "🔴"}.get(it.get("bias"), "⚪"), it["sym"], it.get("bias", "?"), it.get("key_level", "?")))
        if it.get("summary"): L.append(it["summary"])
        for s in it.get("scenarios", []):
            L.append("  %s (%s) %s: %s → E %s · SL %s · T1 %s · T2 %s · %s" % (s.get("name"), pr(s.get("prob")), s.get("side"), s.get("trigger_text", ""),
                     s.get("entry"), s.get("stop"), s.get("t1"), s.get("t2"), s.get("rr", "")))
        L.append("")
    if B.get("link"): L.append("Dashboards: %s" % B["link"])
    L.append("You get an alert when a scenario's entry trigger fires. Not financial advice.")
    return "\n".join(L)


def check_triggers(B, st, cache):
    sent = 0; t0 = B.get("generated", NOW)
    for it in B.get("items", []):
        sym = it["sym"]; bs = sym + A.CFG.get("broker_suffix", "")
        for s in it.get("scenarios", []):
            tg = s.get("trigger") or {}
            if not tg.get("level"): continue
            key = "%s|%s|%s" % (B["id"], sym, s.get("name"))
            if key in st["done"]: continue
            tf = tg.get("tf", "H1"); sec = {"M15": 900, "H1": 3600, "H4": 14400}.get(tf, 3600)
            if (sym, tf) not in cache: cache[(sym, tf)] = closed(bs, tf, [200, 100], sec)
            allb = cache[(sym, tf)]; k0 = next((i for i, b in enumerate(allb) if b["e"] > t0), len(allb))
            bars = allb[k0:]; prev = allb[k0 - 1] if k0 > 0 else None     # fire on a CROSS after the brief, not on a condition already true
            lv = float(tg["level"]); cond = tg.get("cond", "close_above"); hit = None
            for b in bars:                      # scenarios stay live until the next brief replaces them; the stop is checked at alert time
                was = prev is not None and (prev["c"] > lv if cond.endswith("above") else prev["c"] < lv)
                ok = {"close_above": b["c"] > lv, "close_below": b["c"] < lv, "touch_above": b["h"] >= lv, "touch_below": b["l"] <= lv}.get(cond, False)
                if ok and not was: hit = b; break
                prev = b
            if hit is None: continue
            q = A.api("GetQuote", symbol=bs); p = (q.get("ask") if s.get("side") == "BUY" else q.get("bid")) if isinstance(q, dict) else None
            p = p or hit["c"]; stp = float(s["stop"]) if s.get("stop") else None
            rr = lambda t: ("%.1fR" % (abs(float(t) - p) / abs(p - stp))) if (t and stp and p != stp) else "?"
            late = stp is not None and ((s.get("side") == "BUY" and p <= stp) or (s.get("side") == "SELL" and p >= stp))
            txt = "\n".join([
                "%s %s %s — scenario %s triggered (%s)" % ("🟢" if s.get("side") == "BUY" else "🔴", s.get("side"), sym, s.get("name"), pr(s.get("prob"))),
                "━━━━━━━━━━━━━━━━",
                "Trigger: %s (%s %s %s at %s WAT)" % (s.get("trigger_text", ""), tf, cond.replace("_", " "), lv, wat(hit["e"], "%H:%M")),
                "Now ≈ %s · plan entry %s" % (px(p), s.get("entry")),
                "SL %s · T1 %s (%s from now) · T2 %s (%s)" % (s.get("stop"), s.get("t1"), rr(s.get("t1")), s.get("t2"), rr(s.get("t2"))),
                "Invalidation: %s" % s.get("invalidation", s.get("invalidation_level", "beyond the stop")),
                "⚠️ Price is already past the stop: skip." if late else "From the %s brief (%s WAT). Not financial advice." % (B.get("kind", ""), wat(t0, "%a %H:%M"))])
            if A.send(txt): st["done"][key] = dict(state="triggered", t=NOW, price=p); sent += 1
    return sent


def main():
    if CFG.get("paused"): print("institutional paused"); return
    os.makedirs(DDIR, exist_ok=True); os.makedirs(BDIR, exist_ok=True)
    try: st = json.load(open(STATE))
    except Exception: st = {}
    st.setdefault("done", {})
    if not (A.KEY and A.UID): print("MT_API_KEY / MT_ACCOUNT_ID are not set"); sys.exit(1)
    u = dt.datetime.fromtimestamp(NOW, UTC)
    weekend = u.weekday() == 5 or (u.weekday() == 4 and u.hour >= 22) or (u.weekday() == 6 and u.hour < 22)
    fd, A.HDR = tempfile.mkstemp(); os.write(fd, ("x-api-key: " + A.KEY).encode()); os.close(fd); os.chmod(A.HDR, 0o600)
    try:
        if not weekend or not st.get("weekend_done") or os.environ.get("INST_FORCE"):
            for sym in SYMS:
                try:
                    f, note = facts(sym)
                    if f: json.dump(f, open(os.path.join(DDIR, sym + ".json"), "w"), separators=(",", ":"))
                    print("inst data", sym, note)
                except Exception as e: print("inst data", sym, "failed", type(e).__name__, e)
            st["weekend_done"] = bool(weekend)
        try: B = json.load(open(os.path.join(BDIR, "latest.json")))
        except Exception: B = None
        if B and B.get("id"):
            if st.get("brief_sent") != B["id"]:
                if A.send(fmt_brief(B)): st["brief_sent"] = B["id"]
            if not weekend: print("inst triggers sent:", check_triggers(B, st, {}))
        # Ad-hoc watches (18 Dec 2026): inst/briefs/watch_*.json use the latest.json schema plus "expires" (unix s). They are checked
        # alongside the scheduled brief, so a new brief never replaces them; announced once when armed, ignored after expiry.
        import glob
        st.setdefault("watch_sent", {})
        for wf in sorted(glob.glob(os.path.join(BDIR, "watch_*.json"))):
            try: W = json.load(open(wf))
            except Exception as e: print("watch", wf, "unreadable", e); continue
            if not W.get("id") or float(W.get("expires", 0)) < NOW: continue
            if W["id"] not in st["watch_sent"]:
                if A.send(fmt_brief(W)): st["watch_sent"][W["id"]] = NOW
            if not weekend: print("watch", W["id"], "triggers sent:", check_triggers(W, st, {}))
        st["watch_sent"] = {k: v for k, v in st["watch_sent"].items() if v > NOW - 14 * 86400}
        st["done"] = {k: v for k, v in st["done"].items() if v.get("t", 0) > NOW - 14 * 86400}
    finally:
        if A.HDR and os.path.exists(A.HDR): os.remove(A.HDR)
    json.dump(st, open(STATE, "w"), indent=1)


if __name__ == "__main__":
    main()
