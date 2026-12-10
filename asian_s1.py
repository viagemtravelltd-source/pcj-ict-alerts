"""PcJ Asian Session Intelligence v1.5 — S1 trade setup card (Section 10A) for one instrument.
S1 = Asian raid + 15m CHoCH, with the D1 bias, W1 agrees, raid inside a D1 / H4 array, stop raid extreme -/+ 0.15 H1 ATR,
2R, one target. Uses the ICT v2.4 engine (pcj_ict_engine.py) for structure, arrays and the M15 CHoCH, as 10A.4 asks.
Prints the card with the Asian-range context (Sections 7 and 10A.7); with --send it goes to PcJ's Telegram chat (TG_*).
Usage (needs MT_API_KEY / MT_ACCOUNT_ID): python3 asian_s1.py XAUUSD [--send] [--test]"""
import os, sys, tempfile, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import alert_scan as A
eng = A.eng; NOW = A.NOW; px = A.px
WAT = dt.timezone(dt.timedelta(hours=1))
SYM = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else "XAUUSD"
SEND, TEST = "--send" in sys.argv, "--test" in sys.argv
STATUS = {"XAUUSD": ("PROVISIONAL", "in-sample grade A, 109 tr, +0.29R · max 0.5%", 0.5),
          "GBPJPY": ("DO NOT TRADE", "grade C, 117 tr, −0.21R · no risk", 0.0),
          "BTCUSD": ("PROVISIONAL", "12 months: 111 tr, PF 1.41, both halves positive · max 0.5%", 0.5)}
w = lambda t, f="%I:%M %p": dt.datetime.fromtimestamp(t, WAT).strftime(f).lstrip("0")
wd = lambda t: dt.datetime.fromtimestamp(t, WAT).strftime("%I:%M %p WAT, %a %d %b %Y").lstrip("0")


def main():
    fd, A.HDR = tempfile.mkstemp(); os.write(fd, ("x-api-key: " + A.KEY).encode()); os.close(fd); os.chmod(A.HDR, 0o600)
    try:
        bs = SYM + A.CFG["broker_suffix"]
        C = {tf: A.bars(bs, tf, [2000, 1000, 500] if tf == "D1" else [1001, 401]) for tf in ("M15", "H1", "H4", "D1")}
        q = A.api("GetQuote", symbol=bs); p = A.api("SymbolParams", symbol=bs)
    finally:
        os.remove(A.HDR)
    if not all(C.values()) or "bid" not in q: return "Live feed unavailable (MetaTrader API) — S1 not computed. NO TRADE."
    return build(eng.Engine(C, NOW, SYM), SYM, NOW, q, p)[0]


def build(E, SYM, NOW, q, p=None):
    """The S1 card (text) and a summary dict for the Live page, from an engine already built on SYM's candles."""
    p = p or {}; si, sgp = p.get("symbolInfo", {}), p.get("symbolGroup", {}); info = {}
    M15, H1, D1 = E.comp["M15"], E.comp["H1"], E.comp["D1"]
    bid, ask = q["bid"], q["ask"]; price = (bid + ask) / 2
    x = E.bias(NOW); d = x["dir"]; sg = 1 if d == "bull" else -1 if d == "bear" else 0
    st_name, st_txt, risk = STATUS.get(SYM, ("WATCH PLAN", "not tested on this instrument · card only, no risk", 0.0))
    nm = {"bull": "bull", "bear": "bear", None: "none"}

    # ---- Asian range (AR, 8 PM – 12 AM New York = 2:00 – 6:00 AM WAT in winter) and context
    a = E.asia_at(NOW); ctx = []
    if a:
        seg = [b for b in M15 if a["start"] <= b["t"] < a["end"]]
        ar_o, ar_c = seg[0]["o"], seg[-1]["c"]; size = a["h"] - a["l"]; mid = (a["h"] + a["l"]) / 2
        days = [b for b in D1 if b["e"] <= NOW][-20:]; adr = sum(b["h"] - b["l"] for b in days) / len(days)
        pc = size / adr * 100; cls = "Tight" if pc < 25 else "Normal" if pc < 45 else "Wide" if pc < 70 else "Expanded"
        drift = "up" if ar_c > ar_o else "down"; third = (ar_c - a["l"]) / size if size else 0.5
        after = [b for b in M15 if b["t"] >= a["end"] and b["e"] <= NOW]
        hi_t = next((b["e"] for b in after if b["h"] > a["h"]), None); lo_t = next((b["e"] for b in after if b["l"] < a["l"]), None)
        info["ar"] = dict(hi=a["h"], lo=a["l"], mid=mid, size=size, pct=round(pc), cls=cls, drift=drift, adr=adr, t0=a["start"], t1=a["end"],
                          third="upper" if third > 2 / 3 else "lower" if third < 1 / 3 else "middle", hi_t=hi_t, lo_t=lo_t,
                          drift_vs_bias=("with" if (drift == "up") == (d == "bull") else "against") if d else None)
        raided = ", ".join(s for s in (hi_t and "AR high taken %s WAT" % w(hi_t), lo_t and "AR low taken %s WAT" % w(lo_t)) if s) or "neither side taken yet"
        ctx = ["Asian range %s – %s (%s, %.0f%% of ADR20 %.2f) · drift %s, closed in the %s third · AR mid %s" % (
                   px(a["l"]), px(a["h"]), cls, pc, adr, drift, "upper" if third > 2 / 3 else "lower" if third < 1 / 3 else "middle", px(mid)),
               "Since Asia: " + raided]
    else:
        mid = None

    # ---- S1 state machine (10A.5)
    L = []; state = None
    if not d:
        state = "NO DIRECTION"; L.append("D1, H4 and W1 have no trend — no S1 trade.")
    elif x["w1"] != d:
        state = "FILTER FAIL"; L.append("W1 is %s, against the %s direction — no S1 on this side until W1 agrees." % (nm[x["w1"]], "LONG" if sg == 1 else "SHORT"))
    if state is None:
        arr = [z for z in x["arr"] if z[0] == d]
        inarr = lambda lo, hi: next((z for z in arr if lo <= z[2] and hi >= z[1]), None)
        sig = E.setup_signals()
        for j, g in sorted(sig.items(), reverse=True):
            b = M15[j]
            if g["side"] != sg or b["e"] < NOW - 24 * 3600: continue
            xb = E.bias(b["e"])
            if xb["dir"] != d or xb["w1"] != d or not any(z[0] == d and g["rl"] <= z[2] and g["rh"] >= z[1] for z in xb["arr"]): continue
            tgt = g["entry"] + 2 * (g["entry"] - g["stop"]); status = "open"
            for y in M15[j + 1:]:
                if (sg == 1 and y["l"] <= g["stop"]) or (sg == -1 and y["h"] >= g["stop"]): status = "stopped out %s WAT" % w(y["e"]); break
                if (sg == 1 and y["h"] >= tgt) or (sg == -1 and y["l"] <= tgt): status = "target hit %s WAT" % w(y["e"]); break
            state = "TRIGGERED"; ent, stp = g["entry"], g["stop"]
            L += ["Raid      : %s %s swept, H1 closed back · 15m CHoCH closed %s WAT" % (eng.LVN[g["kind"]], px(g["level"]), w(b["e"])),
                  "Entry     : %s (M15 close)" % px(ent), "Stop      : %s (raid extreme %s 0.15 × H1 ATR14)" % (px(stp), "−" if sg == 1 else "+"),
                  "Target    : %s (2R)%s" % (px(tgt), (" · AR mid %s is inside 2R (context)" % px(mid)) if mid and (mid - ent) * sg > 0 and (tgt - mid) * sg > 0 else ""),
                  "Status    : " + status]
            break
    if state is None:
        for k in range(len(H1) - 1, max(30, len(H1) - 24), -1):
            b = H1[k]
            if b["e"] + 40 * 900 <= NOW or E.atr_h1[k] is None: continue
            best = None
            for kind, side, Lv in E.levels_for(H1, k):
                if (sg == 1 and side == "SSL" and b["l"] < Lv < b["c"]) or (sg == -1 and side == "BSL" and b["h"] > Lv > b["c"]):
                    if best is None or eng.PRI[kind] < eng.PRI[best[0]]: best = (kind, Lv)
            if not best or any((y["c"] < best[1]) if sg == 1 else (y["c"] > best[1]) for y in H1[k + 1:]): continue
            z = inarr(b["l"], b["h"])
            if not z: L.append("Raid of %s %s at %s WAT was NOT inside a D1 / H4 array — filter fail for that raid." % (eng.LVN[best[0]], px(best[1]), w(b["e"]))); continue
            seg = [y for y in M15 if y["t"] >= b["t"] and y["e"] <= NOW]; ext = min(y["l"] for y in seg) if sg == 1 else max(y["h"] for y in seg)
            exp = min(b["e"] + 40 * 900, int(dt.datetime.fromtimestamp(b["e"], WAT).replace(hour=18, minute=0, second=0).timestamp()))
            if exp <= NOW:
                state = "VOID / EXPIRED"; L.append("Raid of %s %s at %s WAT expired at %s with no 15m CHoCH. Never carried forward." % (eng.LVN[best[0]], px(best[1]), w(b["e"]), wd(exp))); break
            state = "RAID SEEN — WAITING FOR CHoCH"
            L += ["Raid      : %s %s swept, H1 closed back %s WAT" % (eng.LVN[best[0]], px(best[1]), w(b["e"])),
                  "In array  : %s array %s – %s ✓" % ("bullish" if sg == 1 else "bearish", px(z[1]), px(z[2])),
                  "Trigger   : a %s 15m CHoCH close" % ("bullish" if sg == 1 else "bearish"),
                  "Prov. stop: %s" % px(ext - sg * 0.15 * E.atr_h1[k]),
                  "Invalid if: H1 close %s %s before entry" % ("below" if sg == 1 else "above", px(best[1])),
                  "Expires   : " + wd(exp)]
            break
    if state is None:
        state = "WAITING FOR RAID"; atr = E.atr_h1[-1]
        lv = sorted({(k_, round(Lv, 8)) for k_, s_, Lv in E.levels_for(H1, len(H1) - 1) if s_ == ("SSL" if sg == 1 else "BSL") and (price - Lv) * sg > 0},
                    key=lambda z: abs(price - z[1]))[:5]
        L.append("Raid levels on the %s side, nearest first (illustration only — the real entry is the 15m CHoCH close):" % ("sell" if sg == 1 else "buy"))
        for k_, Lv in lv:
            z = inarr(Lv - 1e-9, Lv + 1e-9); st_ = Lv - sg * 0.4 * atr
            L.append("  %-16s %s · %s · e %s / sl %s / 2R %s" % (eng.LVN[k_], px(Lv), ("in %s array %s–%s" % (d, px(z[1]), px(z[2]))) if z else "not in an array",
                                                               px(Lv), px(st_), px(Lv + 2 * (Lv - st_))))

    hdr = ("🧪 TEST · " if TEST else "") + "━━━ PcJ ASIAN SESSION · S1 TRADE SETUP ━━━"
    card = [hdr,
            "Instrument : %s   Setup : S1 Asian Raid + 15m CHoCH (2R)" % SYM,
            "Status     : %s (%s)" % (st_name, st_txt),
            "State      : " + state,
            "Direction  : %s  (D1 %s · H4 %s · W1 %s%s)" % ({1: "LONG", -1: "SHORT", 0: "NONE"}[sg], nm[x["dir"]], nm[x["h4"]], nm[x["w1"]], " ✓" if d and x["w1"] == d else " ✗"),
            "Price      : %s / %s (Exness MT5) · %s WAT" % (px(bid), px(ask), w(NOW, "%a %d %b %I:%M %p"))] + L + ctx
    if state == "TRIGGERED" and risk:
        tv, ts, vs = si.get("tickValue"), si.get("tickSize"), (sgp.get("volumeStep") or 100) / 10000
        if tv and ts:
            lots = int(100 * risk / 100 / (abs(ent - stp) * tv / ts) / vs) * vs
            card.append("Risk       : %.1f%% · %.2f lots per $10,000 (scale to your balance)" % (risk, lots))
    card += ["Window     : S1 entries 6:00 AM – 6:00 PM WAT · news embargo ±30 min on high-impact releases (not checked in this test run)",
             "Not to do  : No entry before the CHoCH closes. No add-ons. No scale-out.",
             "━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━",
             "Asian Session Intelligence v1.5 · S1 from ICT v2.4 engine · analysis only, not financial advice."]
    info.update(state=state, status=st_name, status_txt=st_txt, dir={1: "LONG", -1: "SHORT", 0: "NONE"}[sg], w1=x["w1"], d1=x["dir"], h4=x["h4"],
                lines=L[:8], sym=SYM, t=NOW, price=(bid + ask) / 2)
    return "\n".join(card), info


if __name__ == "__main__":
    text = main(); print(text)
    if SEND:
        A.CFG["whatsapp"] = False
        print("sent:", A.send(text))
