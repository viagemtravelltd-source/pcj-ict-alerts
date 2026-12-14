#!/usr/bin/env python3
"""PcJ Trading Intelligence — procedure v3.11 alert scanner (runs after alert_scan.py in each slot).

Mechanical parts of v3.11, from completed bars on the same feed:
  section 6   fractal swings (D1 2 / H4 + H1 3 bars each side), trend per timeframe, ATR14
  section 6A  D1 + H4 support / resistance zones: clustering, reactions, breaks, score, relative rank
  section 6   daily reference levels: PDH / PDL status (Untouched / Probing / Swept / Accepted /
              Failed acceptance), H1-based, sweep threshold = typical spread
  section 8   D1 range bands, conviction (D1/H4 + D1 EMA 50/200, W1 adjustment), and a candidate
              setup: an H1 fair value gap through the section 8 filters (the stand-in entry model used
              in the v3.11 backtests and the MT4 EA)
Alerts (to the same Telegram chat / WhatsApp as the ICT scanner):
  SETUP    a new candidate limit plan that passes every section 8 filter
  FILLED   that limit was touched before expiry — logged as a paper trade and scored
  LEVEL    PDH / PDL turned Swept, Accepted or Failed acceptance
  BREAK    an H4 close broke a Strong or Medium zone
  BIAS     the D1 bias or conviction changed
Not automated: the news sweep, the event rule and the intermarket check (no feed for them here).
READ-ONLY: GET calls to the price feed only. No credentials in this file.
"""
import bisect, datetime as dt, json, os, statistics, sys, tempfile, time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.argv = sys.argv[:1]
sys.path.insert(0, HERE)
import alert_scan as A                                   # shares the feed calls, Telegram / WhatsApp send and config
NG = A.NG                                                 # news hold (news_guard.py)
eng = A.eng
CFG = A.CFG.get("v311", {})
A.LABEL = "🟪 [PROCEDURE v3.11]"
STATE = os.path.join(HERE, "v311_state.json"); LOGP = os.path.join(HERE, "v311_alerts.json")
NOW = A.NOW; UTC = dt.timezone.utc
wat = lambda t, f="%a %d %b, %I:%M %p": dt.datetime.fromtimestamp(t, eng.WAT).strftime(f).replace(", 0", ", ")
EVID = "Backtest: v3.10–v3.12 on 5 years of gold showed no statistically real edge. Paper trade only."
ROUND = {"XAUUSD": 50, "BTCUSD": 1000, "USTEC": 500, "US30": 500, "USOIL": 1.0}


def rstep(sym): return ROUND.get(sym, 0.50 if sym.endswith("JPY") else 0.0050)


def px(v): return A.px(v)


# ------------------------------------------------------------------ section 6
def fractals(b, k):
    """Confirmed fractal pivots: (index, 'H'|'L', price). The last k bars cannot confirm."""
    out = []
    for i in range(k, len(b) - k):
        if b[i]["h"] > max(x["h"] for x in b[i - k:i]) and b[i]["h"] >= max(x["h"] for x in b[i + 1:i + k + 1]): out.append((i, "H", b[i]["h"]))
        if b[i]["l"] < min(x["l"] for x in b[i - k:i]) and b[i]["l"] <= min(x["l"] for x in b[i + 1:i + k + 1]): out.append((i, "L", b[i]["l"]))
    return out


def trend(piv):
    hs = [p for p in piv if p[1] == "H"][-2:]; ls = [p for p in piv if p[1] == "L"][-2:]
    if len(hs) < 2 or len(ls) < 2: return "range", (hs[-1][2] if hs else None), (ls[-1][2] if ls else None)
    if hs[1][2] > hs[0][2] and ls[1][2] > ls[0][2]: t = "bullish"
    elif hs[1][2] < hs[0][2] and ls[1][2] < ls[0][2]: t = "bearish"
    else: t = "range"
    return t, hs[-1][2], ls[-1][2]


def ema(vals, n):
    if len(vals) < n: return None
    e = sum(vals[:n]) / n; k = 2 / (n + 1)
    for v in vals[n:]: e = v * k + e * (1 - k)
    return e


def rsi(b, n=14):
    """Wilder RSI on closes, one value per bar (None until warmed up)."""
    out = [None] * len(b)
    if len(b) <= n: return out
    g = l = 0.0
    for i in range(1, n + 1):
        d = b[i]["c"] - b[i - 1]["c"]; g += max(d, 0); l += max(-d, 0)
    g /= n; l /= n; out[n] = 100 - 100 / (1 + g / l) if l else 100
    for i in range(n + 1, len(b)):
        d = b[i]["c"] - b[i - 1]["c"]; g = (g * (n - 1) + max(d, 0)) / n; l = (l * (n - 1) + max(-d, 0)) / n
        out[i] = 100 - 100 / (1 + g / l) if l else 100
    return out


def divergence(b, sg, k=3, recent=24, span=(5, 60)):
    """Regular RSI(14) divergence between any two of the last three confirmed fractal swings.
    sg=+1 bullish: lower low in price, higher low in RSI.  sg=-1 bearish: higher high in price, lower high in RSI.
    The divergent (later) swing must be within `recent` bars and not broken by a close since, so a newer swing
    printing afterwards does not hide it."""
    b = b[-300:]; r = rsi(b); kind = "L" if sg == 1 else "H"
    piv = [(i, p) for i, t, p in fractals(b, k) if t == kind and r[i] is not None][-3:]
    for x in range(len(piv) - 1, 0, -1):                 # newest divergent swing first
        i2, p2 = piv[x]
        if len(b) - 1 - i2 > recent: continue
        if (min(y["c"] for y in b[i2:]) <= p2) if sg == 1 else (max(y["c"] for y in b[i2:]) >= p2): continue
        for i1, p1 in reversed(piv[:x]):
            if not (span[0] <= i2 - i1 <= span[1]): continue
            if (sg == 1 and p2 < p1 and r[i2] > r[i1]) or (sg == -1 and p2 > p1 and r[i2] < r[i1]):
                return dict(p1=p1, p2=p2, r1=r[i1], r2=r[i2], t=b[i2]["t"])
    return None


def fvgs(b, n=60):
    out = []
    for i in range(max(0, len(b) - n), len(b) - 2):
        a, c = b[i], b[i + 2]
        if c["l"] > a["h"]:
            lo, hi = a["h"], c["l"]; lo2 = max([lo] + [min(hi, x["l"]) for x in b[i + 3:]] if False else [lo])
            fill = min([x["l"] for x in b[i + 3:]] or [hi])
            if fill > lo: out.append(dict(dir=1, lo=lo, hi=min(hi, fill), t=b[i + 1]["t"], e=c["e"]))
        if c["h"] < a["l"]:
            lo, hi = c["h"], a["l"]; fill = max([x["h"] for x in b[i + 3:]] or [lo])
            if fill < hi: out.append(dict(dir=-1, lo=max(lo, fill), hi=hi, t=b[i + 1]["t"], e=c["e"]))
    return out


# ------------------------------------------------------------------ section 6A
def zones(E, price, d1, h4, d1a, h4a, extras):
    D, H = d1[-400:], h4[-400:]
    piv = [(p, "D1", D[i]["t"], s) for i, s, p in fractals(D, 2)] + [(p, "H4", H[i]["t"], s) for i, s, p in fractals(H, 3)]
    piv = sorted([x for x in piv if abs(x[0] - price) <= 3 * d1a])
    Z = []
    for p in piv:
        if Z:
            z = Z[-1]; mem = z["m"] + [p]; mean = sum(x[0] for x in z["m"]) / len(z["m"])
            if abs(p[0] - mean) <= 0.5 * h4a and max(x[0] for x in mem) - min(x[0] for x in mem) <= h4a: z["m"].append(p); continue
        Z.append(dict(m=[p]))
    for z in Z:
        z["lo"] = min(x[0] for x in z["m"]); z["hi"] = max(x[0] for x in z["m"])
        if z["hi"] - z["lo"] < 0.2 * h4a: mid = (z["lo"] + z["hi"]) / 2; z["lo"], z["hi"] = mid - 0.1 * h4a, mid + 0.1 * h4a
    M = []
    for z in sorted(Z, key=lambda z: z["lo"]):
        if M and z["lo"] <= M[-1]["hi"] and max(z["hi"], M[-1]["hi"]) - M[-1]["lo"] <= 1.5 * h4a:
            M[-1]["hi"] = max(M[-1]["hi"], z["hi"]); M[-1]["m"] += z["m"]; continue
        M.append(z)
    for z in M:
        prev = None; probe = False; cool = -1; z.update(react=0, brk=0, last_r=None, last_b=None, last_b_dir=None, r_after=0, sides=[])
        for i, b in enumerate(H):
            inside = z["lo"] <= b["c"] <= z["hi"]
            if inside: probe = True; continue
            side = 1 if b["c"] > z["hi"] else -1
            if prev is not None:
                if side != prev:
                    z["brk"] += 1; z["last_b"] = b["e"]; z["last_b_i"] = i; z["last_b_dir"] = side; z["r_after"] = 0
                elif (probe or (b["l"] <= z["hi"] and b["h"] >= z["lo"])) and i > cool:
                    z["react"] += 1; z["last_r"] = b["e"]; z["last_r_i"] = i; cool = i + 6; z["sides"].append(side)
                    if z["last_b"] is not None: z["r_after"] += 1
            prev = side; probe = False
        z["role"] = "in zone" if z["lo"] <= price <= z["hi"] else "resistance" if z["lo"] > price else "support"
        cur = 1 if z["role"] == "support" else -1 if z["role"] == "resistance" else 0
        z["worn"] = z["brk"] >= 3
        z["retest"] = bool(z["last_b"] and z["last_b_dir"] == cur and z["r_after"] == 0)
        z["flipped"] = bool(z["last_b"] and z["last_b_dir"] == cur and z["r_after"] > 0)
        rec = NOW - 168 * 86400
        d1m = sum(2 if x[2] >= rec else 1 for x in z["m"] if x[1] == "D1")
        st = rstep(E.sym); r = round((z["lo"] + z["hi"]) / 2 / st) * st
        rn = any(z["lo"] - 0.1 * h4a <= k * st <= z["hi"] + 0.1 * h4a for k in range(int(z["lo"] / st) - 1, int(z["hi"] / st) + 2))
        recent = z.get("last_r_i") is not None and z["last_r_i"] >= len(H) - 20
        conf = any(z["lo"] - 0.1 * h4a <= v <= z["hi"] + 0.1 * h4a for v in extras if v is not None)
        z["score"] = min(z["react"], 5) + min(d1m, 6) + int(rn) + int(recent) + int(conf) - int(z["worn"])
    sc = sorted(z["score"] for z in M)
    def pct(q):
        if not sc: return 0
        x = (len(sc) - 1) * q; f = int(x); c = min(f + 1, len(sc) - 1); return sc[f] + (sc[c] - sc[f]) * (x - f)
    p75, med = pct(0.75), pct(0.5)
    for z in M:
        if len(M) >= 4: z["rank"] = "Strong" if z["score"] >= p75 and z["score"] >= 6 else "Weak" if z["score"] < med else "Medium"
        else: z["rank"] = "Strong" if z["score"] >= 8 else "Medium" if z["score"] >= 5 else "Weak"
    return M


# ------------------------------------------------------------------ section 6, daily reference levels
def day_levels(E, h1, h4, T):
    pd = E.prevday(NOW)
    if not pd: return None
    ds = pd["day"]; H1 = [b for b in h1 if b["t"] >= ds]; H4 = [b for b in h4 if b["t"] >= ds]
    out = dict(PDH=pd["h"], PDL=pd["l"], day=ds)
    for nm, L, sg in (("PDH", pd["h"], 1), ("PDL", pd["l"], -1)):
        beyond = [b for b in H1 if (b["h"] >= L + T if sg == 1 else b["l"] <= L - T)]
        acc_t = None
        for a, b in zip(H1, H1[1:]):
            if (a["c"] > L and b["c"] > L) if sg == 1 else (a["c"] < L and b["c"] < L): acc_t = b["e"]; break
        h4b = next((b for b in H4 if (b["c"] > L if sg == 1 else b["c"] < L)), None)
        if h4b and (acc_t is None or h4b["e"] < acc_t): acc_t = h4b["e"]
        st, when = "Untouched", None
        if acc_t:
            back = next((b for b in H4 if b["e"] > acc_t and (b["c"] <= L if sg == 1 else b["c"] >= L)), None)
            st, when = ("Failed acceptance", back["e"]) if back else ("Accepted", acc_t)
        elif beyond:
            last = H1[-1]
            st, when = (("Swept", last["e"]) if (last["c"] <= L if sg == 1 else last["c"] >= L) else ("Probing", beyond[0]["e"]))
        out[nm + "_st"] = st; out[nm + "_t"] = when
    return out


# ------------------------------------------------------------------ per symbol
def analyse(sym):
    bs = sym + A.CFG["broker_suffix"]
    C = {"M15": [], "H1": A.bars(bs, "H1", [1001, 401]), "H4": A.bars(bs, "H4", [1001, 401]), "D1": A.bars(bs, "D1", [2000, 1000, 500])}
    if not all(C[k] for k in ("H1", "H4", "D1")): return None, "no candles"
    q = A.api("GetQuote", symbol=bs); p = A.api("SymbolParams", symbol=bs)
    if not (isinstance(q, dict) and q.get("bid")) or not (isinstance(p, dict) and p.get("symbolInfo")): return None, "no quote / spec"
    E = eng.Engine(C, NOW, sym); h1, h4, d1, w1 = E.comp["H1"], E.comp["H4"], E.comp["D1"], E.comp["W1"]
    if NOW - h1[-1]["e"] > 3 * 3600: return None, "market closed"
    si = p["symbolInfo"]; point = si["points"]; spread = q["ask"] - q["bid"]; price = q["bid"]; T = E.sp_pts * point
    a1, a4, ad = eng.atr14(h1)[-1], eng.atr14(h4)[-1], eng.atr14(d1)[-1]
    tD, dHi, dLo = trend(fractals(d1[-400:], 2)); tH4, _, _ = trend(fractals(h4[-400:], 3)); tW, _, _ = trend(fractals(w1, 2))
    closes = [b["c"] for b in d1]; e50, e200 = ema(closes, 50), ema(closes, 200)
    # conviction (section 8): base from D1/H4 + D1 EMA 50/200, then the W1 adjustment (intermarket not available here)
    sideok = lambda e: e is not None and ((price > e) if tD == "bullish" else (price < e))
    if tD != "range" and tD == tH4 and sideok(e50) and sideok(e200): base = 2
    elif tD != "range" and (tD == tH4 or tH4 == "range") and (sideok(e50) or sideok(e200)): base = 1
    else: base = 0
    conv = base + (1 if tW == tD and tD != "range" else -1 if tW != "range" and tD != "range" and tW != tD else 0)
    conv = ["Low", "Medium", "High"][max(0, min(2, conv))]
    pw = E.prevper(NOW, "W1"); lv = day_levels(E, h1, h4, T)
    extras = [lv and lv["PDH"], lv and lv["PDL"], pw and pw["h"], pw and pw["l"], e200]
    Z = zones(E, price, d1, h4, ad, a4, extras)
    band = None
    if tD == "range" and dHi and dLo and dHi > dLo:
        W = dHi - dLo; pos = (price - dLo) / W * 100
        band = dict(lo=dLo, hi=dHi, pos=pos, name="lower edge band" if pos < 25 else "upper edge band" if pos > 75 else "range middle")
    R = dict(sym=sym, price=price, spread=spread, T=T, a1=a1, a4=a4, ad=ad, tD=tD, tH4=tH4, tW=tW, conv=conv, base=base, lv=lv, Z=Z, band=band,
             e50=e50, e200=e200, tick=si["tickSize"], tickv=si["tickValue"], h1=h1, h4=h4)
    R["setups"] = setups(R)
    try:                                                                       # for the bias table: ICT view and Liquidity Map structure
        R["ict"] = dict(bias=E.bias(NOW), lv=[z for z in E.levels_for(h1, len(h1) - 1) if z[0] != "SWING"])
        st_ = E.bias(NOW, detail=True)["st"]; pd_ = E.prevday(NOW)
        R["lm"] = dict(st=st_["H1"]["trend"], lt=st_["D1"]["trend"], pd=(pd_["h"], pd_["l"]) if pd_ else None)
    except Exception as e: print(sym, "bias-table views failed:", type(e).__name__)
    return R, "ok"


def zone_side(z):
    """How the zone has been acting: +1 support, -1 resistance, None unknown.
    The last reaction decides, unless a break came after it (then the zone has flipped to the break side)."""
    s = z["sides"][-1] if z["sides"] else None
    if z.get("last_b") and (z.get("last_r") is None or z["last_b"] > z["last_r"]): s = z["last_b_dir"]
    return s


def zone_block(R, entry, sg):
    """Section 8 S/R filters at the trigger. Returns (blocked_reason or None, risk %, zone note).
    A trigger inside a Strong / Medium zone is allowed when that zone has been acting FOR the trade
    (support for a buy, resistance for a sell); it is blocked when the zone has been acting against it."""
    risk = 1.0; note = None
    for z in R["Z"]:
        if z["rank"] in ("Strong", "Medium") and z["lo"] <= entry <= z["hi"]:
            if zone_side(z) == sg:
                note = "Trigger inside a %s %s zone %s – %s (score %d%s)" % (z["rank"], "support" if sg == 1 else "resistance", px(z["lo"]), px(z["hi"]), z["score"], ", worn" if z["worn"] else "")
                continue
            return "trigger inside a %s zone acting against the trade" % z["rank"], 0, None
        opp = (z["lo"] > entry) if sg == 1 else (z["hi"] < entry)
        if not opp: continue
        d = (z["lo"] - entry) if sg == 1 else (entry - z["hi"])
        if d <= 0.5 * R["a4"]:
            if z["rank"] == "Strong": return "within 0.5 H4 ATR of an opposing Strong zone", 0, None
            if z["rank"] == "Medium": risk = min(risk, 0.5)
    return None, risk, note


def setups(R):
    """Candidate limit plans: the newest unfilled H1 FVG in the allowed direction(s), through section 8."""
    out = []; h1 = R["h1"]; lv = R["lv"] or {}
    dirs = []
    if R["tD"] == "bullish": dirs.append((1, "with-trend"))
    elif R["tD"] == "bearish": dirs.append((-1, "with-trend"))
    elif R["band"]:
        if R["band"]["name"] == "lower edge band": dirs.append((1, "range edge (divergence)" if divergence(h1, 1) else "range edge"))
        elif R["band"]["name"] == "upper edge band": dirs.append((-1, "range edge (divergence)" if divergence(h1, -1) else "range edge"))
    if R["tD"] in ("bullish", "bearish"):
        sw = lv.get("PDL_st") in ("Swept", "Failed acceptance") if R["tD"] == "bearish" else lv.get("PDH_st") in ("Swept", "Failed acceptance")
        cs = 1 if R["tD"] == "bearish" else -1
        if sw: dirs.append((cs, "counter-trend (sweep)"))
        elif divergence(h1, cs): dirs.append((cs, "counter-trend (divergence)"))
    piv = fractals(h1[-400:], 3); H = h1[-400:]
    for sg, kind in dirs:
        g = [f for f in fvgs(h1, 12) if f["dir"] == sg]
        if not g: continue
        f = g[-1]; sp = R["spread"]
        entry = f["hi"] + sp if sg == 1 else f["lo"]
        if (R["price"] - f["hi"] if sg == 1 else f["lo"] - R["price"]) < -R["a1"]: continue          # price already well beyond the gap
        swing = [p for i, s, p in piv if s == ("L" if sg == 1 else "H") and ((p < f["lo"]) if sg == 1 else (p > f["hi"]))]
        anchor = (min(f["lo"], swing[-1]) if swing else f["lo"]) if sg == 1 else (max(f["hi"], swing[-1]) if swing else f["hi"])
        stop = anchor - sg * (0.25 * R["a1"] + sp)
        risk = (entry - stop) * sg
        if risk <= 0: continue
        if R["band"] and R["band"]["name"] == "range middle": continue
        blk, rp, znote = zone_block(R, entry, sg)
        if blk: continue
        if kind.startswith("counter") or "divergence" in kind: rp = min(rp, 0.5)
        tg = []
        for z in R["Z"]:
            if sg == 1 and z["lo"] > entry: tg.append(z["lo"])
            if sg == -1 and z["hi"] < entry: tg.append(z["hi"] + sp)
        for nm in ("PDH", "PDL"):
            L = lv.get(nm)
            if L is not None and lv.get(nm + "_st") in ("Untouched",) and (L - entry) * sg > 0: tg.append(L if sg == 1 else L + sp)
        tg = sorted(set(round(t, 8) for t in tg), key=lambda t: abs(t - entry))
        tg = [t for t in tg if abs(t - entry) >= 0.3 * risk][:3]
        if len(tg) < 2 or abs(tg[1] - entry) / risk < 1.5: continue                                   # minimum 1.5R at TP2
        if kind == "with-trend":
            # pullback depth: entry beyond 50% of the last H1 swing (discount for buys, premium for sells) -> alerted, TP1 only
            hh = h1[-300:]; pv = [(i2, p) for i2, t, p in fractals(hh, 3) if t == ("L" if sg == 1 else "H")]; deep = False
            if pv:
                i2, p0 = pv[-1]; ext = max(b["h"] for b in hh[i2:]) if sg == 1 else min(b["l"] for b in hh[i2:])
                e0 = entry - (sp if sg == 1 else 0); deep = (e0 <= (p0 + ext) / 2) if sg == 1 else (e0 >= (p0 + ext) / 2)
            if deep: kind = "with-trend pullback" if R["tW"] == R["tD"] else "with-trend pullback (W1 not aligned)"; tg = tg[:1]
        d = dt.datetime.fromtimestamp(NOW, UTC); exp = int((d.replace(hour=0, minute=0, second=0, microsecond=0) + dt.timedelta(days=1)).timestamp())
        out.append(dict(sg=sg, kind=kind, fvg=f, entry=entry, stop=stop, risk=risk, T=tg, rp=rp, exp=exp, zone=znote))
    return out


def lots(R, s, eq):
    ticks = s["risk"] / R["tick"]; v = eq * s["rp"] / 100 / (ticks * R["tickv"]) if ticks and R["tickv"] else 0
    return int(v * 100) / 100


V311_EVID = {"with-trend pullback": "Backtest 07 Dec 2026, 28 FX + gold ~16 months: 279 trades, PF 1.38 (W1 filter chosen on the same data)",
             "counter-trend (sweep)": "Backtest 07 Dec 2026, 28 FX + gold ~16 months: 316 trades, PF 1.22",
             "counter-trend (divergence)": "Backtest 07 Dec 2026, 28 FX + gold ~16 months: 292 trades, PF 1.09",
             "with-trend pullback (W1 not aligned)": "Backtest 07 Dec 2026, 28 FX + gold ~16 months: 512 trades, PF 1.12 — weekly trend against the trade",
             "range edge": "Backtest 07 Dec 2026, 28 FX + gold ~16 months: 413 trades, PF 1.06 (thin edge)",
             "range edge (divergence)": "Backtest 07 Dec 2026, 28 FX + gold ~16 months: 205 trades, PF 0.96 (no edge)",
             "with-trend": "Backtest 07 Dec 2026, 28 FX + gold ~16 months: 1,017 trades, PF 0.88"}
BAR = "━━━━━━━━━━━━━━━━"


def setup_text(R, s, eq):
    side = "BUY" if s["sg"] == 1 else "SELL"; f = s["fvg"]; lt = lots(R, s, eq)
    one = len(s["T"]) == 1; parts = [100] if one else [40, 35, 25][:len(s["T"])]
    if not one: parts[-1] += 100 - sum(parts)
    tps = " · ".join("TP%d %s (%.1fR) → close %d%%" % (i + 1, px(t), abs(t - s["entry"]) / s["risk"], w) for i, (t, w) in enumerate(zip(s["T"], parts)))
    pips = s["risk"] / (0.01 if R["sym"].endswith("JPY") else 0.1 if R["sym"] == "XAUUSD" else 1.0 if R["sym"] in ("BTCUSD", "USTEC") else 0.01 if R["sym"] == "USOIL" else 0.0001)
    danger = s["kind"] == "with-trend"                                           # shallow with-trend: negative backtest, sent on PcJ's request
    L = (["⭐ TOP SETUP — one of the strongest-tested groups (backtest PF about 1.3 or better)"] if s["kind"] == "with-trend pullback" else []) + (
        ["📐 PULL BACK SETUP (shallow)"] if danger else []) + [
        "%s %s %s — %s LIMIT at %s" % ("\U0001F7E2" if s["sg"] == 1 else "\U0001F534", side, R["sym"], side, px(s["entry"])), BAR,
        "ORDER: %s LIMIT at %s · cancel if not filled by %s WAT" % (side, px(s["entry"]), wat(s["exp"])),
        "STOP LOSS: %s (%.1f %s)" % (px(s["stop"]), pips, "points" if R["sym"] in ("BTCUSD", "USTEC") else "pips"),
        "TAKE PROFIT: " + tps + ("" if one else " · after TP1 move SL to entry"),
        "SIZE: %s at %.1f%% of $%s (paper)" % (("%.2f lots" % lt) if lt >= 0.01 else "below the minimum lot", s["rp"], format(int(eq), ",")), BAR,
        "Why: v3.11 %s · D1 %s · H4 %s · W1 %s · conviction %s" % ("pull back setup (shallow)" if danger else s["kind"], R["tD"], R["tH4"], R["tW"], R["conv"]),
        "Entry at the H1 %s FVG %s – %s" % ("bull" if s["sg"] == 1 else "bear", px(f["lo"]), px(f["hi"]))] + ([s["zone"]] if s.get("zone") else []) + [
        xcheck(R, s["sg"]),
        "Check the calendar first: the news / event rule is not automated.",
        V311_EVID.get(s["kind"], "Not sent normally (record only).") + " · paper only. Not financial advice."]
    return "\n".join(L)


def filled_text(R, r, eq):
    """10 Dec 2026: v3.11 sends no limit-order card; this full card goes out when the limit fills."""
    side = "BUY" if r["sg"] == 1 else "SELL"
    t = setup_text(R, dict(r, fvg=r["fvg"]), eq).split("\n")
    t = [("%s %s %s — FILLED at %s (%s WAT)" % ("\U0001F7E2" if r["sg"] == 1 else "\U0001F534", side, R["sym"], px(r["entry"]), r["filled_wat"]) if ln.startswith(("\U0001F7E2 ", "\U0001F534 ")) and " LIMIT at " in ln else
          "ORDER: %s at %s — the limit filled %s WAT; the trade is LIVE now (price %s)" % (side, px(r["entry"]), r["filled_wat"], px(R["price"])) if ln.startswith("ORDER: ") else ln) for ln in t]
    if r["status"] == "closed": t.insert(1, "⚠️ Already closed in the same hour (%s, %+.2fR) — no action." % (r.get("reason"), r.get("result_r") or 0))
    return "\U0001F7E3 v3.11 FILLED\n" + "\n".join(t)


def lm21_check(sym, sg):
    """Secondary engine (09 Dec 2026): what Liquidity Map v2.1 (second chat, lm_scan_v21.py) holds on this instrument in the last
    12 hours — its newest SIGNAL / armed / watch card and today's session-raid read, from liquidity-map/state/*.json. Context only."""
    import json as _j
    base = os.path.join(os.path.dirname(os.path.abspath(__file__)), "liquidity-map", "state"); out = []
    try:
        items = []
        for f in ("alerts.json", "cards.json"):
            try: items += [dict(x, _f=f) for x in _j.load(open(os.path.join(base, f))) if x.get("sym") == sym]
            except Exception: pass
        items = [x for x in items if (x.get("alerted") or x.get("t") or 0) >= NOW - 12 * 3600]
        if items:
            x = max(items, key=lambda x: x.get("alerted") or x.get("t") or 0)
            kind = "SIGNAL" if x["_f"] == "alerts.json" else x.get("kind", "card")
            same = x.get("sg") == sg
            out.append("LM v2.1: %s %s%s %s" % (kind, "BUY" if x.get("sg") == 1 else "SELL", (" setup %s" % x["setup"]) if x.get("setup") else "",
                                                "✅ agrees" if same else "⚠️ CONFLICT"))
        else:
            out.append("LM v2.1: no card on %s in the last 12 h" % sym)
        ss = _j.load(open(os.path.join(base, "sessions.json"))).get(sym, {})
        today = dt.datetime.fromtimestamp(NOW, dt.timezone.utc).strftime("%Y-%m-%d"); last = None
        for key, v in ss.items():
            for side, r in (v.get("raids") or {}).items():
                if r and r.get("stage"): last = (key.split("|")[0], side, r) if key.endswith(today) or last is None else last
        if last: out.append("session raid %s %s %s (%s)" % (last[0], last[1], last[2]["stage"], last[2].get("read", "")))
    except Exception:
        return "LM v2.1: unavailable this run"
    return " · ".join(out)


def xcheck(R, sg):
    """Cross-check line (09 Dec 2026): the ICT v2.4 engine bias and the Liquidity Map structure read (H1 / D1) for the same
    instrument, so a v3.11 card that disagrees says so. Context only, never a filter. (Liquidity Map v2.1 reinstated 10 Dec 2026.)"""
    try:
        b = R["ict"]["bias"]; dn = "bull" if sg == 1 else "bear"; lm = R.get("lm", {})
        ict = "ICT v2.4 bias %s %s" % (b["dir"] or "none", b["grade"]) + (" ✅" if b["dir"] == dn else " ⚠️ CONFLICT" if b["dir"] else "")
        lmv = "LM structure H1 %s · D1 %s" % (lm.get("st") or "none", lm.get("lt") or "none")
        return "Cross-check: " + ict + " · " + lmv + "\n" + lm21_check(R["sym"], sg)
    except Exception:
        return "Cross-check: unavailable this run"


# ------------------------------------------------------------------ paper trades
CONF_EVID = {"with-trend pullback": "Backtest 08 Dec 2026 (same setups): M15 confirmation 96 trades, PF 1.70 vs limit PF 1.19",
             "counter-trend (divergence)": "Backtest 08 Dec 2026 (same setups): M15 confirmation 132 trades, PF 1.41 vs limit PF 1.11"}


def confirm_scan(r, M, R):
    """M15 confirmation for a setup waiting at its FVG: price taps the entry level before expiry, then an M15 close beyond the last
    M15 fractal swing that formed against the trade (2/2). Entry = that close (+spread on buys); stop = the pullback extreme
    +/- (0.25 x H1 ATR + spread); targets = the setup's targets still >= 0.3R away (two or more: TP2 >= 1.5R).
    Returns ("wait", None) | ("dead", reason) | ("confirmed", dict)."""
    sg, entry, sp = r["sg"], r["entry"], R["spread"]
    M = [dict(b, e=b["t"] + 900) for b in M if b["t"] + 900 <= NOW]
    tap = next((j for j, b in enumerate(M) if b["t"] >= r["created"] - 900 and b["e"] <= r["exp"]
                and ((b["l"] <= entry - sp) if sg == 1 else (b["h"] >= entry))), None)
    if tap is None: return ("dead", "not tapped") if NOW >= r["exp"] else ("wait", None)
    k0 = max(2, tap - 16); ext = None
    for j in range(tap, len(M)):
        b = M[j]
        if b["e"] > r["exp"]: return ("dead", "no confirmation before expiry")
        if (sg == 1 and b["l"] <= r["stop"]) or (sg == -1 and b["h"] >= r["stop"]): return ("dead", "stop hit before confirmation")
        v = b["l"] if sg == 1 else b["h"]; ext = v if ext is None else (min(ext, v) if sg == 1 else max(ext, v))
        sw = None
        for q in range(j - 3, k0 + 1, -1):
            x = M[q]
            if sg == 1 and x["h"] > max(M[q - 1]["h"], M[q - 2]["h"]) and x["h"] >= max(M[q + 1]["h"], M[q + 2]["h"]): sw = x["h"]; break
            if sg == -1 and x["l"] < min(M[q - 1]["l"], M[q - 2]["l"]) and x["l"] <= min(M[q + 1]["l"], M[q + 2]["l"]): sw = x["l"]; break
        if j > tap and sw is not None and ((sg == 1 and b["c"] > sw) or (sg == -1 and b["c"] < sw)):
            if NOW - b["e"] > 45 * 60: return ("dead", "confirmed while the scanner was down")
            ce = b["c"] + (sp if sg == 1 else 0); cs = ext - sg * (0.25 * R["a1"] + sp); cr = (ce - cs) * sg
            if cr <= 0: return ("dead", "no room for a stop")
            tg = [t for t in r["T"] if (t - ce) * sg >= 0.3 * cr][:3]
            if not tg or (len(r["T"]) > 1 and (len(tg) < 2 or abs(tg[1] - ce) / cr < 1.5)): return ("dead", "targets too close after confirmation")
            return ("confirmed", dict(entry=ce, stop=cs, risk=cr, T=tg, filled=b["e"], conf_close=b["c"], swing=sw))
    return ("wait", None)


def confirm_text(R, r, eq):
    side = "BUY" if r["sg"] == 1 else "SELL"; one = len(r["T"]) == 1; parts = [100] if one else [40, 35, 25][:len(r["T"])]
    if not one: parts[-1] += 100 - sum(parts)
    tps = " · ".join("TP%d %s (%.1fR) → close %d%%" % (i + 1, px(t), abs(t - r["entry"]) / r["risk"], w) for i, (t, w) in enumerate(zip(r["T"], parts)))
    unit = 0.01 if R["sym"].endswith("JPY") else 0.1 if R["sym"] == "XAUUSD" else 1.0 if R["sym"] in ("BTCUSD", "USTEC") else 0.01 if R["sym"] == "USOIL" else 0.0001
    lt = lots(R, r, eq)
    L = (["⭐ TOP SETUP — one of the strongest-tested groups (backtest PF about 1.3 or better)"] if r["kind"] == "with-trend pullback" else []) + [
        "%s %s %s — %s NOW at market ≈ %s (M15 confirmed)" % ("\U0001F7E2" if r["sg"] == 1 else "\U0001F534", side, R["sym"], side, px(r["entry"])), BAR,
        "ORDER: %s at market now · skip if price is already past TP1" % side,
        "STOP LOSS: %s (%.1f %s)" % (px(r["stop"]), r["risk"] / unit, "points" if R["sym"] in ("BTCUSD", "USTEC") else "pips"),
        "TAKE PROFIT: " + tps + ("" if one else " · after TP1 move SL to entry"),
        "SIZE: %s at %.1f%% of $%s (paper)" % (("%.2f lots" % lt) if lt >= 0.01 else "below the minimum lot", r["rp"], format(int(eq), ",")), BAR,
        "Why: v3.11 %s · D1 %s · H4 %s · W1 %s · conviction %s" % (r["kind"], R["tD"], R["tH4"], R["tW"], R["conv"]),
        "SIGNAL: price tapped the H1 FVG at %s, then M15 closed %s the swing %s at %s WAT" % (px(r["tap_level"]), "above" if r["sg"] == 1 else "below", px(r["swing"]), wat(r["filled"], "%H:%M"))] + (
        [r["zone"]] if r.get("zone") else []) + [
        "Check the calendar first: the news / event rule is not automated.",
        CONF_EVID.get(r["kind"], "") + " · paper only. Not financial advice."]
    return "\n".join(L)


def watchlist_text(out, log, slot):
    """Twice-daily v3.11 watchlist: per instrument the trend stack, conviction, D1 range position, PDH / PDL status and the
    nearest Strong / Medium zone above and below price; then every setup still waiting (limit or M15 confirmation)."""
    L = ["\U0001F4CB v3.11 WATCHLIST — %s · %s WAT" % (slot, wat(NOW, "%a %d %b %H:%M")), BAR]
    rank = {"High": 0, "Medium": 1, "Low": 2}
    for R in sorted(out, key=lambda R: (rank.get(R["conv"], 3), R["sym"])):
        ar = {"bullish": "▲", "bearish": "▼"}.get
        stack = "D1 %s H4 %s W1 %s" % (ar(R["tD"], "↔"), ar(R["tH4"], "↔"), ar(R["tW"], "↔"))
        pos = R["band"]["pos"] if R["band"] else None
        band = "" if pos is None else " · above the D1 range" if pos > 100 else " · below the D1 range" if pos < 0 else " · %.0f%% of D1 range" % pos
        lv = R["lv"] or {}
        lvt = " · ".join("%s %s%s" % (nm, px(lv[nm]), (" " + lv[nm + "_st"].lower()) if lv.get(nm + "_st") and lv[nm + "_st"] not in ("Untouched", None) else "")
                         for nm in ("PDH", "PDL") if lv.get(nm))
        zs = [z for z in R["Z"] if z["rank"] in ("Strong", "Medium")]
        up = min((z for z in zs if z["lo"] > R["price"]), key=lambda z: z["lo"] - R["price"], default=None)
        dn = min((z for z in zs if z["hi"] < R["price"]), key=lambda z: R["price"] - z["hi"], default=None)
        zt = " · ".join(t for t in (("res %s–%s (%s)" % (px(up["lo"]), px(up["hi"]), up["rank"])) if up else "",
                                       ("sup %s–%s (%s)" % (px(dn["lo"]), px(dn["hi"]), dn["rank"])) if dn else "") if t)
        L.append("%s %s · %s · %s%s\n   %s%s" % ("\U0001F7E2" if R["tD"] == "bullish" else "\U0001F534" if R["tD"] == "bearish" else "⚪", R["sym"], stack, R["conv"], band,
                                                lvt, (" · " + zt) if zt else ""))
    wait = [r for r in log if r["status"] == "pending" and r.get("alerted", True) or r.get("awaiting") and r["status"] == "pending"]
    L += [BAR, "WAITING SETUPS (%d)" % len(wait)]
    for r in sorted(wait, key=lambda r: r["created"]):
        L.append("• %s %s %s · %s · %s · expires %s WAT" % ("BUY" if r["sg"] == 1 else "SELL", r["sym"], px(r.get("tap_level", r["entry"])), r["kind"],
                                                         "waiting for M15 confirmation" if r.get("awaiting") else "limit order", wat(r["exp"], "%a %H:%M")))
    if not wait: L.append("none")
    L.append("Context only — orders come as separate 🟢/🔴 SETUP alerts. Not financial advice.")
    return "\n".join(L)


def resolve(log, R):
    for r in log:
        if r["status"] != "pending" and r["status"] != "open": continue
        if r["sym"] != R["sym"] or r.get("awaiting"): continue
        sg = r["sg"]; h1 = R["h1"]
        if r["status"] == "pending":
            fill = next((b for b in h1 if b["t"] >= r["created"] and b["e"] <= min(NOW, r["exp"]) and ((b["l"] <= r["entry"] - R["spread"]) if sg == 1 else (b["h"] >= r["entry"]))), None)
            if not fill:
                if NOW >= r["exp"]: r["status"] = "expired"
                continue
            r["status"] = "open"; r["filled"] = fill["e"]; r["filled_wat"] = wat(fill["e"]); r["_new_fill"] = True
        stop = r["stop"]; left = 1.0; Rr = 0.0; tg = list(zip(r["T"], [0.40, 0.35, 0.25][:len(r["T"])])); last = None
        if tg: tg[-1] = (tg[-1][0], tg[-1][1] + 1 - sum(w for _, w in tg))
        cap = None
        if r["sym"] not in eng.CRYPTO:
            fc = dt.datetime.fromtimestamp(r["filled"], UTC); fc += dt.timedelta(days=(4 - fc.weekday()) % 7)
            cap = int(fc.replace(hour=21, minute=0, second=0, microsecond=0).timestamp())
        done = None
        for b in h1:
            if b["t"] < r["filled"] - 3600 or b["e"] > NOW: continue
            if cap and b["e"] > cap: break
            last = b
            if (sg == 1 and b["l"] <= stop) or (sg == -1 and b["h"] >= stop): Rr += left * (stop - r["entry"]) * sg / r["risk"]; left = 0; done = "stop"; break
            while tg and ((sg == 1 and b["h"] >= tg[0][0]) or (sg == -1 and b["l"] <= tg[0][0])):
                L, w = tg.pop(0); Rr += w * (L - r["entry"]) * sg / r["risk"]; left -= w; stop = r["entry"]
            if left <= 1e-9: done = "targets"; break
        if not done and cap and NOW >= cap + 900 and last: Rr += left * (last["c"] - r["entry"]) * sg / r["risk"]; left = 0; done = "Friday close"
        if done: r.update(status="closed", result_r=round(Rr, 2), reason=done, exit_wat=wat(last["e"]) if last else None)


def scorecard(log):
    d = dt.datetime.fromtimestamp(NOW, UTC); mon = d.replace(hour=0, minute=0, second=0, microsecond=0) - dt.timedelta(days=d.weekday())
    wk = [r for r in log if r["created"] >= mon.timestamp()]
    c = [r for r in wk if r["status"] == "closed"]; R = [r["result_r"] for r in c]
    allc = [r["result_r"] for r in log if r["status"] == "closed"]
    L = ["\U0001F4CA v3.11 · WEEKLY PAPER SCORECARD · week of %s" % mon.strftime("%d %b %Y"),
         "Setups alerted %d · filled %d · expired unfilled %d · closed %d" % (len(wk), sum(r["status"] in ("open", "closed") for r in wk), sum(r["status"] == "expired" for r in wk), len(c))]
    if R: L.append("This week: %d wins · %+.2fR · avg %+.2fR" % (sum(x > 0 for x in R), sum(R), sum(R) / len(R)))
    for lab, f in (("Sweep", lambda r: r["kind"] == "counter-trend (sweep)"), ("Divergence", lambda r: r["kind"] == "counter-trend (divergence)"),
                   ("Trend pullback (W1 aligned)", lambda r: r["kind"] == "with-trend pullback"),
                   ("Record only (not sent)", lambda r: not r.get("alerted", True))):
        x = [r["result_r"] for r in log if r["status"] == "closed" and f(r)]
        if x: L.append("%s, all weeks: %d closed · %+.2fR · avg %+.2fR" % (lab, len(x), sum(x), sum(x) / len(x)))
    if allc: L.append("All weeks: %d closed · %+.2fR · avg %+.2fR" % (len(allc), sum(allc), sum(allc) / len(allc)))
    for r in c[-8:]: L.append("  %s %s %s → %+.2fR (%s)" % (r["sym"], "BUY" if r["sg"] == 1 else "SELL", r["kind"], r["result_r"], r["reason"]))
    L.append("Paper results, v3.11 stand-in entry model. Not financial advice.")
    return "\n".join(L)


# ------------------------------------------------------------------ main
def main():
    if CFG.get("paused"):
        print("v3.11 paused (config.json v311.paused: true): nothing scanned or sent"); return
    try: st = json.load(open(STATE))
    except Exception: st = {}
    try: log = json.load(open(LOGP))
    except Exception: log = []
    sent = st.setdefault("sent", {}); bias = st.setdefault("bias", {})
    if not (A.KEY and A.UID): print("MT_API_KEY / MT_ACCOUNT_ID are not set"); sys.exit(1)
    fd, A.HDR = tempfile.mkstemp(); os.write(fd, ("x-api-key: " + A.KEY).encode()); os.close(fd); os.chmod(A.HDR, 0o600)
    eq = float(CFG.get("equity", 10000)); out = []; notes = []
    try:
        syms = [l.strip().upper() for l in open(os.path.join(HERE, CFG.get("symbols_file", "symbols.txt"))) if l.strip() and not l.startswith("#")]
        u = dt.datetime.fromtimestamp(NOW, UTC)
        if u.weekday() == 5 or (u.weekday() == 4 and u.hour >= 21) or (u.weekday() == 6 and u.hour < 22): syms = [s for s in syms if s in eng.CRYPTO]
        for s in syms:
            try: R, note = analyse(s)
            except Exception as e: R, note = None, "error " + type(e).__name__
            notes.append((s, note))
            if R: out.append(R)
    finally:
        os.remove(A.HDR)
    n = 0; nyd = dt.datetime.fromtimestamp(NOW, eng.NY); late_fri = nyd.weekday() == 4 and nyd.hour >= 12
    def push(key, text, sym=None):
        nonlocal n
        if key in sent: return False
        ok = NG.gate(st, key, text, sym, A.send, NOW) if sym else A.send(text)  # trade cards (fill / confirmation) held around high-impact news
        if ok: sent[key] = NOW; n += 1; return True
        return False
    try: NG.flush(st, A.send, NOW)
    except Exception as e: print("news flush failed:", type(e).__name__)
    push("v311|NOTE|level-best-pairs", "\U0001F7E1 v3.11 LEVEL — best-performing pairs (16-month backtest, 14 instruments)\n"
         "Rule: PDH / PDL ACCEPTED or FAILED ACCEPTANCE in the direction of the H4 trend.\n"
         "1. XAUUSD · +0.85 ATR avg follow-through at 24 h (114 cards; older/recent +1.02 / +0.68)\n"
         "2. GBPUSD · +0.75 ATR (104; +0.46 / +0.94; 60% reached +1 ATR before -1 ATR)\n"
         "3. USDCHF · +0.51 ATR (95; +0.11 / +0.85)\n"
         "4. EURUSD · +0.45 ATR (118; +0.44 / +0.46)\n"
         "5. NZDUSD · +0.43 ATR (102; +0.36 / +0.50)\n"
         "Weak or unstable: BTCUSD, AUDUSD, USDJPY, EURGBP, USDCAD, GBPJPY, EURAUD, USOIL, USTEC.\n"
         "LEVEL acceptance / rejection notifications are now OFF (PcJ, 14 Dec). Context only, not a trade signal.")
    for R in out:
        s = R["sym"]; lv = R["lv"]
        resolve(log, R)
        for r in log:
            if r.pop("_new_fill", False) and r["sym"] == s and r.get("alerted", True):
                if r.get("fvg"): push("v311|F|%s|%d" % (r["id"], r["filled"]), filled_text(R, r, eq), s); continue
                push("v311|F|%s|%d" % (r["id"], r["filled"]), "\U0001F7E3 v3.11 FILLED — %s %s at %s (%s)\nStop %s · targets %s\nPaper trade logged. %s" % (
                    "BUY" if r["sg"] == 1 else "SELL", s, px(r["entry"]), r["filled_wat"], px(r["stop"]), " / ".join(px(t) for t in r["T"]), EVID))
        if CFG.get("setup_alerts", True) and not (late_fri and s not in eng.CRYPTO):
            for x in R["setups"]:
                key = "v311|S|%s|%d|%d" % (s, x["fvg"]["t"], x["sg"])
                alert = x["kind"] in CFG.get("alert_kinds", ["counter-trend (sweep)"])
                ks = CFG.get("kind_symbols", {}).get(x["kind"])                    # 10 Dec 2026: each kind only on its backtest-positive instruments
                if ks is not None and s not in ks: alert = False
                conf = alert and x["kind"] in CFG.get("confirm_kinds", [])          # hybrid: these wait for M15 confirmation, no limit order
                if conf:
                    ok = key not in sent
                    if ok: sent[key] = NOW
                elif alert:                                                        # limit setups: the LIMIT card when placed (restored 14 Dec 2026, PcJ), FILLED card on fill
                    ok = key not in sent
                    if ok and CFG.get("limit_cards", True) and not (late_fri and s not in eng.CRYPTO):
                        if not push(key, setup_text(R, x, eq), s): sent[key] = NOW
                    elif ok: sent[key] = NOW
                else:
                    ok = key not in sent
                    if ok: sent[key] = NOW
                if ok:
                    log.append(dict(id=key, sym=s, sg=x["sg"], kind=x["kind"], entry=x["entry"], stop=x["stop"], risk=x["risk"], T=x["T"], rp=x["rp"],
                                    exp=x["exp"], created=NOW, status="pending", result_r=None, reason=None, alerted=alert and not conf, zone=x.get("zone"),
                                    fvg=dict(lo=x["fvg"]["lo"], hi=x["fvg"]["hi"], t=x["fvg"]["t"]),
                                    **(dict(awaiting=True, tap_level=x["entry"]) if conf else {})))
        # hybrid confirmation: check every setup waiting for its M15 confirmation
        wait = [r for r in log if r.get("awaiting") and r["sym"] == s and r["status"] == "pending"]
        if wait:
            M15 = A.bars(s + A.CFG["broker_suffix"], "M15", [400, 200])
            for r in wait:
                if not M15: break
                stt, info = confirm_scan(r, M15, R)
                if stt == "dead": r.update(status="expired", reason=info, awaiting=False)
                elif stt == "confirmed":
                    r.update(info, awaiting=False, status="open", filled_wat=wat(info["filled"]))
                    if not (late_fri and s not in eng.CRYPTO) and push("v311|C|%s" % r["id"], confirm_text(R, r, eq), s): r["alerted"] = True
                    else: r.update(status="expired", reason="confirmed but not sent (Friday cut-off or duplicate)")
        if CFG.get("level_alerts", True) and lv:
            for nm in ("PDH", "PDL"):
                stt = lv[nm + "_st"]
                # 14 Dec 2026 (PcJ): only acceptances and failed acceptances pointing WITH the H4 trend (backtest 16 months, 14 instruments:
                # with-H4 accepted +0.22 ATR at 24 h, failed acceptance +0.25; against-H4 cards -0.15; swept cards negative whatever the trend)
                want = (1 if nm == "PDH" else -1) * (1 if stt == "Accepted" else -1)
                h4ok = (R["tH4"] == "bullish" and want == 1) or (R["tH4"] == "bearish" and want == -1)
                if CFG.get("level_with_h4_only", True) and (stt == "Swept" or not h4ok): continue
                if CFG.get("level_symbols") and s not in CFG["level_symbols"]: continue          # 14 Dec 21:20: best-performing pairs only
                if stt in ("Swept", "Accepted", "Failed acceptance") and lv[nm + "_t"] and NOW - lv[nm + "_t"] <= 2 * 3600:
                    push("v311|L|%s|%d|%s|%s" % (s, lv["day"], nm, stt), "\U0001F7E1 v3.11 LEVEL — %s %s %s %s (as of %s WAT)\n✅ with H4 trend (%s) · leans %s · D1 %s · conviction %s\n%s\n%s" % (
                        s, nm, px(lv[nm]), stt.upper(), wat(lv[nm + "_t"], "%H:%M"), R["tH4"], "UP" if want == 1 else "DOWN", R["tD"], R["conv"],
                        "acceptance: continuation side" if stt == "Accepted" else "failed acceptance: back inside, reversal side",
                        "Context only, not a trade signal (backtest: about 52% follow-through)."))
        if CFG.get("break_alerts", True):
            for z in R["Z"]:
                if z["rank"] in ("Strong", "Medium") and z.get("last_b") and z["last_b"] == R["h4"][-1]["e"] and NOW - z["last_b"] <= 2 * 3600:
                    push("v311|B|%s|%s|%d" % (s, px(z["lo"]), z["last_b"]), "⚠️ v3.11 BREAK — %s H4 closed %s the %s zone %s – %s (score %d%s)\nBreakout plan needs a retest from the new side. D1 %s · conviction %s" % (
                        s, "above" if z["last_b_dir"] == 1 else "below", z["rank"], px(z["lo"]), px(z["hi"]), z["score"], ", worn" if z["worn"] else "", R["tD"], R["conv"]))
        b = "%s|%s" % (R["tD"], R["conv"])
        if CFG.get("bias_alerts", True) and bias.get(s) and bias[s] != b:
            push("v311|BIAS|%s|%d" % (s, NOW // 3600), "\U0001F504 v3.11 BIAS — %s D1 %s, conviction %s (was %s)\nH4 %s · W1 %s%s" % (
                s, R["tD"], R["conv"], bias[s].replace("|", ", "), R["tH4"], R["tW"],
                " · D1 range %s – %s, price %.0f%% (%s)" % (px(R["band"]["lo"]), px(R["band"]["hi"]), R["band"]["pos"], R["band"]["name"]) if R["band"] else ""))
        bias[s] = b
    # watchlists at 01:00 and 06:30 New York (07:00 and 12:30 WAT under EST), weekdays, once each
    mm = nyd.hour * 60 + nyd.minute
    for slot, m0 in (("pre-London", 60), ("pre-NY", 390)):
        k = "v311|WL|%s|%s" % (nyd.date(), slot)
        if CFG.get("watchlist", True) and nyd.weekday() < 5 and m0 <= mm < m0 + 45 and k not in sent and out:
            if A.send(watchlist_text(out, log, slot)): sent[k] = NOW
    # FXStreet-style bias table (ICT desk + v3.11 desk) 15 min before Asia and London, 30 min before NY AM
    import bias_table as BT
    slot = BT.due(nyd)
    rq = os.path.join(HERE, "bias_request.txt")                               # one-off: change this file's text and the next scan sends a table
    req = open(rq).read().strip() if os.path.exists(rq) else ""
    if req and "v311|BTREQ|" + req not in sent: slot = slot or "on request"; sent["v311|BTREQ|" + req] = NOW
    if slot and CFG.get("bias_table", True) and out:
        k = "v311|BT|%s|%s" % (nyd.date(), slot)
        if k not in sent:
            for R in out:                                                      # Liquidity Map desk: session highs / lows need M15 bars
                try:
                    m15 = A.bars(R["sym"] + A.CFG["broker_suffix"], "M15", [400, 200])
                    R.setdefault("lm", {})["sess"] = BT.session_levels(m15, NOW)
                except Exception as e: print(R["sym"], "session levels failed:", type(e).__name__)
            data = BT.rows({R["sym"]: R for R in out}, px); title = "BIAS TABLE · %s · %s WAT" % (slot, wat(NOW, "%a %d %b %Y, %H:%M"))
            path = os.path.join(tempfile.gettempdir(), "pcj_bias.png")
            ok = BT.render(data, title, path) and BT.send_photo(path, "🟪🟦 PcJ BIAS TABLE — %s · ICT desk + v3.11 desk · context only" % slot)
            if not ok: ok = A.send(BT.text_fallback(data, title))
            if ok: sent[k] = NOW; A.send(BT.aligned_text(data, title.replace("BIAS TABLE · ", "")))
    if nyd.weekday() == 5 and int(A.wat(NOW, "%H")) >= 7 and st.get("scorecard_day") != A.wat(NOW, "%Y-%m-%d"):
        if A.send(scorecard(log)): st["scorecard_day"] = A.wat(NOW, "%Y-%m-%d")
    st["sent"] = {k: v for k, v in sent.items() if v > NOW - 7 * 86400}
    # live chart snapshot (09 Dec 2026): read by the hourly sync that feeds the "v3.11 Live" page
    try:
        r6 = lambda v: None if v is None else float("%.6g" % v)
        live = st.get("live", {}).get("syms", {}) if st.get("live") else {}
        for R in out:
            s = R["sym"]; lv = R["lv"] or {}; b = R.get("ict", {}).get("bias", {})
            zs = sorted(R["Z"], key=lambda z: abs((z["lo"] + z["hi"]) / 2 - R["price"]))[:8]
            sts = [dict(kind=r["kind"], sg=r["sg"], entry=r6(r["entry"]), stop=r6(r["stop"]), T=[r6(t) for t in r["T"]], status=r["status"],
                        awaiting=bool(r.get("awaiting")), created=r["created"], exp=r.get("exp"), alerted=r.get("alerted", True),
                        result=r.get("result_r"))
                   for r in log if r["sym"] == s and (r["status"] in ("pending", "open") or r["created"] >= NOW - 86400)][-8:]
            live[s] = dict(sym=s, t=NOW, price=r6(R["price"]), tD=R["tD"], tH4=R["tH4"], tW=R["tW"], conv=R["conv"],
                           e50=r6(R["e50"]), e200=r6(R["e200"]), atr=r6(R["a1"]),
                           band=R["band"] and dict(lo=r6(R["band"]["lo"]), hi=r6(R["band"]["hi"]), pos=round(R["band"]["pos"]), name=R["band"]["name"]),
                           lv=dict(PDH=r6(lv.get("PDH")), PDL=r6(lv.get("PDL")), PDH_st=lv.get("PDH_st"), PDL_st=lv.get("PDL_st")),
                           ict=dict(dir=b.get("dir"), grade=b.get("grade")),
                           zones=[dict(lo=r6(z["lo"]), hi=r6(z["hi"]), role=z["role"], rank=z["rank"], score=z["score"], worn=z["worn"]) for z in zs],
                           h1=[[x["t"], r6(x["o"]), r6(x["h"]), r6(x["l"]), r6(x["c"])] for x in R["h1"][-72:]], setups=sts)
        st["live"] = dict(updated=NOW, syms=live)
    except Exception as e: print("live snapshot failed:", type(e).__name__, e)
    # health record for the live monitor in alert_scan.py (09 Dec 2026)
    errs = [x[0] for x in notes if str(x[1]).startswith("error")]
    day = A.wat(NOW, "%Y-%m-%d"); h = st.get("health", {})
    st["health"] = dict(last_run=NOW, symbols=len(notes), analysed=len(out), errors=errs, sent_last=n,
                        day=day, sent_today=(h.get("sent_today", 0) if h.get("day") == day else 0) + n,
                        runs_today=(h.get("runs_today", 0) if h.get("day") == day else 0) + 1)
    json.dump(st, open(STATE, "w"), indent=0, sort_keys=True); json.dump(log[-3000:], open(LOGP, "w"), indent=1)
    print("v3.11 scan %s WAT | %d symbols analysed | alerts %d | %s" % (A.wat(NOW, "%d %b %H:%M"), len(out), n, [x for x in notes if x[1] != "ok"]))


if __name__ == "__main__":
    main()
