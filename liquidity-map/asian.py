"""PcJ Asian Session Intelligence v1.4 — automated part (runs inside the Liquidity Map scanner).

What is automated, following the prompt's own conclusion (14A: no playbook qualifies, use it as a timing / context engine):
  1. ASIA REPORT at the end of the PcJ Asian window (00:00 New York = 6:00 AM WAT in winter): for each of the 13 Asia
     instruments, the Asian Range (AR, 20:00-00:00 NY), size as % of ADR(20) on NY-close days, class (Tight / Normal / Wide /
     Expanded), drift and close position, D1 bias, which side is likely raided first (the drift side, 69-74%), the AR
     midpoint (where price returned after the first raid 62-75%), projections, and the expected kind of day.
  2. REFERENCE setup cards during the London Kill Zone window (00:00-05:00 NY = 6:00-11:00 AM WAT, which also covers the
     6-8 AM first-raid window):
       B1 London Judas: the AR side opposite to the D1 bias is swept, then an M15 CHoCH closes back inside the AR.
          Entry = retest of the CHoCH FVG (or 50% of the move); stop beyond the sweep + 1.5x spread;
          TP1 AR mid · TP2 opposite AR extreme · TP3 1.5x AR projection. Needs >= 2.0R to TP2.
       B2 London Continuation: an M15 body closes beyond the AR in the D1 bias direction with displacement.
          Entry = limit on the retest of the broken AR extreme; stop beyond the AR midpoint + 1.5x spread;
          TP 1x / 1.5x / 2x AR projections.
     Every card is labelled REFERENCE (not qualified) with its 14A profit factor, risk capped at 0.25%, grade C.
D1 bias = engine D1 close-based structure (bull / bear); none = no card."""
import bisect, datetime as dt
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York"); WAT = ZoneInfo("Africa/Lagos")
LABEL = "🟧 [ASIAN SESSION v1.4]"
WATCH = ["XAUUSD", "USDJPY", "GBPJPY", "EURJPY", "AUDJPY", "AUDUSD", "NZDUSD", "AUDCHF", "EURAUD", "EURUSD", "GBPUSD", "USTEC", "USOIL"]
# 14A (Exness MT5, ~5 years, 1.5x spread): (PF, n) per playbook
PF = {"XAUUSD": {"B1": (0.63, 142), "B2": (1.14, 286)}, "EURUSD": {"B1": (0.68, 82), "B2": (0.80, 417)}, "GBPUSD": {"B1": (0.76, 87), "B2": (0.77, 429)},
      "USDJPY": {"B1": (0.71, 119), "B2": (0.74, 269)}, "AUDUSD": {"B1": (0.87, 131), "B2": (0.78, 245)}, "NZDUSD": {"B1": (0.62, 115), "B2": (0.63, 252)},
      "GBPJPY": {"B1": (0.64, 108), "B2": (0.78, 331)}, "USTEC": {"B1": (0.89, 117), "B2": (0.81, 392)}, "USOIL": {"B1": (0.69, 144), "B2": (0.71, 424)}}
# XAUUSD decision matrix (Dec 2021 - Dec 2026, 1,289 days): (class, drift vs bias) -> (n, drift side first, reversal, continuation, day range x ADR)
GOLD = {("Tight", "against"): (202, 67, 70, 27, 0.83), ("Tight", "with"): (228, 75, 69, 25, 0.84), ("Normal", "against"): (294, 72, 64, 30, 0.91),
        ("Normal", "with"): (291, 73, 68, 26, 0.92), ("Wide", "against"): (99, 85, 53, 28, 1.01), ("Wide", "with"): (105, 72, 59, 29, 1.15),
        ("Expanded", "against"): (32, 86, 41, 16, 1.36), ("Expanded", "with"): (38, 78, 55, 18, 1.53)}


def wat(t, f="%H:%M"): return dt.datetime.fromtimestamp(t, WAT).strftime(f)


def ny_day_start(t):
    d = dt.datetime.fromtimestamp(t, NY); return int(dt.datetime(d.year, d.month, d.day, tzinfo=NY).timestamp())


def ar_window(now):
    """(start, end) UTC of the most recent COMPLETED PcJ Asian window (20:00-00:00 New York) ending at or before now."""
    end = ny_day_start(now)
    d = dt.datetime.fromtimestamp(end, NY) - dt.timedelta(days=1)
    start = int(dt.datetime(d.year, d.month, d.day, 20, tzinfo=NY).timestamp())
    return start, end


def adr20(H1, before):
    """Average daily range of the last 20 complete NY-close days (17:00 NY roll) before `before`, from H1 bars."""
    days = {}
    for b in H1:
        if b["e"] > before: break
        k = (dt.datetime.fromtimestamp(b["t"], NY) + dt.timedelta(hours=7)).date()
        x = days.setdefault(k, [b["h"], b["l"], 0]); x[0] = max(x[0], b["h"]); x[1] = min(x[1], b["l"]); x[2] += 1
    cur = (dt.datetime.fromtimestamp(before, NY) + dt.timedelta(hours=7)).date()
    rng = [h - l for k, (h, l, n) in sorted(days.items()) if k < cur and n >= 12][-20:]
    return sum(rng) / len(rng) if len(rng) >= 10 else None


def ar_stats(E, meta, now):
    s, e = ar_window(now)
    M = [b for b in E.comp["M15"] if s <= b["t"] and b["e"] <= e]
    if len(M) < 10 or e > now: return None
    hi, lo = max(b["h"] for b in M), min(b["l"] for b in M); size = hi - lo
    adr = adr20(E.comp["H1"], e)
    if not adr or size <= 0: return None
    pct = size / adr * 100
    cls = "Tight" if pct < 25 else "Normal" if pct < 45 else "Wide" if pct < 70 else "Expanded"
    o, c = M[0]["o"], M[-1]["c"]; drift = 1 if c > o else -1 if c < o else 0
    third = "upper third" if c >= lo + 2 * size / 3 else "lower third" if c <= lo + size / 3 else "middle"
    d1 = [b for b in E.comp["D1"] if b["e"] <= now]
    from pcj_ict_engine import structure
    tr = (structure(d1)[0] or [None])[-1] if len(d1) > 20 else None
    bias = 1 if tr == "bull" else -1 if tr == "bear" else 0
    return dict(s=s, e=e, hi=hi, lo=lo, size=size, mid=(hi + lo) / 2, pct=pct, cls=cls, drift=drift, third=third, adr=adr, bias=bias,
                spread=E.sp_pts * meta["spec"]["point"], dg=meta["spec"]["digits"])


def report(data, now):
    """The 6:00 AM WAT Asia report (P2) for the 13 Asia instruments."""
    import pcj_ict_engine as eng
    L = [LABEL, "🌏 ASIA REPORT — range complete · %s WAT" % wat(now, "%a %d %b %Y, %I:%M %p"), "━━━━━━━━━━━━━━━━"]
    n = 0
    for sym in WATCH:
        if sym not in data: continue
        C, meta = data[sym]
        try: A = ar_stats(eng.Engine(C, now, sym), meta, now)
        except Exception as ex: print(sym, "asia stats failed:", type(ex).__name__); A = None
        if not A: continue
        f = lambda x: f"{x:.{A['dg']}f}"
        first = "AR HIGH (drift side)" if A["drift"] == 1 else "AR LOW (drift side)" if A["drift"] == -1 else "no drift — either side"
        vs = "with" if A["drift"] == A["bias"] and A["bias"] else "against" if A["bias"] and A["drift"] else "—"
        day = "big day likely (Expanded Asia: 1.37–2.07× ADR)" if A["cls"] == "Expanded" else "quieter day — trim targets" if A["cls"] == "Tight" else "normal day"
        line = ("%s %s · AR %s – %s (%s%% ADR, %s) · drift %s, closed %s · D1 %s\n   ➜ first raid: %s · AR mid %s · ±1× AR %s / %s · %s"
                % ("🟢" if A["bias"] == 1 else "🔴" if A["bias"] == -1 else "⚪", sym, f(A["lo"]), f(A["hi"]), round(A["pct"]), A["cls"],
                   "▲" if A["drift"] == 1 else "▼" if A["drift"] == -1 else "flat", A["third"], "bull" if A["bias"] == 1 else "bear" if A["bias"] == -1 else "neutral",
                   first, f(A["mid"]), f(A["hi"] + A["size"]), f(A["lo"] - A["size"]), day))
        if sym == "XAUUSD" and (A["cls"], vs) in GOLD:
            g = GOLD[(A["cls"], vs)]
            line += "\n   gold matrix (%s, drift %s bias, n %d): drift side first %d%% · reversal to mid %d%% · continuation %d%% · day %.2f× ADR" % (A["cls"], vs, g[0], g[1], g[2], g[3], g[4])
        L.append(line); n += 1
    if not n: return None
    L += ["━━━━━━━━━━━━━━━━",
          "Tested on 11 instruments, ~5 yr Exness: first AR raid 6–8 AM WAT on 61–71% of days · drift side raided first 69–74% · "
          "after the first raid price returned to the AR mid 62–75% (vs 21–27% one more range) · by 11 AM one side is gone 89–98%. "
          "D1 bias does NOT predict the first side. Timing / context only — no Asian playbook qualifies (14A). Not financial advice."]
    return "\n".join(L)


def _fvg(M, i0, i1, sg):
    """Last 3-bar FVG in direction sg between bar indexes i0..i1 (inclusive): (lo, hi) or None."""
    best = None
    for i in range(max(i0, 0), i1 - 1):
        a, c = M[i], M[i + 2]
        if sg == 1 and c["l"] > a["h"]: best = (a["h"], c["l"])
        if sg == -1 and c["h"] < a["l"]: best = (c["h"], a["l"])
    return best


def cards(data, now, sent):
    """REFERENCE B1 / B2 cards during the London window. Returns [(key, text)] not yet in `sent`."""
    import pcj_ict_engine as eng
    out = []
    for sym in WATCH:
        if sym not in data: continue
        C, meta = data[sym]
        try:
            E = eng.Engine(C, now, sym); A = ar_stats(E, meta, now)
        except Exception as ex: print(sym, "asia cards failed:", type(ex).__name__); continue
        if not A or not A["bias"] or not (A["e"] <= now < A["e"] + 5 * 3600): continue
        sg, sp, f = A["bias"], A["spread"], (lambda x: f"{x:.{A['dg']}f}")
        M = [b for b in E.comp["M15"] if b["e"] <= now]; mt = [b["t"] for b in M]; i0 = bisect.bisect_left(mt, A["e"])
        H1 = E.comp["H1"]; hi1 = bisect.bisect_right(E.ends["H1"], now) - 1; a1 = E.atr_h1[hi1] if hi1 >= 0 else None
        expiry = A["e"] + 5 * 3600; day = wat(A["e"], "%Y-%m-%d")
        # ---- B1: sweep of the side opposite the bias, then an M15 CHoCH closing back inside the AR
        k = "asia|B1|%s|%s" % (sym, day)
        if k not in sent:
            L = A["lo"] if sg == 1 else A["hi"]
            sw = next((i for i in range(i0, len(M)) if (M[i]["l"] < L - sp if sg == 1 else M[i]["h"] > L + sp)), None)
            if sw is not None:
                ext = min(b["l"] for b in M[sw:]) if sg == 1 else max(b["h"] for b in M[sw:])
                ev = next((x for x in E.m15_ev if x["type"] == "CHoCH" and x["dir"] == ("bull" if sg == 1 else "bear") and x["e"] > M[sw]["t"] and x["e"] <= now), None)
                if ev:
                    j = bisect.bisect_left(mt, ev["t"])
                    if j < len(M) and ((M[j]["c"] > L) if sg == 1 else (M[j]["c"] < L)) and now - ev["e"] <= 45 * 60:
                        ext = min(b["l"] for b in M[sw:j + 1]) if sg == 1 else max(b["h"] for b in M[sw:j + 1])
                        fv = _fvg(M, sw, j, sg)
                        entry = (fv[1] + sp if sg == 1 else fv[0]) if fv else (ext + M[j]["c"]) / 2
                        stop = ext - sg * 1.5 * sp; risk = (entry - stop) * sg
                        T = [A["mid"], A["hi"] if sg == 1 else A["lo"], (A["lo"] + 1.5 * A["size"]) if sg == 1 else (A["hi"] - 1.5 * A["size"])]
                        if risk > 0 and (T[1] - entry) * sg / risk >= 2.0:
                            out.append((k, card(sym, "B1 London Judas Reversal", sg, A, entry, stop, T, expiry, f,
                                                "London swept AR %s %s (to %s) → M15 CHoCH closed back inside at %s WAT" % ("low" if sg == 1 else "high", f(L), f(ext), wat(ev["e"])),
                                                "retest of the CHoCH FVG %s–%s" % (f(fv[0]), f(fv[1])) if fv else "50% of the sweep-to-CHoCH move")))
                        else: sent[k] = now                                        # R:R fails: no card today
        # ---- B2: M15 body close beyond the AR in the bias direction with displacement, then retest of the broken extreme
        k = "asia|B2|%s|%s" % (sym, day)
        if k not in sent and a1:
            L = A["hi"] if sg == 1 else A["lo"]
            br = next((i for i in range(i0, len(M)) if ((M[i]["c"] > L + sp) if sg == 1 else (M[i]["c"] < L - sp)) and (M[i]["c"] - M[i]["o"]) * sg >= 0.5 * a1), None)
            if br is not None and now - M[br]["e"] <= 45 * 60:
                entry = L + (sp if sg == 1 else 0); stop = A["mid"] - sg * 1.5 * sp; risk = (entry - stop) * sg
                T = [L + sg * A["size"], L + sg * 1.5 * A["size"], L + sg * 2 * A["size"]]
                if risk > 0 and (T[1] - entry) * sg / risk >= 2.0:
                    out.append((k, card(sym, "B2 London Continuation", sg, A, entry, stop, T, expiry, f,
                                        "M15 body closed %s the AR %s %s with displacement at %s WAT" % ("above" if sg == 1 else "below", "high" if sg == 1 else "low", f(L), wat(M[br]["e"])),
                                        "limit on the retest of the broken AR %s" % ("high" if sg == 1 else "low"))))
                else: sent[k] = now
    return out


def card(sym, play, sg, A, entry, stop, T, expiry, f, trigger, how):
    pf = PF.get(sym, {}).get(play[:2]); risk = (entry - stop) * sg
    bt = "PF %.2f · n %d · Exness MT5 ~5 yr (14A)" % pf if pf else "untested on this instrument"
    side = "BUY" if sg == 1 else "SELL"
    return "\n".join([LABEL, "%s %s %s — %s LIMIT at %s (REFERENCE)" % ("🟢" if sg == 1 else "🔴", side, sym, side, f(entry)), "━━━━━━━━━━━━━━━━",
                      "Playbook: %s · Status: REFERENCE (not qualified) · Grade C" % play,
                      "Backtest: %s — reference setup, no backtested edge after costs" % bt,
                      "Bias frame: D1 %s · AR %s (%d%% ADR) · drift %s" % ("bull" if sg == 1 else "bear", A["cls"], round(A["pct"]),
                                                                               "with bias" if A["drift"] == sg else "against bias" if A["drift"] else "flat"),
                      "Trigger: " + trigger, "Entry: %s (%s)" % (f(entry), how),
                      "Stop: %s (beyond the %s + 1.5× spread)" % (f(stop), "sweep" if play.startswith("B1") else "AR midpoint"),
                      "TP1 / TP2 / TP3: %s / %s / %s → close 40 / 35 / 25%% · breakeven after TP1" % (f(T[0]), f(T[1]), f(T[2])),
                      "R:R: TP1 %.1f · TP2 %.1f · TP3 %.1f" % tuple(abs(t - entry) / risk for t in T),
                      "Risk: 0.25% max (REFERENCE) or paper only",
                      "Expires: %s WAT, %s · no entry if spread > 2× normal" % (wat(expiry, "%I:%M %p"), wat(expiry, "%a %d %b %Y")),
                      "Not financial advice."])
