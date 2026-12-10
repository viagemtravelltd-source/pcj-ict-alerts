"""Procedure v3.11 setup backtest (10 Dec 2026): replays the live v3.11 code (analyse -> setups) at every H1 close on stored candles,
then scores each new setup two ways: LIMIT (fill at the FVG entry before expiry) and CONFIRM (tap of the entry, then an M15 close
beyond the last M15 swing against the trade = market entry; stop = pullback extreme +/- (0.25 H1 ATR + spread); targets still
>= 0.3R, TP2 >= 1.5R). Management as live: TP 40 / 35 / 25 (one target = 100 %), stop to entry after TP1, FX closed at the Friday
close. Usage: v311_bt.py SYMBOL DATA_DIR > rows.json"""
import bisect, datetime as dt, importlib.util, json, os, sys
ARGS = list(sys.argv)
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__))); sys.path.insert(0, HERE)
os.environ["TG_BOT_TOKEN"] = ""; os.environ["TG_CHAT_ID"] = ""
sp = importlib.util.spec_from_file_location("V", os.path.join(HERE, "v311_scan.py")); V = importlib.util.module_from_spec(sp); sp.loader.exec_module(V)
eng = V.eng
SYM = ARGS[1]; d = os.path.join(ARGS[2], SYM)
m = json.load(open(d + "/meta.json")); C = json.load(open(d + "/candles.json"))
E = eng.Engine(C, m["pull_unix"], SYM)
H1, H4, D1, W1, M = E.comp["H1"], E.comp["H4"], E.comp["D1"], E.comp["W1"], E.comp["M15"]
e1, e4, ed, ew, em = (E.ends[k] for k in ("H1", "H4", "D1", "W1", "M15"))
point = m["spec"]["point"]; spread = E.sp_pts * point; T = spread
A1 = eng.atr14(H1); A4 = eng.atr14(H4); AD = eng.atr14(D1)
CRYPTO = SYM in eng.CRYPTO


def R_at(t):
    i1, i4, i_d, iw = (bisect.bisect_right(x, t) for x in (e1, e4, ed, ew))
    h1, h4, d1, w1 = H1[max(0, i1 - 1001):i1], H4[max(0, i4 - 1001):i4], D1[max(0, i_d - 2000):i_d], W1[:iw]
    if len(h1) < 300 or len(d1) < 60 or len(h4) < 100: return None
    V.NOW = t; price = h1[-1]["c"]
    a1, a4, ad = A1[i1 - 1], A4[i4 - 1], AD[i_d - 1]
    if not (a1 and a4 and ad): return None
    tD, dHi, dLo = V.trend(V.fractals(d1[-400:], 2)); tH4, _, _ = V.trend(V.fractals(h4[-400:], 3)); tW, _, _ = V.trend(V.fractals(w1, 2))
    closes = [b["c"] for b in d1]; e50, e200 = V.ema(closes, 50), V.ema(closes, 200)
    sideok = lambda e: e is not None and ((price > e) if tD == "bullish" else (price < e))
    if tD != "range" and tD == tH4 and sideok(e50) and sideok(e200): base = 2
    elif tD != "range" and (tD == tH4 or tH4 == "range") and (sideok(e50) or sideok(e200)): base = 1
    else: base = 0
    conv = base + (1 if tW == tD and tD != "range" else -1 if tW != "range" and tD != "range" and tW != tD else 0)
    pw = E.prevper(t, "W1"); lv = V.day_levels(E, h1, h4, T)
    Z = V.zones(E, price, d1, h4, ad, a4, [lv and lv["PDH"], lv and lv["PDL"], pw and pw["h"], pw and pw["l"], e200])
    band = None
    if tD == "range" and dHi and dLo and dHi > dLo:
        pos = (price - dLo) / (dHi - dLo) * 100
        band = dict(lo=dLo, hi=dHi, pos=pos, name="lower edge band" if pos < 25 else "upper edge band" if pos > 75 else "range middle")
    return dict(sym=SYM, price=price, spread=spread, T=T, a1=a1, a4=a4, ad=ad, tD=tD, tH4=tH4, tW=tW, conv=["Low", "Medium", "High"][max(0, min(2, conv))],
                base=base, lv=lv, Z=Z, band=band, e50=e50, e200=e200, h1=h1, h4=h4)


def cap_of(t):
    if CRYPTO: return None
    fc = dt.datetime.fromtimestamp(t, dt.timezone.utc); fc += dt.timedelta(days=(4 - fc.weekday()) % 7)
    c = int(fc.replace(hour=21, minute=0, second=0, microsecond=0).timestamp())
    return c if c >= t else c + 7 * 86400


def manage(j0, sg, entry, stop, risk, tg, t_in):
    """Live resolve() rules on M15 from bar j0 (inclusive): stop first in a bar; TPs 40/35/25; stop to entry after TP1; Friday close."""
    w = [0.40, 0.35, 0.25][:len(tg)]
    if w: w[-1] += 1 - sum(w)
    tg = list(zip(tg, w)); left = 1.0; R = 0.0; cap = cap_of(t_in); last = None
    for b in M[j0:]:
        if cap and b["e"] > cap: break
        if b["e"] > t_in + 10 * 86400: break
        last = b
        if (sg == 1 and b["l"] <= stop) or (sg == -1 and b["h"] >= stop): return R + left * (stop - entry) * sg / risk
        while tg and ((sg == 1 and b["h"] >= tg[0][0]) or (sg == -1 and b["l"] <= tg[0][0])):
            L, wt = tg.pop(0); R += wt * (L - entry) * sg / risk; left -= wt; stop = entry
        if left <= 1e-9: return R
    return R + (left * (last["c"] - entry) * sg / risk if last else 0)


def limit_trade(x, t0, R):
    sg, entry = x["sg"], x["entry"]; j = bisect.bisect_right(em, t0)
    for k in range(j, len(M)):
        b = M[k]
        if b["e"] > x["exp"]: return None
        if (b["l"] <= entry - spread) if sg == 1 else (b["h"] >= entry): return manage(k, sg, entry, x["stop"], x["risk"], x["T"], b["e"])
    return None


def confirm_trade(x, t0, R):
    sg, entry = x["sg"], x["entry"]; j = bisect.bisect_right(em, t0)
    tap = next((k for k in range(j, len(M)) if M[k]["e"] <= x["exp"] and ((M[k]["l"] <= entry - spread) if sg == 1 else (M[k]["h"] >= entry))), None)
    if tap is None or M[tap]["e"] > x["exp"]: return None
    k0 = max(2, tap - 16); ext = None
    for k in range(tap, len(M) - 2):
        b = M[k]
        if b["e"] > x["exp"]: return None
        if (sg == 1 and b["l"] <= x["stop"]) or (sg == -1 and b["h"] >= x["stop"]): return None
        v = b["l"] if sg == 1 else b["h"]; ext = v if ext is None else (min(ext, v) if sg == 1 else max(ext, v))
        sw = None
        for q in range(k - 3, k0 + 1, -1):
            y = M[q]
            if sg == 1 and y["h"] > max(M[q - 1]["h"], M[q - 2]["h"]) and y["h"] >= max(M[q + 1]["h"], M[q + 2]["h"]): sw = y["h"]; break
            if sg == -1 and y["l"] < min(M[q - 1]["l"], M[q - 2]["l"]) and y["l"] <= min(M[q + 1]["l"], M[q + 2]["l"]): sw = y["l"]; break
        if k > tap and sw is not None and ((sg == 1 and b["c"] > sw) or (sg == -1 and b["c"] < sw)):
            ce = b["c"] + (spread if sg == 1 else 0); cs = ext - sg * (0.25 * R["a1"] + spread); cr = (ce - cs) * sg
            if cr <= 0: return None
            tg = [t for t in x["T"] if (t - ce) * sg >= 0.3 * cr][:3]
            if not tg or (len(x["T"]) > 1 and (len(tg) < 2 or abs(tg[1] - ce) / cr < 1.5)): return None
            return manage(k + 1, sg, ce, cs, cr, tg, b["e"])
    return None


seen = set(); rows = []; start = H1[0]["t"] + 120 * 86400
for i in range(len(H1)):
    t = H1[i]["e"]
    if H1[i]["t"] < start: continue
    try: R = R_at(t)
    except Exception: continue
    if not R: continue
    try: S = V.setups(R)
    except Exception: continue
    for x in S:
        key = (x["fvg"]["t"], x["sg"])
        if key in seen: continue
        seen.add(key)
        rows.append(dict(t=t, kind=x["kind"], sg=x["sg"], conv=R["conv"], limit=limit_trade(x, t, R), confirm=confirm_trade(x, t, R)))
print(json.dumps(dict(sym=SYM, rows=rows)))
