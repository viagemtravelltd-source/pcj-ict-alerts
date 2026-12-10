"""Confluence-zone heads-up (information only, PcJ's chat, focus list) — added 08 Dec 2026 after the AUDNZD 13:00 WAT case.

Sent when price trades into a zone where >= 3 levels sit within 0.3 x H1 ATR of each other — PDH/PDL, PWH/PWL, PMH/PML, the monthly
and weekly opens, the latest Asia / London / NY AM / NY PM highs and lows — on the retest side for the D1 trend (above price in a D1
downtrend, below it in an uptrend), overlapping an unfilled H1 FVG in the trade direction (last 48 h).
Backtest of the same zone as an automatic trade (M15 CHoCH confirmation, target = next untaken liquidity >= 2R; 29 instruments, ~487
days, 1,227 zones): PF 0.91, 30% won; confirmed within 2 h of the touch PF 1.02. So this is a heads-up to judge, never an order."""
import bisect, datetime as dt


def find(E, meta, now, SS):
    from pcj_ict_engine import structure
    M = [b for b in E.comp["M15"] if b["e"] <= now]; H1 = [b for b in E.comp["H1"] if b["e"] <= now]
    D1 = [b for b in E.comp["D1"] if b["e"] <= now]
    if len(M) < 100 or len(H1) < 60 or len(D1) < 25: return None
    a = E.atr_h1[len(H1) - 1]
    tr = (structure(D1)[0] or [None])[-1]; sg = 1 if tr == "bull" else -1 if tr == "bear" else 0
    if not a or not sg: return None
    last = M[-1]
    if now - last["e"] > 30 * 60: return None
    px = last["c"]; lv = []
    for nm, x in (("PDH/PDL", E.prevday(now)), ("PWH/PWL", E.prevper(now, "W1")), ("PMH/PML", E.prevper(now, "MN"))):
        if x: lv += [(nm.split("/")[0], x["h"]), (nm.split("/")[1], x["l"])]
    du = dt.datetime.fromtimestamp(now, dt.timezone.utc)
    mo = next((b["o"] for b in D1[-25:] if dt.datetime.fromtimestamp(b["t"], dt.timezone.utc).month == du.month), None)
    if mo: lv.append(("Month open", mo))
    wo = next((b["o"] for b in D1[-7:] if dt.datetime.fromtimestamp(b["t"], dt.timezone.utc).isocalendar()[1] == du.isocalendar()[1]), None)
    if wo: lv.append(("Week open", wo))
    for key, side, L, S in SS.Book(M, now).levels(now): lv.append((SS.LEVEL[key][0 if side == 1 else 1], L))
    # retest side: levels the last M15 bar traded into, on the side opposite the D1 trend
    touched = [(n, L) for n, L in lv if last["l"] - 0.1 * a <= L <= last["h"] + 0.1 * a and ((L >= px) if sg == -1 else (L <= px))]
    best = None
    for n0, L0 in touched:
        cl = [(n, L) for n, L in lv if abs(L - L0) <= 0.3 * a and ((L >= px - 0.3 * a) if sg == -1 else (L <= px + 0.3 * a))]
        if len(cl) >= 3 and (not best or len(cl) > len(best)): best = cl
    if not best: return None
    zlo, zhi = min(L for _, L in best), max(L for _, L in best)
    Hs = H1[-50:]; fv = None
    for j in range(len(Hs) - 2):
        A, C = Hs[j], Hs[j + 2]
        if sg == -1 and C["h"] < A["l"]: lo, hi = C["h"], A["l"]
        elif sg == 1 and C["l"] > A["h"]: lo, hi = A["h"], C["l"]
        else: continue
        filled = any((b["h"] >= hi) if sg == -1 else (b["l"] <= lo) for b in H1[H1.index(C) + 1:]) if C in H1 else False
        if not filled and lo <= zhi + 0.3 * a and hi >= zlo - 0.3 * a: fv = (lo, hi)
    if not fv: return None
    # confirmation level: last M15 fractal swing against the retest (swing low for sells)
    sw = None
    for q in range(len(M) - 3, max(2, len(M) - 40), -1):
        x = M[q]
        if sg == -1 and x["l"] < min(M[q - 1]["l"], M[q - 2]["l"]) and x["l"] <= min(M[q + 1]["l"], M[q + 2]["l"]): sw = x["l"]; break
        if sg == 1 and x["h"] > max(M[q - 1]["h"], M[q - 2]["h"]) and x["h"] >= max(M[q + 1]["h"], M[q + 2]["h"]): sw = x["h"]; break
    from zoneinfo import ZoneInfo
    ny = dt.datetime.fromtimestamp(now, ZoneInfo("America/New_York"))
    d0 = int(dt.datetime(ny.year, ny.month, ny.day, tzinfo=ny.tzinfo).timestamp()) - 4 * 3600
    seg = [b for b in M if b["t"] >= d0]
    untaken = sorted([(n, L) for n, L in lv if ((L < px) if sg == -1 else (L > px)) and
                      (((min(b["l"] for b in seg) > L) if sg == -1 else (max(b["h"] for b in seg) < L)) if seg else True)], key=lambda x: abs(x[1] - px))[:3]
    return dict(sg=sg, zlo=zlo, zhi=zhi, names=[n for n, _ in best], fv=fv, sw=sw, a=a, untaken=untaken, px=px, t=last["e"])


def text(sym, z, dg, wat):
    f = lambda x: f"{x:.{dg}f}"; side = "SELL" if z["sg"] == -1 else "BUY"
    inv = z["zhi"] + 0.5 * z["a"] if z["sg"] == -1 else z["zlo"] - 0.5 * z["a"]
    L = ["🔶 CONFLUENCE ZONE — %s · information only, NO ORDER" % sym, "━━━━━━━━━━━━━━━━",
         "Price is testing %s – %s: %s" % (f(z["zlo"]), f(z["zhi"]), " · ".join(dict.fromkeys(z["names"]))),
         "+ unfilled H1 %s FVG %s – %s · D1 %s → watch for a possible %s" % ("bear" if z["sg"] == -1 else "bull", f(z["fv"][0]), f(z["fv"][1]),
                                                                          "bearish" if z["sg"] == -1 else "bullish", side),
         "Confirmation to look for: M15 close %s %s (CHoCH) within ~2 h" % ("below" if z["sg"] == -1 else "above", f(z["sw"]) if z["sw"] else "the last M15 swing"),
         "Invalid on an H1 close %s %s" % ("above" if z["sg"] == -1 else "below", f(inv))]
    if z["untaken"]: L.append("Next untaken liquidity: " + " · ".join("%s %s" % (n, f(Lv)) for n, Lv in z["untaken"]))
    L.append("Backtest of this zone as an automatic trade: PF 0.91 (1,227 zones, 30% won); confirmed within 2 h PF 1.02. Your judgement — not a signal. Not financial advice.")
    return "\n".join(L)
