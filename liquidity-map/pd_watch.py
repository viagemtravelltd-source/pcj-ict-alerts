#!/usr/bin/env python3
"""PDH / PDL liquidity-raid & New York retest alert system: Dayo's chat only (LM_TG_*). Added 17 Dec 2026 at Dayo's request,
relayed by PcJ. Called from lm_scan_v21.py every 15-minute slot, after the raid scan, with the same candles.

Streams (one message per event; no repeats unless something new happens):
  1. IMMEDIATE PDH / PDL EVENTS, Asian and London sessions (D1 open 01:00 WAT to the end of the London lunch raid):
     TOUCH (taps within 0.05 x H1 ATR, not through) · RAID (trades through, H1 not closed yet) · SWEEP + REJECTION (H1 closes
     back inside) · DISPLACEMENT (H1 closes beyond with a strong body or >= 0.3 ATR beyond) / ACCEPTED (closes beyond, weak) ·
     RECLAIMED (accepted, then an H1 close back inside). A raid card the Liquidity Map already sent for the same stage is not
     repeated here.
  2. RETESTS in London (levels taken in Asia) and New York (levels taken in Asia or London): price comes back to within
     0.15 x ATR of the level after moving >= 0.5 x ATR away. INFORMATION first; a VALIDATED SETUP card follows only if an
     M15 CHoCH in the retest direction prints within 2 h while the level holds (entry at that close, stop beyond the retest
     extreme + 0.1 ATR, T1 = 2R, T2 = the opposite PD level when it lies beyond).
  3. PRE-LONDON WATCHLIST (07:30 WAT): every PDH / PDL event of the Asian session.
  4. PRE-NEW YORK WATCHLIST (12:45 WAT): every event of the Asian and London sessions, with retest status.
Times in WAT, 12-hour. Informational alerts are marked ℹ️; only VALIDATED SETUP cards are trade ideas, never orders.
Evidence note (17 Dec 2026 backtest, 33 instruments, 17 months): raids of PDH / PDL are not an edge on their own; treat the
event and retest alerts as context, and the validated setups as candidates still to be proven live.
"""
import datetime as dt, json, os

HERE = os.path.dirname(os.path.abspath(__file__))
STATE = os.path.join(HERE, "state", "pd_watch.json")
WAT = dt.timezone(dt.timedelta(hours=1))
TAG = "🟦 [PDH / PDL WATCH]"
WIN_ = {"M15": 900, "H1": 3600, "D1": 86400}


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


def run(L, data, now, allr, main_state, send):
    """L = the lm_scan_v21 module; data = {sym: (candles, meta)}; allr = this slot's raid_scan results; send(text) -> bool."""
    cfg = L.LMC.get("pd_watch", {})
    if not cfg.get("enabled", True) or L.LMC.get("paused"): return 0
    nyn = dt.datetime.fromtimestamp(now, L.NY)
    if nyn.weekday() == 5 or (nyn.weekday() == 6 and nyn.hour < 18) or (nyn.weekday() == 4 and nyn.hour >= 17): return 0
    try: st = json.load(open(STATE))
    except Exception: st = {}
    st.setdefault("sent", {}); st.setdefault("levels", {})
    syms = cfg.get("symbols") or list(data)
    out = 0; ph_now = phase(L, now)
    by = {}
    for r in allr:
        if "PD" in r["kinds"]: by[(r["sym"], r["side"])] = r
    for s in syms:
        if s not in data or s in L.CRYPTO: continue
        C, meta = data[s]
        D1 = bars(C, "D1", now); H1 = bars(C, "H1", now); M15 = bars(C, "M15", now)
        if len(D1) < 2 or len(H1) < 20 or len(M15) < 20: continue
        pd_, ds = D1[-1], D1[-1]["e"]                                             # previous day = last closed D1; today from its close
        a1 = atr(H1)
        if not a1: continue
        dg = meta["spec"]["digits"]; fx = lambda x: f"{x:.{dg}f}"
        today = [b for b in M15 if b["t"] >= ds]
        for side, Lv, nm in ((1, pd_["h"], "PDH"), (-1, pd_["l"], "PDL")):
            lk = f"{s}|{nm}|{ds}"
            r = by.get((s, side))
            if r and abs(r["L"] - Lv) > 0.1 * a1: r = None
            events = []
            if r:
                close = r.get("close"); t_ev = r["hit"] if r["status"] == "RAID" else r["t_status"]
                if r["status"] == "RAID": events.append(("RAID", r["hit"], "traded through %s — waiting for the H1 close (back inside = sweep, beyond = acceptance)" % fx(Lv)))
                else:
                    if r["status"] in ("SWEPT",): events.append(("SWEEP", t_ev, "SWEEP + REJECTION: H1 closed back %s %s (extreme %s)" % ("below" if side == 1 else "above", fx(Lv), fx(r["ext"]))))
                    if r["status"] in ("ACCEPTED", "RETEST HELD", "FAILED ACCEPTANCE") and close:
                        body = (close["c"] - close["o"]) * side; beyond = (close["c"] - Lv) * side
                        strong = body >= 0.6 * a1 or beyond >= 0.3 * a1
                        events.append(("DISPLACEMENT" if strong else "ACCEPTED", close["e"], ("DISPLACEMENT: H1 closed %s beyond %s with a %.1f x ATR body" if strong else
                                       "ACCEPTED: H1 closed %s beyond %s, no strong displacement (body %.1f x ATR)") % (fx(abs(close["c"] - Lv)), fx(Lv), max(body, 0) / a1)))
                    if r["status"] == "FAILED ACCEPTANCE": events.append(("RECLAIMED", t_ev, "RECLAIMED: accepted, then an H1 close back inside %s (failed breakout)" % fx(Lv)))
            else:
                tb = next((b for b in today if (b["h"] >= Lv - 0.05 * a1 if side == 1 else b["l"] <= Lv + 0.05 * a1)), None)
                if tb: events.append(("TOUCH", tb["e"], "TOUCH: tapped %s (within %s), not traded through" % (fx(Lv), fx(0.05 * a1))))
            for ev, t_ev, txt in events:
                sess = phase(L, t_ev)
                key = f"{lk}|{ev}"
                if key in st["sent"]: continue
                rec = st["levels"].setdefault(lk, dict(sym=s, nm=nm, side=side, L=Lv, dg=dg, a1=a1, ds=ds, ev=[], opp=pd_["l"] if side == 1 else pd_["h"]))
                rec["ev"].append(dict(ev=ev, t=t_ev, sess=sess))
                st["sent"][key] = now
                if sess not in ("Asian", "London") or now - t_ev > 2 * 3600: continue      # NY events / stale: recorded for retests and lists only
                stage = {"RAID": "raid", "SWEEP": "SWEPT", "DISPLACEMENT": "ACCEPTED", "ACCEPTED": "ACCEPTED", "RECLAIMED": "FAILED ACCEPTANCE"}.get(ev)
                if r and stage and f"raid|{s}|{side}|{round(r['L'], 6)}|{r['ds']}|{stage}" in main_state: continue   # already sent as a raid card
                read = ""
                if r and ev != "RAID":
                    read = "\nRead: " + r["verdict"].split(" (")[0].split(":")[0] + " (reversal %d/9 · continuation %d/6) — context, not a signal" % (r["rs"], r["cs"])
                    if r.get("mss"): read += "\nStructure: M15 CHoCH %s at %s" % (r["mss"]["dir"], w12(r["mss"]["e"]))
                if send("ℹ️ %s %s %s — %s session\n%s\n%s WAT · %s%s" % (s, nm, fx(Lv), sess, txt, w12(t_ev), wday(t_ev), read)): out += 1
        # 2. retests during London (Asian levels) and New York (Asian + London levels)
        for lk, rec in list(st["levels"].items()):
            if rec["sym"] != s or rec["ds"] != ds or not rec["ev"] or ph_now not in ("London", "New York"): continue
            first = min(rec["ev"], key=lambda x: x["t"]); taken_in = first["sess"]
            if not ((ph_now == "London" and taken_in == "Asian") or (ph_now == "New York" and taken_in in ("Asian", "London"))): continue
            Lv, sd, A = rec["L"], rec["side"], rec["a1"]; last_ev = max(rec["ev"], key=lambda x: x["t"])
            after = [b for b in M15 if b["t"] >= last_ev["t"]]
            away = next((i for i, b in enumerate(after) if max(abs(b["h"] - Lv), abs(b["l"] - Lv)) >= 0.5 * A), None)
            if away is None: continue
            rt = next((b for b in after[away + 1:] if b["l"] - 0.15 * A <= Lv <= b["h"] + 0.15 * A and phase(L, b["e"]) == ph_now), None)
            if not rt: continue
            rkey = f"{lk}|RETEST|{ph_now}"
            prev = after[after.index(rt) - 1]
            d = 1 if prev["c"] > Lv else -1                                         # approached from above = support test (bullish if it holds)
            kind = {"SWEEP": "reversal", "RECLAIMED": "reversal", "DISPLACEMENT": "continuation", "ACCEPTED": "continuation"}.get(last_ev["ev"], "reaction")
            fx = lambda x, g=rec["dg"]: f"{x:.{g}f}"
            if rkey not in st["sent"]:
                st["sent"][rkey] = now
                if now - rt["e"] <= 2 * 3600:
                    if send("ℹ️ RETEST · %s %s %s\nTaken in the %s session (%s, %s WAT) · retest now in %s at %s WAT\nPrice is back at the level from %s: %s case if it holds (%s)\nWaiting for M15 structure (CHoCH %s) before it counts as a setup." % (
                            s, rec["nm"], fx(Lv), taken_in, last_ev["ev"].lower(), w12(last_ev["t"]), ph_now, w12(rt["e"]), "above" if d == 1 else "below",
                            kind, "support test → BUY side" if d == 1 else "resistance test → SELL side", "bullish" if d == 1 else "bearish")): out += 1
            vkey = f"{lk}|VALID|{ph_now}"
            if vkey in st["sent"]: continue
            m = [b for b in M15 if b["t"] >= rt["t"] - 12 * 900]
            ch = [e for e in L.eng.structure(m)[1] if e["type"] in ("CHoCH", "BOS") and e["dir"] == ("bull" if d == 1 else "bear") and rt["e"] <= e["e"] <= rt["e"] + 2 * 3600]
            if not ch: continue
            e0 = ch[0]; seg = [b for b in M15 if rt["t"] <= b["t"] < e0["e"]]
            broke = any((b["c"] < Lv - 0.1 * A) if d == 1 else (b["c"] > Lv + 0.1 * A) for b in H1 if rt["t"] <= b["t"] and b["e"] <= e0["e"])
            st["sent"][vkey] = now
            if broke or now - e0["e"] > 3600: continue
            ent = next(b["c"] for b in M15 if b["e"] == e0["e"])
            ex = min(b["l"] for b in seg) if d == 1 else max(b["h"] for b in seg)
            stp = ex - d * 0.1 * A; risk = (ent - stp) * d
            if risk <= 0: continue
            t1 = ent + d * 2 * risk; opp = rec.get("opp"); t2 = opp if opp is not None and (opp - t1) * d > 0 else None
            if send("🎯 VALIDATED SETUP · %s %s %s retest — %s\n%s %s · entry %s (M15 structure break %s, close)\nSL %s · T1 %s (2R)%s\nLevel taken in the %s session (%s); retest in %s held, structure confirmed at %s WAT.\nA setup to evaluate, not an order. Not financial advice." % (
                    s, rec["nm"], fx(Lv), kind.upper(), "🟢 BUY" if d == 1 else "🔴 SELL", s, fx(ent), "bull" if d == 1 else "bear", fx(stp), fx(t1),
                    (" · T2 %s (opposite PD level)" % fx(t2)) if t2 else "", taken_in, last_ev["ev"].lower(), ph_now, w12(e0["e"]))): out += 1
    # 3 / 4. pre-London (07:30 WAT) and pre-New York (12:45 WAT) cumulative watchlists
    w = dt.datetime.fromtimestamp(now, WAT); hm = w.hour * 60 + w.minute
    for nm_, at, sessions in (("pre-London", 7 * 60 + 30, ("Asian",)), ("pre-New York", 12 * 60 + 45, ("Asian", "London"))):
        k = f"list|{nm_}|{w.date()}"
        if k in st["sent"] or not (at <= hm < at + 60) or w.weekday() >= 5: continue
        rows = []
        for lk, rec in st["levels"].items():
            ev = [x for x in rec["ev"] if x["sess"] in sessions and now - x["t"] < 20 * 3600]
            if not ev: continue
            fx = lambda x, g=rec["dg"]: f"{x:.{g}f}"
            last = max(ev, key=lambda x: x["t"])
            ret = [x.split("|")[-1] for x in st["sent"] if x.startswith(lk + "|RETEST|")]
            rows.append((last["t"], "• %s %s %s — %s (%s, %s WAT)%s · watch %s for a retest: %s" % (
                rec["sym"], rec["nm"], fx(rec["L"]), " → ".join(x["ev"].lower() for x in sorted(ev, key=lambda x: x["t"])), last["sess"], w12(last["t"]),
                (" · retested in " + ", ".join(ret)) if ret else "", fx(rec["L"]),
                {"SWEEP": "reversal case if it rejects again", "RECLAIMED": "reversal case", "DISPLACEMENT": "continuation case if it holds",
                 "ACCEPTED": "continuation case if it holds"}.get(last["ev"], "reaction either way"))))
        rows.sort()
        head = "📋 %s PDH / PDL WATCHLIST — %s, %s WAT\n%s session%s: " % (nm_.upper(), wday(now), w12(now), " + ".join(sessions), "s" if len(sessions) > 1 else "")
        txt = head + ("%d level(s) taken\n" % len(rows) + "\n".join(x[1] for x in rows) if rows else "no PDH / PDL touched, swept or displaced.")
        txt += "\nInformational: a retest counts as a setup only after M15 structure confirms."
        if send(txt): st["sent"][k] = now; out += 1
    cut = now - 3 * 86400
    st["sent"] = {k: v for k, v in st["sent"].items() if v > cut}
    st["levels"] = {k: v for k, v in st["levels"].items() if v["ds"] > cut}
    json.dump(st, open(STATE, "w"), separators=(",", ":"))
    return out
