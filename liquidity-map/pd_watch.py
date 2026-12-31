#!/usr/bin/env python3
"""INSTITUTIONAL PDH / PDL LIQUIDITY ALERTS & SESSION UPDATES: Dayo's chat only (LM_TG_*).
v1 17 Dec 2026 (Dayo's request, relayed by PcJ). v2 31 Dec 2026 (Dayo's updated spec, relayed by PcJ): replaces the per-event
ℹ️ messages with fewer, fuller alerts. Called from lm_scan_v21.py every 15-minute slot with the same candles.

Sessions (New York clock, DST-proof): Asian 17:00-02:00 · London 02:00-07:00 · New York 07:00-16:00.
Timeframe hierarchy: D1 = direction and major liquidity · H4 = institutional structure and FVGs · H1 = intraday structure ·
M5 = entry confirmation (fetched only for instruments with something live; M15 is the fallback and is labelled).

1. ASIAN / LONDON PDH-PDL FVG ALERT: PDH or PDL taken in the Asian or London session INSIDE an unfilled D1, H4 or H1 FVG
   (the raid range level..extreme overlaps the gap). Sent once the first H1 close after the raid has decided swept vs accepted:
   instrument, level, session, FVG timeframe and location, continuation vs reversal, evidence (rejection, displacement, MSS),
   next liquidity target, setup status. One follow-up only if a reversal later becomes CONFIRMED (sweep + displacement + MSS).
   Raids NOT inside an FVG are not alerted live; they appear in the session updates.
2. PRE-LONDON UPDATE (7:30 AM WAT, weekdays): Asian PDH/PDL taken or untouched, raids inside FVGs, continuation vs reversal
   outlook, Asian range liquidity and likely London targets, London retest / displacement scenarios.
3. PRE-NEW YORK UPDATE (12:45 PM WAT, weekdays): Asian + London raids and retests, FVGs respected / filled / invalidated, whether
   London continued or reversed Asian delivery, daily liquidity targets reached or still open, NY scenarios.
4. LIVE NEW YORK UPDATES (New York session; only instruments that got an FVG alert today): NY continuing or reversing the earlier delivery, Asian/London highs or lows raided (judged on the H1 close),
   raided PDH/PDL retested, new displacement + MSS, new H1 FVGs, liquidity target changes, and whether the scenario is VALID,
   WEAKENED or INVALIDATED. Sent only for a meaningful change (minor items ride along), at most 2 a day per instrument and
   2 h apart, plus an INVALIDATED notice whenever it happens.
5. VALIDATED SETUP card (London and New York): a raided level is retested and M5 structure (CHoCH/BOS) confirms in the retest
   direction within 2 h while the level holds: entry at that close, stop beyond the retest extreme + 0.1 x H1 ATR, T1 2R,
   T2 the opposite PD level when it lies beyond.
Governing rule: a liquidity sweep alone is never a confirmed reversal; it needs rejection, displacement and structure.
Evidence note (17 Dec 2026 backtest, 33 instruments, 17 months): PDH/PDL raids are not an edge on their own; everything here is
context and candidates still to be proven live. Times WAT, 12-hour. Never an order."""
import datetime as dt, json, os

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state", "pd_watch.json")
WAT = dt.timezone(dt.timedelta(hours=1))
TAG = "🟦 [INSTITUTIONAL PDH/PDL]"
WIN_ = {"M5": 300, "M15": 900, "H1": 3600, "H4": 14400, "D1": 86400}
TICK = lambda b: "✓" if b else "✗"
MAX_NY, GAP_NY = 2, 120 * 60         # live New York updates: at most 2 a day per instrument, 2 h apart, plus an invalidation notice


def w12(t): return dt.datetime.fromtimestamp(t, WAT).strftime("%I:%M %p").lstrip("0")
def wday(t): return dt.datetime.fromtimestamp(t, WAT).strftime("%a %d %b")


def phase(L, t):
    """Asian / London / New York / None by New York clock (DST-proof): Asian 17:00-02:00, London 02:00-07:00, New York 07:00-16:00."""
    h = dt.datetime.fromtimestamp(t, L.NY); x = h.hour + h.minute / 60
    if x >= 17 or x < 2: return "Asian"
    if x < 7: return "London"
    if x < 16: return "New York"
    return None


def bars(C, tf, now):
    return [dict(b, e=b["t"] + WIN_[tf]) for b in C.get(tf, []) if b["t"] + WIN_[tf] <= now]


def atr(b, n=14):
    if len(b) < n + 1: return None
    tr = [max(b[i]["h"] - b[i]["l"], abs(b[i]["h"] - b[i - 1]["c"]), abs(b[i]["l"] - b[i - 1]["c"])) for i in range(1, len(b))]
    a = sum(tr[:n]) / n
    for x in tr[n:]: a = (a * (n - 1) + x) / n
    return a


def trend(L, b):
    try: tr = L.eng.structure(b)[0]
    except Exception: return None
    return {"bull": "bullish", "bear": "bearish"}.get(tr[-1] if tr else None, "no clear trend")


def fvgs(b, tf, t, n):
    """Unfilled FVGs among the last n bars of b that had closed by time t (fill judged only with bars closed by t)."""
    bb = [x for x in b if x["e"] <= t][-n:]; out = []
    for i in range(2, len(bb)):
        a, c = bb[i - 2], bb[i]
        for d, lo, hi in ((1, a["h"], c["l"]), (-1, c["h"], a["l"])):
            if hi <= lo: continue
            later = bb[i + 1:]
            if any((x["l"] <= lo) if d == 1 else (x["h"] >= hi) for x in later): continue          # fully filled
            out.append(dict(tf=tf, dir=d, lo=lo, hi=hi, t=c["e"]))
    return out


def fvg_now(f, b, t0):
    """What happened to an FVG after t0: untouched / respected / filled / invalidated (H1 bars b)."""
    after = [x for x in b if x["t"] >= t0]
    if not after: return "untouched"
    far = f["lo"] if f["dir"] == 1 else f["hi"]                 # a bull gap is support: far edge = its low
    if any((x["c"] < f["lo"]) if f["dir"] == 1 else (x["c"] > f["hi"]) for x in after): return "invalidated (H1 close beyond it)"
    if any((x["l"] <= far) if f["dir"] == 1 else (x["h"] >= far) for x in after): return "filled"
    if any((x["l"] <= f["hi"]) if f["dir"] == 1 else (x["h"] >= f["lo"]) for x in after): return "respected"
    return "untouched"


_M5 = {}


def m5(L, s, now):
    """M5 bars for entry confirmation, fetched only when needed (one GET); None if the feed does not serve them."""
    if s in _M5: return _M5[s]
    out = None
    try:
        d = L.api("PriceHistoryEx", symbol=s + "m", timeFrame="M5", numBars=400, **{"from": now})
        if isinstance(d, list) and d:
            out = [dict(t=L.tu(x["time"]), o=x["openPrice"], h=x["highPrice"], l=x["lowPrice"], c=x["closePrice"]) for x in d]
            out = [dict(b, e=b["t"] + 300) for b in out if b["t"] + 300 <= now]
    except Exception as e: print(s, "M5 fetch failed:", type(e).__name__)
    _M5[s] = out
    return out


def mss(L, s, now, t0, d, M15):
    """First structure break (CHoCH or BOS) in direction d after t0: M5 if served, else M15. -> (event or None, timeframe label)."""
    for tf, b in (("5M", m5(L, s, now)), ("15M", M15)):
        if not b: continue
        seg = [x for x in b if x["t"] >= t0 - 24 * WIN_["M5" if tf == "5M" else "M15"]]
        if len(seg) < 10: continue
        ev = [e for e in L.eng.structure(seg)[1] if e["dir"] == ("bull" if d == 1 else "bear") and e["e"] > t0]
        return (ev[0] if ev else None), tf
    return None, "15M"


def ranges(L, M15, ds):
    """Today's Asian, London and New York ranges (New York clock sessions)."""
    out = {}
    for nm in ("Asian", "London", "New York"):
        b = [x for x in M15 if ds - 3 * 3600 <= x["t"] < ds + 20 * 3600 and phase(L, x["t"]) == nm]
        if b: out[nm] = dict(h=max(x["h"] for x in b), l=min(x["l"] for x in b), o=b[0]["o"], c=b[-1]["c"], t0=b[0]["t"], t1=b[-1]["e"],
                             ht=next(x["e"] for x in b if x["h"] == max(y["h"] for y in b)), lt=next(x["e"] for x in b if x["l"] == min(y["l"] for y in b)))
    return out


def prev_week(D1, ds):
    d = dt.datetime.fromtimestamp(ds, dt.timezone.utc).date(); mon = d - dt.timedelta(days=d.weekday())
    a = int(dt.datetime(mon.year, mon.month, mon.day, tzinfo=dt.timezone.utc).timestamp()) - 7 * 86400; z = a + 7 * 86400
    w = [x for x in D1 if a <= x["t"] < z]
    return dict(h=max(x["h"] for x in w), l=min(x["l"] for x in w)) if w else None


def raid(L, s, side, Lv, H1, M15, ds, a1, now):
    """Status of today's raid of level Lv (side 1 = high): None, or dict(status, hit, ext, close, back, disp)."""
    tm = [b for b in M15 if b["t"] >= ds]
    hit = next((b for b in tm if (b["h"] > Lv if side == 1 else b["l"] < Lv)), None)
    if not hit or (hit is tm[0] and ((hit["o"] > Lv) if side == 1 else (hit["o"] < Lv))): return None   # gap open beyond: not a raid
    after = [b for b in tm if b["t"] >= hit["t"]]
    ext = max(b["h"] for b in after) if side == 1 else min(b["l"] for b in after)
    h1 = [b for b in H1 if b["e"] > hit["t"]]
    close = h1[0] if h1 else None
    if not close: status, back = "RAID", None
    elif (close["c"] < Lv) if side == 1 else (close["c"] > Lv): status, back = "SWEPT", None
    else:
        back = next((b for b in h1[1:] if ((b["c"] < Lv) if side == 1 else (b["c"] > Lv))), None)
        status = "RECLAIMED" if back else "ACCEPTED"
    rev = -side
    disp_rev = next((b for b in after if (b["c"] - b["o"]) * rev >= 0.6 * a1), None)
    strong = bool(close) and ((close["c"] - close["o"]) * side >= 0.6 * a1 or (close["c"] - Lv) * side >= 0.3 * a1)
    return dict(status=status, hit=hit, ext=ext, close=close, back=back, disp_rev=disp_rev, disp_cont=strong, sess=phase(L, hit["t"]))


def read(L, s, side, Lv, r, M15, now):
    """Continuation vs reversal with the governing rule. -> (direction of the read, verdict, evidence line, mss tf, mss event)."""
    if r["status"] == "RAID": return 0, "PENDING — H1 not closed yet", "", "", None
    if r["status"] in ("SWEPT", "RECLAIMED"):
        d = -side; t0 = r["close"]["e"] if r["status"] == "SWEPT" else r["back"]["e"]
        ev, tf = mss(L, s, now, r["hit"]["t"], d, M15)
        rej = True; disp = bool(r["disp_rev"])
        if rej and disp and ev: v = "REVERSAL — CONFIRMED (rejection + displacement + MSS)"
        else: v = "REVERSAL CASE — UNCONFIRMED (a sweep alone is not a reversal; missing: %s)" % ", ".join(
            k for k, ok in (("displacement", disp), (tf + " MSS", bool(ev))) if not ok)
        e = "rejection %s (H1 closed back %s %s at %s) · displacement %s%s · %s MSS %s%s" % (
            TICK(rej), "below" if side == 1 else "above", "the level", w12(t0), TICK(disp), (" " + w12(r["disp_rev"]["e"])) if disp else "",
            tf, TICK(ev), (" " + w12(ev["e"])) if ev else "")
        return d, v, e, tf, ev
    d = side; ev, tf = mss(L, s, now, r["hit"]["t"], d, M15)
    disp = r["disp_cont"]
    v = "CONTINUATION — CONFIRMED (acceptance + displacement)" if disp else "CONTINUATION CASE — WEAK (accepted without displacement)"
    e = "rejection ✗ (H1 accepted beyond the level at %s) · displacement %s · %s structure %s%s" % (
        w12(r["close"]["e"]), TICK(disp), tf, TICK(ev), (" " + w12(ev["e"])) if ev else "")
    return d, v, e, tf, ev


def targets(d, px, cand, n=2):
    c = sorted({(round(p, 10), nm) for p, nm in cand if p is not None and (p - px) * d > 0}, key=lambda x: abs(x[0] - px))
    out = []
    for p, nm in c:
        if any(abs(p - q) < 1e-12 for q, _ in out): continue
        out.append((p, nm))
    return out[:n]


def run(L, data, now, allr, main_state, send):
    """L = the lm_scan_v21 module; data = {sym: (candles, meta)}; send(text) -> bool (Dayo's chat). allr / main_state kept for the call."""
    cfg = L.LMC.get("pd_watch", {})
    if not cfg.get("enabled", True) or L.LMC.get("paused"): return 0
    nyn = dt.datetime.fromtimestamp(now, L.NY)
    if nyn.weekday() == 5 or (nyn.weekday() == 6 and nyn.hour < 18) or (nyn.weekday() == 4 and nyn.hour >= 17): return 0
    try: st = json.load(open(STATE))
    except Exception: st = {}
    st.setdefault("sent", {}); st.setdefault("levels", {}); st.setdefault("ny", {})
    syms = cfg.get("symbols") or list(data)
    out = 0; ph_now = phase(L, now); info = {}
    if "notice|v2" not in st["sent"]:                                          # one-off: tell Dayo what changed (31 Dec 2026)
        if send("🆕 INSTITUTIONAL PDH/PDL ALERTS — updated\n"
                "1. 🏦 FVG ALERT: PDH or PDL taken in Asia or London INSIDE a D1, H4 or H1 FVG, with continuation vs reversal, "
                "evidence (rejection, displacement, MSS), next liquidity target and setup status.\n"
                "2. 📋 PRE-LONDON UPDATE (7:30 AM WAT): Asian raids, FVG raids, outlook, Asian range targets, London scenarios.\n"
                "3. 📋 PRE-NEW YORK UPDATE (12:45 PM WAT): raids and retests, FVGs respected / filled / invalidated, Asia → London "
                "delivery, daily targets, NY scenarios.\n"
                "4. 🗽 LIVE NEW YORK: for instruments with an FVG alert, only meaningful changes (raids of Asian/London highs-lows, "
                "retests, displacement + MSS, scenario VALID / WEAKENED / INVALIDATED).\n"
                "5. 🎯 VALIDATED SETUP: retest of a raided level confirmed by 5M structure.\n"
                "Hierarchy: D1 direction · H4 structure + FVGs · H1 intraday · 5M confirmation. A sweep alone is never a confirmed reversal. "
                "The old one-line touch / raid / retest notices are retired."):
            st["sent"]["notice|v2"] = now + 400 * 86400; out += 1
    for s in syms:
        if s not in data or s in L.CRYPTO: continue
        C, meta = data[s]
        D1 = bars(C, "D1", now); H4 = bars(C, "H4", now); H1 = bars(C, "H1", now); M15 = bars(C, "M15", now)
        if len(D1) < 10 or len(H1) < 30 or len(M15) < 30: continue
        pd_, ds = D1[-1], D1[-1]["e"]
        a1 = atr(H1)
        if not a1: continue
        dg = meta["spec"]["digits"]; fx = lambda x, g=dg: f"{x:.{g}f}"; px = M15[-1]["c"]
        R = ranges(L, M15, ds); pw = prev_week(D1, ds)
        I = info[s] = dict(fx=fx, px=px, a1=a1, R=R, pd=pd_, pw=pw, ds=ds, D1t=trend(L, D1[-120:]), H4t=trend(L, H4[-200:]), H1t=trend(L, H1[-200:]),
                           H1=H1, M15=M15, raids={}, fv={}, D1=D1, H4=H4)
        for side, Lv, nm in ((1, pd_["h"], "PDH"), (-1, pd_["l"], "PDL")):
            lk = f"{s}|{nm}|{ds}"
            r = raid(L, s, side, Lv, H1, M15, ds, a1, now)
            if not r: continue
            I["raids"][nm] = r
            rec = st["levels"].setdefault(lk, dict(sym=s, nm=nm, side=side, L=Lv, dg=dg, a1=a1, ds=ds, ev=[], opp=pd_["l"] if side == 1 else pd_["h"]))
            evn = {"RAID": "RAID", "SWEPT": "SWEEP", "ACCEPTED": "DISPLACEMENT" if r["disp_cont"] else "ACCEPTED", "RECLAIMED": "RECLAIMED"}[r["status"]]
            t_ev = r["hit"]["e"] if r["status"] == "RAID" else (r["back"]["e"] if r["back"] else r["close"]["e"])
            if not any(x["ev"] == evn for x in rec["ev"]): rec["ev"].append(dict(ev=evn, t=t_ev, sess=phase(L, t_ev)))
            rec["ext"] = r["ext"]; rec["sess"] = r["sess"]
            # FVGs the raid traded into (as known at the raid)
            hit_t = r["hit"]["t"]; lo_, hi_ = sorted((Lv, r["ext"])); tol = 0.05 * a1
            hits = [f for tf, b, n in (("D1", D1, 60), ("H4", H4, 120), ("H1", H1, 48)) for f in fvgs(b, tf, hit_t, n) if f["lo"] - tol <= hi_ and f["hi"] + tol >= lo_]
            I["fv"][nm] = hits; rec["fvg"] = [dict(tf=f["tf"], dir=f["dir"], lo=f["lo"], hi=f["hi"], t=f["t"]) for f in hits]
            # ---- 1. FVG alert (Asian / London raids, once the H1 close has decided)
            if r["sess"] not in ("Asian", "London") or not hits or r["status"] == "RAID": continue
            k1, k2 = lk + "|FVG", lk + "|FVG_CONF"
            if k2 in st["sent"] or (k1 in st["sent"] and r["status"] not in ("SWEPT", "RECLAIMED")): continue
            d, verdict, evid, tf, ev = read(L, s, side, Lv, r, M15, now)
            rec["read"] = verdict.split(" (")[0]; rec["dir"] = d
            conf = verdict.startswith("REVERSAL — CONFIRMED")
            if k1 in st["sent"] and (not conf or k2 in st["sent"]): continue
            if k1 not in st["sent"] and now - t_ev > 2 * 3600: st["sent"][k1] = st["sent"][k2] = now; continue   # stale (e.g. first run): no alert, no follow-up
            rng = R.get("Asian", {}); cand = [(pd_["l"] if side == 1 else pd_["h"], "opposite PD level"), (rng.get("l"), "Asian low"), (rng.get("h"), "Asian high"),
                                             (R.get("London", {}).get("l"), "London low"), (R.get("London", {}).get("h"), "London high")]
            if pw: cand += [(pw["h"], "PWH"), (pw["l"], "PWL")]
            T = targets(d or -side, px, cand) if d else []
            if not T and d == side: T = [(px + d * 1.0 * a1, "1 x H1 ATR projection")]
            fz = "; ".join("%s %s %s – %s (formed %s %s)" % (f["tf"], "bullish" if f["dir"] == 1 else "bearish", fx(f["lo"]), fx(f["hi"]), wday(f["t"]), w12(f["t"]))
                           for f in sorted(hits, key=lambda f: ["D1", "H4", "H1"].index(f["tf"])))
            inval = ("an H1 close beyond the raid extreme %s" % fx(r["ext"])) if d == -side else ("an H1 close back %s %s" % ("below" if side == 1 else "above", fx(Lv)))
            status = ("SETUP FORMING — wait for the retest of %s and %s confirmation (VALIDATED SETUP card follows if it prints)" % (fx(Lv), tf) if conf or verdict.startswith("CONTINUATION — CONFIRMED")
                      else "WATCH — evidence incomplete, no setup yet")
            if k1 in st["sent"]:                                                       # the one follow-up: reversal now confirmed
                st["sent"][k2] = now
                if now - st["sent"][k1] > 6 * 3600: continue                           # too late to be useful
                if send("✅ UPDATE · %s %s %s — reversal now CONFIRMED\n%s\nNext liquidity: %s\nInvalid on %s. Context, not an order." % (
                        s, nm, fx(Lv), evid, " → ".join("%s (%s)" % (fx(p), n) for p, n in T) or "-", inval)): out += 1
                continue
            st["sent"][k1] = now; rec["alerted"] = True
            if conf: st["sent"][k2] = now
            txt = ("🏦 %s RAID INSIDE %s FVG · %s — %s session\n"
                   "Level taken: %s %s at %s WAT · extreme %s · price now %s\n"
                   "FVG: %s\n"
                   "Read: %s\n"
                   "Evidence: %s\n"
                   "Bias: D1 %s · H4 %s · H1 %s\n"
                   "Next liquidity: %s\n"
                   "Status: %s · invalid on %s\n"
                   "Context, not an order. Not financial advice.") % (
                nm, "/".join(sorted({f["tf"] for f in hits}, key=["D1", "H4", "H1"].index)), s, r["sess"], nm, fx(Lv), w12(r["hit"]["e"]), fx(r["ext"]), fx(px),
                fz, verdict, evid, I["D1t"], I["H4t"], I["H1t"], " → ".join("%s (%s)" % (fx(p), n) for p, n in T) or "-", status, inval)
            if send(txt): out += 1
        # ---- 5. retest + VALIDATED SETUP (London: Asian levels · New York: Asian + London levels)
        for lk, rec in list(st["levels"].items()):
            if rec["sym"] != s or rec["ds"] != ds or not rec["ev"] or ph_now not in ("London", "New York"): continue
            taken_in = min(rec["ev"], key=lambda x: x["t"])["sess"]
            if not ((ph_now == "London" and taken_in == "Asian") or (ph_now == "New York" and taken_in in ("Asian", "London"))): continue
            Lv, A = rec["L"], rec["a1"]; last_ev = max(rec["ev"], key=lambda x: x["t"])
            after = [b for b in M15 if b["t"] >= last_ev["t"]]
            away = next((i for i, b in enumerate(after) if max(abs(b["h"] - Lv), abs(b["l"] - Lv)) >= 0.5 * A), None)
            if away is None: continue
            rt = next((b for b in after[away + 1:] if b["l"] - 0.15 * A <= Lv <= b["h"] + 0.15 * A and phase(L, b["e"]) == ph_now), None)
            if not rt: continue
            prev = after[after.index(rt) - 1]; d = 1 if prev["c"] > Lv else -1
            kind = {"SWEEP": "reversal", "RECLAIMED": "reversal", "DISPLACEMENT": "continuation", "ACCEPTED": "continuation"}.get(last_ev["ev"], "reaction")
            rec.setdefault("retests", {})[ph_now] = dict(t=rt["e"], d=d, kind=kind)
            rkey = f"{lk}|RETEST|{ph_now}"
            if rkey not in st["sent"]:
                st["sent"][rkey] = now
                if False and ph_now == "London" and now - rt["e"] <= 2 * 3600:       # v2: no separate retest messages (pre-NY lists them; NY retests go into the live NY update)
                    if send("ℹ️ LONDON RETEST · %s %s %s\nTaken in Asia (%s, %s WAT) · back at the level at %s WAT from %s: %s case if it holds (%s)\nWaiting for 5M structure before it counts as a setup." % (
                            s, rec["nm"], fx(Lv), last_ev["ev"].lower(), w12(last_ev["t"]), w12(rt["e"]), "above" if d == 1 else "below", kind,
                            "support → BUY side" if d == 1 else "resistance → SELL side")): out += 1
            vkey = f"{lk}|VALID|{ph_now}"
            if vkey in st["sent"]: continue
            e0, tf = mss(L, s, now, rt["t"], d, M15)
            if not e0 or not (rt["e"] <= e0["e"] <= rt["e"] + 2 * 3600): continue
            src = (m5(L, s, now) if tf == "5M" else None) or M15
            seg = [b for b in src if rt["t"] <= b["t"] < e0["e"]] or [rt]
            broke = any((b["c"] < Lv - 0.1 * A) if d == 1 else (b["c"] > Lv + 0.1 * A) for b in H1 if rt["t"] <= b["t"] and b["e"] <= e0["e"])
            st["sent"][vkey] = now
            if broke or now - e0["e"] > 3600: continue
            ent = next((b["c"] for b in src if b["e"] == e0["e"]), None)
            if ent is None: continue
            ex = min(b["l"] for b in seg) if d == 1 else max(b["h"] for b in seg)
            stp = ex - d * 0.1 * A; risk = (ent - stp) * d
            if risk <= 0: continue
            t1 = ent + d * 2 * risk; opp = rec.get("opp"); t2 = opp if opp is not None and (opp - t1) * d > 0 else None
            rec.setdefault("setups", []).append(dict(t=e0["e"], d=d))
            if send("🎯 VALIDATED SETUP · %s %s %s retest — %s\n%s %s · entry %s (%s structure break, close %s WAT)\nSL %s · T1 %s (2R)%s\nLevel taken in the %s session (%s); retest in %s held.\nBias: D1 %s · H4 %s. A setup to evaluate, not an order. Not financial advice." % (
                    s, rec["nm"], fx(Lv), kind.upper(), "🟢 BUY" if d == 1 else "🔴 SELL", s, fx(ent), tf, w12(e0["e"]), fx(stp), fx(t1),
                    (" · T2 %s (opposite PD level)" % fx(t2)) if t2 else "", taken_in, last_ev["ev"].lower(), ph_now, I["D1t"], I["H4t"])): out += 1; st["ny"].setdefault(f"{s}|{ds}", {})["force"] = True
        # ---- 4. live New York update
        if ph_now == "New York":
            recs = [r_ for r_ in st["levels"].values() if r_["sym"] == s and r_["ds"] == ds and r_.get("sess") in ("Asian", "London") and r_["ev"]]
            if recs and any(r_.get("alerted") for r_ in recs):                      # only instruments that got an FVG alert today
                out += ny_update(L, s, I, recs, st, now, send)
    # ---- 2 / 3. pre-London and pre-New York updates
    w = dt.datetime.fromtimestamp(now, WAT); hm = w.hour * 60 + w.minute
    for nm_, at in (("pre-London", 7 * 60 + 30), ("pre-New York", 12 * 60 + 45)):
        k = f"list|{nm_}|{w.date()}"
        if k in st["sent"] or not (at <= hm < at + 60) or w.weekday() >= 5: continue
        txt = pre_london(L, info, st, now) if nm_ == "pre-London" else pre_ny(L, info, st, now)
        if send(txt): st["sent"][k] = now; out += 1
    cut = now - 3 * 86400
    st["sent"] = {k: v for k, v in st["sent"].items() if v > cut}
    st["levels"] = {k: v for k, v in st["levels"].items() if v["ds"] > cut}
    st["ny"] = {k: v for k, v in st["ny"].items() if int(k.split("|")[1]) > cut}
    json.dump(st, open(STATE, "w"), separators=(",", ":"))
    return out


def _rank(rec):
    return (0 if rec.get("fvg") else 1, 0 if str(rec.get("read", "")).endswith("CONFIRMED") else 1, -max(x["t"] for x in rec["ev"]))


def _fvg_txt(rec, fx):
    return "; ".join("%s %s %s – %s" % (f["tf"], "bull" if f["dir"] == 1 else "bear", fx(f["lo"]), fx(f["hi"])) for f in rec.get("fvg", []))


def _outlook(rec):
    last = max(rec["ev"], key=lambda x: x["t"])["ev"]
    return {"SWEEP": "reversal outlook — unconfirmed until displacement + MSS", "RECLAIMED": "reversal outlook (failed breakout)",
            "DISPLACEMENT": "continuation outlook", "ACCEPTED": "continuation outlook — weak (no displacement)", "RAID": "undecided (H1 not closed)"}.get(last, "undecided")


def pre_london(L, info, st, now):
    recs = sorted([r for r in st["levels"].values() if r["sym"] in info and r["ds"] == info[r["sym"]]["ds"] and any(x["sess"] == "Asian" for x in r["ev"])], key=_rank)
    taken = sorted({r["sym"] for r in recs}); untouched = sorted(s for s in info if s not in taken)
    L_ = ["📋 PRE-LONDON UPDATE — %s, %s WAT" % (wday(now), w12(now)),
          "Asian session: PDH/PDL taken on %d instrument(s) · untouched on %d" % (len(taken), len(untouched))]
    fv = [r for r in recs if r.get("fvg")]
    L_.append("\n★ Raids inside a D1/H4/H1 FVG:" if fv else "\n★ Raids inside a D1/H4/H1 FVG: none")
    for r in fv[:6]:
        fx = info[r["sym"]]["fx"]
        L_.append("• %s %s %s %s inside %s → %s" % (r["sym"], r["nm"], fx(r["L"]), max(r["ev"], key=lambda x: x["t"])["ev"].lower(), _fvg_txt(r, fx), _outlook(r)))
    other = [r for r in recs if not r.get("fvg")]
    if other:
        L_.append("\nOther Asian raids:")
        for r in other[:8]:
            fx = info[r["sym"]]["fx"]; L_.append("• %s %s %s %s → %s" % (r["sym"], r["nm"], fx(r["L"]), max(r["ev"], key=lambda x: x["t"])["ev"].lower(), _outlook(r)))
    L_.append("\nAsian range liquidity → likely London targets and scenarios:")
    for r in recs[:8]:
        I = info[r["sym"]]; fx = I["fx"]; A = I["R"].get("Asian")
        if not A: continue
        rev = max(r["ev"], key=lambda x: x["t"])["ev"] in ("SWEEP", "RECLAIMED"); sd = r["side"]
        if rev:
            tg_ = sorted([(A["l"] if sd == 1 else A["h"], "Asian " + ("low" if sd == 1 else "high")), (r["opp"], "PDL" if sd == 1 else "PDH")], key=lambda x: abs(x[0] - I["px"]))
            tgt = ", then ".join("%s (%s)" % (fx(p_), n_) for p_, n_ in tg_)
            scen = "retest of %s from %s that holds = reversal %s case; H1 close back %s %s (raid extreme) = scenario invalid, continuation" % (
                fx(r["L"]), "below" if sd == 1 else "above", "SELL" if sd == 1 else "BUY", "above" if sd == 1 else "below", fx(r.get("ext", r["L"])))
        else:
            pw = I["pw"]; nxt = (pw["h"] if sd == 1 else pw["l"]) if pw and ((pw["h"] if sd == 1 else pw["l"]) - I["px"]) * sd > 0 else None
            tgt = ("%s (%s)" % (fx(nxt), "PWH" if sd == 1 else "PWL")) if nxt else "1 x H1 ATR beyond the Asian %s (%s)" % ("high" if sd == 1 else "low", fx((A["h"] if sd == 1 else A["l"]) + sd * I["a1"]))
            scen = "retest of %s from %s that holds = continuation %s case; displacement beyond the Asian %s %s = London expansion; H1 close back %s %s = failed breakout" % (
                fx(r["L"]), "above" if sd == 1 else "below", "BUY" if sd == 1 else "SELL", "high" if sd == 1 else "low", fx(A["h"] if sd == 1 else A["l"]), "below" if sd == 1 else "above", fx(r["L"]))
        L_.append("• %s · Asia %s – %s · targets: %s\n   %s" % (r["sym"], fx(A["l"]), fx(A["h"]), tgt, scen))
    if not recs: L_.append("• none: no PDH/PDL taken in Asia. London raids of PDH/PDL inside an FVG will be alerted live.")
    L_.append("\nUntouched: " + (", ".join(untouched) if untouched else "none"))
    L_.append("Rule: a sweep alone is not a reversal — rejection, displacement and structure first. Context, not orders.")
    return "\n".join(L_)


def pre_ny(L, info, st, now):
    recs = sorted([r for r in st["levels"].values() if r["sym"] in info and r["ds"] == info[r["sym"]]["ds"] and any(x["sess"] in ("Asian", "London") for x in r["ev"])], key=_rank)
    L_ = ["📋 PRE-NEW YORK UPDATE — %s, %s WAT" % (wday(now), w12(now)),
          "Asian + London: PDH/PDL taken on %d instrument(s)" % len({r["sym"] for r in recs})]
    L_.append("\nRaids and retests:")
    for r in recs[:10]:
        fx = info[r["sym"]]["fx"]; rt = r.get("retests", {}).get("London")
        L_.append("• %s %s %s — %s%s" % (r["sym"], r["nm"], fx(r["L"]), " → ".join("%s (%s %s)" % (x["ev"].lower(), x["sess"], w12(x["t"])) for x in sorted(r["ev"], key=lambda x: x["t"])),
                                          (" · retested in London %s" % w12(rt["t"])) if rt else ""))
    if not recs: L_.append("• none")
    fv = [r for r in recs if r.get("fvg")]
    if fv:
        L_.append("\nFVGs at the raids (since the raid):")
        for r in fv[:6]:
            I = info[r["sym"]]; fx = I["fx"]
            t0 = min(x["t"] for x in r["ev"])
            L_.append("• %s %s: %s" % (r["sym"], r["nm"], "; ".join("%s %s %s – %s %s" % (f["tf"], "bull" if f["dir"] == 1 else "bear", fx(f["lo"]), fx(f["hi"]), fvg_now(f, I["H1"], t0)) for f in r["fvg"])))
    L_.append("\nAsia → London delivery:")
    seen = []
    for r in recs:
        s = r["sym"]
        if s in seen: continue
        seen.append(s); I = info[s]; A, Lo = I["R"].get("Asian"), I["R"].get("London")
        if not (A and Lo): continue
        da = A["c"] - A["o"]; dl = Lo["c"] - Lo["o"]; a1 = I["a1"]
        side_a = "up" if da > 0.3 * a1 else "down" if da < -0.3 * a1 else "flat"
        side_l = "up" if dl > 0.3 * a1 else "down" if dl < -0.3 * a1 else "flat"
        verdict = "London CONTINUED Asia" if side_a == side_l and side_a != "flat" else "London REVERSED Asia" if "flat" not in (side_a, side_l) else "no clear delivery"
        L_.append("• %s: Asia %s, London %s → %s" % (s, side_a, side_l, verdict))
        if len(seen) >= 8: break
    L_.append("\nDaily liquidity targets:")
    for s in seen:
        I = info[s]; fx = I["fx"]; pd_ = I["pd"]; tm = [b for b in I["M15"] if b["t"] >= I["ds"]]
        if not tm: continue
        hi, lo = max(b["h"] for b in tm), min(b["l"] for b in tm)
        adr = sum(b["h"] - b["l"] for b in I["D1"][-20:]) / 20
        L_.append("• %s: PDH %s %s · PDL %s %s · day range %d%% of ADR(20)" % (
            s, fx(pd_["h"]), "taken ✓" if hi > pd_["h"] else "open (%s away)" % fx(pd_["h"] - I["px"]), fx(pd_["l"]), "taken ✓" if lo < pd_["l"] else "open (%s away)" % fx(I["px"] - pd_["l"]),
            round(100 * (hi - lo) / adr) if adr else 0))
    L_.append("\nNew York scenarios:")
    for r in recs[:8]:
        I = info[r["sym"]]; fx = I["fx"]; sd = r["side"]; Lo = I["R"].get("London") or I["R"].get("Asian") or {}
        rev = max(r["ev"], key=lambda x: x["t"])["ev"] in ("SWEEP", "RECLAIMED")
        if rev:
            L_.append("• %s %s: reversal continues if price breaks the London %s %s → %s; retest of %s from %s = %s area; invalid on an H1 close beyond %s" % (
                r["sym"], r["nm"], "low" if sd == 1 else "high", fx(Lo.get("l" if sd == 1 else "h", r["opp"])), fx(r["opp"]), fx(r["L"]), "below" if sd == 1 else "above",
                "SELL" if sd == 1 else "BUY", fx(r.get("ext", r["L"]))))
        else:
            L_.append("• %s %s: continuation if the London %s %s breaks with displacement; retest of %s from %s = %s area; H1 close back %s %s = failed breakout, reversal risk" % (
                r["sym"], r["nm"], "high" if sd == 1 else "low", fx(Lo.get("h" if sd == 1 else "l", r["L"])), fx(r["L"]), "above" if sd == 1 else "below",
                "BUY" if sd == 1 else "SELL", "below" if sd == 1 else "above", fx(r["L"])))
    L_.append("\nLive New York updates follow for instruments that had an FVG raid alert (★), only when something meaningful changes. Context, not orders.")
    return "\n".join(L_)


def ny_update(L, s, I, recs, st, now, send):
    """One message per instrument per slot with what is new in New York; rate-limited; scenario VALID / WEAKENED / INVALIDATED."""
    fx = I["fx"]; a1 = I["a1"]; M15 = I["M15"]; H1 = I["H1"]; R = I["R"]
    key = f"{s}|{I['ds']}"; ns = st["ny"].setdefault(key, {})
    for k_, v_ in (("done", []), ("last", 0), ("n", 0), ("state", {})): ns.setdefault(k_, v_)
    ny = [b for b in M15 if b["t"] >= I["ds"] and phase(L, b["t"]) == "New York"]
    if not ny: return 0
    items = []; urgent = ns.pop("force", False)
    # earlier delivery (Asian open -> London close) vs New York so far
    A, Lo = R.get("Asian"), R.get("London")
    if A and Lo:
        earlier = Lo["c"] - A["o"]; nym = I["px"] - ny[0]["o"]
        if abs(nym) >= 0.5 * a1 and abs(earlier) >= 0.3 * a1:
            tag = "continuing" if nym * earlier > 0 else "reversing"
            k = "deliv|" + tag
            if k not in ns["done"]: ns["done"].append(k); items.append(("New York is %s the Asian/London delivery (%s %s since the NY open)" % (tag.upper(), "+" if nym > 0 else "−", fx(abs(nym))), tag == "reversing"))
    # Asian / London highs and lows raided in NY
    for nm, rg in (("Asian", A), ("London", Lo)):
        if not rg: continue
        for sd, lv, lab in ((1, rg["h"], "high"), (-1, rg["l"], "low")):
            hit = next((b for b in ny if (b["h"] > lv if sd == 1 else b["l"] < lv)), None)
            k = f"raid|{nm}|{lab}"
            if not hit or k in ns["done"]: continue
            h1c = next((b for b in H1 if b["e"] > hit["t"]), None)
            if not h1c: continue                                                   # wait for the H1 close to judge it
            ns["done"].append(k)
            if now - h1c["e"] > 2 * 3600: continue
            res = " · H1 closed back inside: SWEEP (reversal case, needs displacement + MSS)" if ((h1c["c"] < lv) if sd == 1 else (h1c["c"] > lv)) else " · H1 ACCEPTED beyond (continuation case)"
            items.append(("%s %s %s raided at %s WAT%s" % (nm, lab, fx(lv), w12(hit["e"]), res), True))
    # retests of the raided PDH/PDL in NY
    for rec in recs:
        rt = rec.get("retests", {}).get("New York")
        k = "retest|" + rec["nm"]
        if rt and k not in ns["done"]:
            ns["done"].append(k)
            items.append(("%s %s retested at %s WAT from %s — %s case if it holds (5M structure needed)" % (rec["nm"], fx(rec["L"]), w12(rt["t"]), "above" if rt["d"] == 1 else "below", rt["kind"]), True))
    # new displacement + MSS in NY, new H1 FVG formed in NY
    disp = [b for b in ny if abs(b["c"] - b["o"]) >= 0.6 * a1]
    if disp:
        b = disp[-1]; d = 1 if b["c"] > b["o"] else -1; k = f"disp|{b['t']}"
        if k not in ns["done"] and now - b["e"] <= 2 * 3600:
            ev, tf = mss(L, s, now, b["t"] - 900, d, M15)
            if ev and ev["e"] <= b["e"] + 3600:                                    # displacement counts only with a structure break (MSS)
                ns["done"].append(k)
                items.append(("%s displacement at %s WAT (body %.1f x H1 ATR) + %s MSS %s" % ("Bullish" if d == 1 else "Bearish", w12(b["e"]), abs(b["c"] - b["o"]) / a1, tf, w12(ev["e"])), True))
            elif now - b["e"] > 3600: ns["done"].append(k)
    for f in fvgs(H1, "H1", now, 12)[-1:]:
        k = f"fvg|{f['t']}"
        if f["t"] >= ny[0]["t"] and k not in ns["done"]:
            ns["done"].append(k); ns["held"] = [x for x in ns.get("held", []) if not str(x[0]).startswith("New H1")]; items.append(("New H1 %s FVG %s – %s (formed %s WAT)" % ("bullish" if f["dir"] == 1 else "bearish", fx(f["lo"]), fx(f["hi"]), w12(f["t"])), False))
    # scenario per raided level: VALID / WEAKENED / INVALIDATED
    for rec in recs:
        last = max(rec["ev"], key=lambda x: x["t"])["ev"]; sd = rec["side"]; Lv = rec["L"]; ext = rec.get("ext", Lv)
        rev = last in ("SWEEP", "RECLAIMED"); h1ny = [b for b in H1 if b["t"] >= ny[0]["t"]]
        if rev:
            bad = any((b["c"] > ext) if sd == 1 else (b["c"] < ext) for b in h1ny)
            weak = (not bad) and abs(I["px"] - Lv) <= 0.15 * a1
        else:
            bad = any((b["c"] < Lv - 0.1 * a1) if sd == 1 else (b["c"] > Lv + 0.1 * a1) for b in h1ny)
            weak = (not bad) and abs(I["px"] - Lv) <= 0.15 * a1
        stt = "INVALIDATED" if bad else "WEAKENED" if weak else "VALID"
        prev = ns["state"].get(rec["nm"], "VALID")
        order = ["VALID", "WEAKENED", "INVALIDATED"]
        if order.index(stt) > order.index(prev):
            ns["state"][rec["nm"]] = stt; urgent |= stt == "INVALIDATED"
            why = (("H1 closed beyond the raid extreme %s" % fx(ext)) if rev else ("H1 closed back %s %s" % ("below" if sd == 1 else "above", fx(Lv)))) if bad else \
                  ("price back at %s without confirmation" % fx(Lv))
            items.append(("Scenario (%s %s, %s) → %s at %s WAT: %s" % (rec["nm"], fx(Lv), "reversal" if rev else "continuation", stt, w12(now), why), True))
    held = ns.get("held", [])
    major = any(m for _, m in items) or any(m for _, m in held)
    if not major:                                                              # minor items only ride along with a meaningful update
        ns["held"] = (held + [list(x) for x in items])[-6:]; return 0
    if (ns["n"] >= MAX_NY and not urgent) or (not urgent and now - ns["last"] < GAP_NY):
        ns["held"] = (held + [list(x) for x in items])[-6:]; return 0             # rate-limited: carried into the next update
    items = [tuple(x) for x in ns.pop("held", [])] + items
    d = 1 if I["px"] - ny[0]["o"] > 0 else -1
    cand = [(I["pd"]["h"], "PDH"), (I["pd"]["l"], "PDL")] + [(rg[k_], "%s %s" % (nm, "high" if k_ == "h" else "low")) for nm, rg in R.items() if rg and nm != "New York" for k_ in ("h", "l")]
    cand = [(p_, n_) for p_, n_ in cand if abs(p_ - I["px"]) > 0.1 * a1]
    if I["pw"]: cand += [(I["pw"]["h"], "PWH"), (I["pw"]["l"], "PWL")]
    T = targets(d, I["px"], cand)
    txt = ("🗽 LIVE NEW YORK · %s — %s WAT · price %s\n" % (s, w12(now), fx(I["px"])) + "\n".join("• " + x for x, _ in items) +
           "\nNext liquidity (%s): %s\nBias: D1 %s · H4 %s · H1 %s. Context, not an order." % ("up" if d == 1 else "down", " → ".join("%s (%s)" % (fx(p), n) for p, n in T) or "-",
                                                                                         I["D1t"], I["H4t"], I["H1t"]))
    if send(txt): ns["last"] = now; ns["n"] += 1; return 1
    return 0
