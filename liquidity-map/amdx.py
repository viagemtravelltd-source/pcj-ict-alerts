"""Price-action AMDX read (replaces the clock-only Quarterly Theory label, 08 Dec 2026).

Time only says WHERE to look; each phase is accepted only if price actually delivered it:
  A  Accumulation   the Asian range (20:00-00:00 New York) is a compressed, two-sided dealing range: < 45% of ADR(20) and Asia did
                    not close at its extreme in a straight drift. Otherwise: "Asia expanded / trended — no accumulation".
  M  Manipulation   the FIRST raid of the Asian range after it closed:
                      against the D1 bias + swept (M15 close back inside within 4 bars)   -> manipulation (Judas) CONFIRMED
                      against the D1 bias + accepted (H1 close beyond)                    -> NOT manipulation: D1 bias challenged
                      with the D1 bias + accepted                                          -> breakout with bias = continuation, not manipulation
                      with the D1 bias + swept back                                        -> failed breakout with bias: caution
  D  Distribution   after the raid, the largest M15 displacement (body >= 0.6 x H1 ATR) with a structure break:
                      in the D1 bias direction -> distribution with HTF; against it -> counter-HTF expansion, reversal risk
  X  Continuation / reversal  an H1 CHoCH against the D1 bias after the expansion leg -> reversal developing; else continuation intact.
Evidence behind the M split (session-level raid backtest, 97,576 verdicts, 07 Dec 2026): after a reclaim price reached the other side of
the range 57% of the time; after a held breakout retest it extended one range 57%. Clock windows alone (lunch raids, quarters) showed
no edge. The read is descriptive context; it does not change a setup's score."""
import bisect


def read(E, now, sess_mod):
    out = {}
    M = [b for b in E.comp["M15"] if b["e"] <= now]
    H1 = [b for b in E.comp["H1"] if b["e"] <= now]
    if len(M) < 50 or len(H1) < 30: return None
    from pcj_ict_engine import structure
    d1 = [b for b in E.comp["D1"] if b["e"] <= now]
    tr = (structure(d1)[0] or [None])[-1] if len(d1) > 20 else None
    bias = 1 if tr == "bull" else -1 if tr == "bear" else 0
    a1 = E.atr_h1[len(H1) - 1] or 0
    adr = sum(b["h"] - b["l"] for b in d1[-20:]) / 20 if len(d1) >= 20 else None
    S = sess_mod.Book(M, now).last("ASIA", now, max_age=22 * 3600)
    if not S or not adr or not a1: return None
    size = S["h"] - S["l"]; pct = size / adr * 100
    asia = [b for b in M if S["start"] <= b["t"] and b["e"] <= S["end"]]
    c = asia[-1]["c"] if asia else S["l"]; o = asia[0]["o"] if asia else c
    at_extreme = (c >= S["h"] - size / 6) or (c <= S["l"] + size / 6)
    trended = at_extreme and abs(c - o) >= 0.6 * size
    out["A"] = ("✓ accumulation — dealing range %d%% ADR, two-sided" % round(pct)) if pct < 45 and not trended else \
               ("✗ no accumulation — Asia %s (%d%% ADR)" % ("trended" if trended else "expanded", round(pct)))
    mt = [b["t"] for b in M]; i0 = bisect.bisect_left(mt, S["end"])
    raid = next((i for i in range(i0, len(M)) if M[i]["h"] > S["h"] or M[i]["l"] < S["l"]), None)
    if raid is None: out["M"] = "… no raid of the Asian range yet"; return dict(out, bias=bias)
    side = 1 if M[raid]["h"] > S["h"] else -1; L = S["h"] if side == 1 else S["l"]
    back = any((M[k]["c"] < L) if side == 1 else (M[k]["c"] > L) for k in range(raid, min(raid + 4, len(M))))
    hb = [h for h in H1 if h["e"] > M[raid]["t"]]
    accepted = bool(hb) and ((hb[0]["c"] > L) if side == 1 else (hb[0]["c"] < L))
    against = bias and side == bias * -1
    nm = "Asian %s" % ("high" if side == 1 else "low")
    if against and back and not accepted: out["M"] = "✓ manipulation (Judas) — %s swept against the D1 bias and closed back inside" % nm
    elif against and accepted: out["M"] = "✗ not manipulation — %s taken against the D1 bias and ACCEPTED: bias challenged" % nm
    elif bias and not against and accepted: out["M"] = "✗ not manipulation — %s broken WITH the D1 bias: continuation" % nm
    elif bias and not against and back: out["M"] = "⚠ failed breakout with the bias — %s swept back inside" % nm
    else: out["M"] = "… %s raided, verdict pending (no D1 bias or no H1 close yet)" % nm
    seg = M[raid:]
    disp = max(seg, key=lambda b: abs(b["c"] - b["o"]))
    if abs(disp["c"] - disp["o"]) >= 0.6 * a1:
        dsg = 1 if disp["c"] > disp["o"] else -1
        ev = [e for e in E.m15_ev if e["e"] >= disp["e"] and e["e"] <= now and e["dir"] == ("bull" if dsg == 1 else "bear")][:1]
        if ev: out["D"] = ("✓ distribution with the HTF — displacement + M15 %s %s" % (ev[0]["type"], "up" if dsg == 1 else "down")) if dsg == bias else \
                          ("⚠ counter-HTF expansion — displacement + M15 %s %s: reversal risk" % (ev[0]["type"], "up" if dsg == 1 else "down"))
        else: out["D"] = "… displacement %s, no structure break yet" % ("up" if dsg == 1 else "down")
        h1ev = structure(hb)[1] if len(hb) >= 5 else []
        if bias and any(e["type"] == "CHoCH" and e["dir"] == ("bear" if bias == 1 else "bull") for e in h1ev):
            out["X"] = "⚠ reversal developing — H1 CHoCH against the D1 bias"
        elif "D" in out and out["D"].startswith("✓"): out["X"] = "continuation intact"
    else: out["D"] = "… no displacement since the raid"
    return dict(out, bias=bias)


def lines(r):
    if not r: return []
    return ["AMDX (price-based): " + " | ".join("%s %s" % (k, r[k]) for k in ("A", "M", "D", "X") if r.get(k))]
