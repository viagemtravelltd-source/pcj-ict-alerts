#!/usr/bin/env python3
"""PcJ Trading Intelligence - ICT plan-setup alert scanner (engine v2.4).

Runs the plan setup from pcj_ict_engine.py across symbols.txt and sends Telegram alerts:
  GET READY  an H1 bar raided a level inside a D1 / H4 array and closed back (with the bias, W1 agrees)
  FIRED      the 15m CHoCH closed after that raid: entry, stop, 2R target
READ-ONLY: GET calls to the price feed only. No credentials in this file.

Environment (GitHub secrets):
  MT_API_KEY, MT_ACCOUNT_ID     price feed (use a READ-ONLY key)
  TG_BOT_TOKEN, TG_CHAT_ID      Telegram bot; if missing, alerts are printed only (dry run)
"""
import calendar, datetime as dt, importlib.util, json, os, subprocess, sys, tempfile, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
_sp = importlib.util.spec_from_file_location("eng", os.path.join(HERE, "pcj_ict_engine.py")); eng = importlib.util.module_from_spec(_sp); _sp.loader.exec_module(eng)
_sp = importlib.util.spec_from_file_location("gb", os.path.join(HERE, "gate_break.py")); gb = importlib.util.module_from_spec(_sp); _sp.loader.exec_module(gb)
CFG = json.load(open(os.environ.get("SCAN_CONFIG") or os.path.join(HERE, "config.json")))
STATE_PATH = os.path.join(HERE, "state.json")
LOG_PATH = os.path.join(HERE, "ict_alerts.json")          # paper-trade log of every trade alert sent (FIRED, S1, gold sweep entry, reference models)
LOG = []                                                  # restored 10 Dec 2026: the Wed 09 Dec rollback had dropped it
BASE = "https://app.metatraderapi.net"
KEY = os.environ.get("MT_API_KEY", "").strip(); UID = os.environ.get("MT_ACCOUNT_ID", "").strip()
TG_T = os.environ.get("TG_BOT_TOKEN", "").strip(); TG_C = os.environ.get("TG_CHAT_ID", "").strip()
WA_P = os.environ.get("WA_PHONE", "").strip().replace(" ", ""); WA_K = os.environ.get("WA_APIKEY", "").strip()
NOW = int(time.time()); HDR = None
PC = CFG.get("plan_checks", ["bias", "w1", "array"])   # plan = these checks (+ killzone via killzone_only); 09 Dec 2026: bias only
wat = lambda t, f="%H:%M": dt.datetime.fromtimestamp(t, eng.WAT).strftime(f)
SES = {"NY AM": "New York AM"}


def api(ep, **q):
    q["id"] = UID
    for att in (1, 2):
        r = subprocess.run(["curl", "-sS", "-m", "45", "-A", "curl/8.5.0", "-H", "@" + HDR, "-w", "\n%{http_code}", f"{BASE}/{ep}?{urllib.parse.urlencode(q)}"], capture_output=True, text=True)
        body, _, code = r.stdout.rpartition("\n")
        if code == "200":
            try: return json.loads(body)
            except Exception: return {"error": "non-json"}
        if att == 1 and code in ("000", "429", "500", "502", "503", "504"): time.sleep(8); continue
        return {"error": "http " + code}


def bars(bsym, tf, ns):
    tu = lambda s: calendar.timegm(dt.datetime.fromisoformat(s.replace("Z", "")).timetuple())
    for n in ns:
        d = api("PriceHistoryEx", symbol=bsym, timeFrame=tf, numBars=n, **{"from": NOW})
        if isinstance(d, list) and d:
            x = {tu(b["time"]): b for b in d}
            return [dict(t=k, o=v["openPrice"], h=v["highPrice"], l=v["lowPrice"], c=v["closePrice"], s=v.get("spread")) for k, v in sorted(x.items())]
    return []


def px(v):
    a = abs(v); return "%.2f" % v if a >= 500 else "%.3f" % v if a >= 20 else "%.5f" % v


def checks(al, w1, htf, kz):
    m = lambda ok: "✓" if ok else "✗"
    return "Checks: with bias %s · W1 agrees %s · raid in D1/H4 array %s · killzone %s" % (m(al), m(w1), m(htf), m(kz))


def resolve(sym, M15):
    """Score this symbol's open paper trades on completed M15 bars: stop or target, single exit, stop first in a bar,
    one spread deducted, FX closed at the last bar before the Friday close."""
    for r in LOG:
        if r["status"] != "open" or r["sym"] != sym or r["kind"] == "Gate Break": continue
        sg = r["sg"]; risk = abs(r["entry"] - r["stop"]); cap = None
        if risk <= 0: r["status"] = "void"; continue
        if sym not in eng.CRYPTO:
            fc = dt.datetime.fromtimestamp(r["fired"], dt.timezone.utc); fc += dt.timedelta(days=(4 - fc.weekday()) % 7)
            cap = int(fc.replace(hour=21, minute=0, second=0, microsecond=0).timestamp())
        R = None; last = None
        for b in M15:
            if b["t"] < r["fired"] or b["e"] > NOW: continue
            if cap and b["e"] > cap: break
            last = b
            if (sg == 1 and b["l"] <= r["stop"]) or (sg == -1 and b["h"] >= r["stop"]): R, why = -1.0, "stop"; break
            if (sg == 1 and b["h"] >= r["target"]) or (sg == -1 and b["l"] <= r["target"]): R, why = abs(r["target"] - r["entry"]) / risk, "target"; break
        if R is None and cap and NOW >= cap + 900 and last: R, why = (last["c"] - r["entry"]) * sg / risk, "closed at Friday close"
        if R is not None:
            r.update(status="closed", result_r=round(R - r.get("spread", 0) / risk, 2), reason=why, exit=last["e"] if last else None,
                     exit_wat=wat(last["e"], "%a %d %b %Y, %I:%M %p") if last else None)


def gb_text(sym, r, stage, spread):
    """Telegram text for the Gate Break plan (procedure v3.13, 8B)."""
    sg = r["sg"]; side = "SELL" if sg == -1 else "BUY"; D0, Dm = r["D0"], r["Dm"]
    gname = "Bear Gate (PDL)" if sg == -1 else "Bull Gate (PDH)"; f = r["fill"]
    sweep = ("D0 high %s swept D-1 high %s and closed back below" % (px(D0["h"]), px(Dm["h"])) if sg == -1 else
             "D0 low %s swept D-1 low %s and closed back above" % (px(D0["l"]), px(Dm["l"])))
    lo, hi = sorted(r["box"][:2])
    ev = CFG["gate_break_evidence"].get(sym, CFG["gate_break_evidence"]["default"])
    L = [("\U0001F7E1 GATE BREAK \u2014 GET READY: " if stage == "R" else "\U0001F7E3 GATE BREAK \u2014 FILLED: ") + side + " " + sym,
         "Sweep bias %s: %s" % (r["bias"], sweep),
         "%s %s broken by M15 close at %s WAT" % (gname, px(r["gate"]), wat(r["conf_t"]))]
    if stage == "R":
        entry = r["box"][2] + (spread if sg == 1 else 0); stop = r["opp"] + sg * -(spread + 0.5 * r["A"])
        tp = r["dayx"] + (spread if sg == -1 else 0); R = abs(tp - entry) / abs(entry - stop)
        L += ["Displacement %.1f x ATR15 (%s)" % (r["X"], "STRONG VALID" if r["X"] >= 4 else "VALID"),
              "Limit %s at %s (box mid; box %s \u2013 %s)" % ("sell" if sg == -1 else "buy", px(entry), px(lo), px(hi)),
              "Stop %s \u00b7 TP1 %s (today's %s so far, re-read at fill) = %.2fR" % (px(stop), px(tp), "low" if sg == -1 else "high", R),
              "Cancel if an M15 close goes back %s %s (reclaim)" % ("above" if sg == -1 else "below", px(r["gate"] + sg * -0.5 * r["atr15"]))]
    else:
        L += ["Retest filled at %s WAT" % wat(f["e"]),
              "Entry %s \u00b7 Stop %s \u00b7 TP1 %s = %.2fR (whole position)" % (px(f["entry"]), px(f["stop"]), px(f["tp"]), f["tpR"]),
              "Status: " + f["status"]]
    L += ["Invalid on an M15 close %s %s \u00b7 expires 01:00 WAT" % ("above" if sg == -1 else "below", px(r["opp"])),
          "Risk 0.5% max." + (" Flag: thin previous day, gates weaker." if r["thin"] else ""),
          ev, "Rule-based alert, not financial advice."]
    return "\n".join(L)


def scan(sym):
    """Returns (symbol, alerts or None, note)."""
    try:
        bs = sym + CFG["broker_suffix"]
        C = {tf: bars(bs, tf, [2000, 1000, 500] if tf == "D1" else [1001, 401]) for tf in ("M15", "H1", "H4", "D1")}
        if not all(C.values()): return sym, None, "no candles"
        E = eng.Engine(C, NOW, sym); M15, H1 = E.comp["M15"], E.comp["H1"]
        resolve(sym, M15)
        if NOW - M15[-1]["e"] > 3600: return sym, [], "market closed"
        q0 = api("GetQuote", symbol=bs); SPR = (q0["ask"] - q0["bid"]) if isinstance(q0, dict) and q0.get("ask") and q0.get("bid") else 0.0
        T = lambda kind, sg, fired, entry, stop, tgt, **k: dict(sym=sym, kind=kind, sg=sg, fired=fired, entry=entry, stop=stop, target=tgt, spread=SPR, **k)
        ev = CFG["evidence"].get(sym, CFG["evidence"]["default"]); out = []; fired = set()
        try:                                                                   # watchlist summary (sent twice a day by main)
            x = E.bias(NOW); px_ = M15[-1]["c"]
            lv = [z for z in E.levels_for(H1, len(H1) - 1) if z[0] != "SWING"]
            up = min((z for z in lv if z[2] > px_), key=lambda z: z[2] - px_, default=None)
            dn = min((z for z in lv if z[2] < px_), key=lambda z: px_ - z[2], default=None)
            WL[sym] = dict(dir=x["dir"], grade=x["grade"], w1=x["w1"], h4=x["h4"], loc=x["loc"], px=px_, up=up, dn=dn)
        except Exception as e: print(sym, "watchlist summary failed:", type(e).__name__)
        sig = E.setup_signals()
        for j, g in sorted(sig.items()):
            b = M15[j]; dn = "bull" if g["side"] == 1 else "bear"
            if b["e"] >= NOW - 12 * 3600: fired.add((g["side"], round(g["level"], 8)))
            if b["e"] < NOW - CFG["fired_lookback_minutes"] * 60: continue
            x = E.bias(b["e"]); al = x["dir"] == dn; w1 = x["w1"] == dn
            htf = any(a[0] == dn and g["rl"] <= a[2] and g["rh"] >= a[1] for a in x["arr"])
            ses = eng.session(b["t"]); kz = ses in eng.KZ; st = "open"
            rm = CFG.get("fired_rmult", 2.0); g = dict(g, tgt=g["entry"] + rm * (g["entry"] - g["stop"]))   # target = rm x risk
            for y in M15[j + 1:]:
                if (g["side"] == 1 and y["l"] <= g["stop"]) or (g["side"] == -1 and y["h"] >= g["stop"]): st = "already stopped out"; break
                if (g["side"] == 1 and y["h"] >= g["tgt"]) or (g["side"] == -1 and y["l"] <= g["tgt"]): st = "target already hit"; break
            plan = al and ("w1" not in PC or w1) and ("array" not in PC or htf)
            txt = "\n".join([("\U0001F7E2 FIRED — BUY " if g["side"] == 1 else "\U0001F534 FIRED — SELL ") + sym,
                             "MEETS THE PLAN (with bias + killzone)" if plan and kz and PC == ["bias"] else "MEETS EVERY PLAN CONDITION" if plan and kz else "Plan setup, outside the killzones" if plan else "NOT the plan setup (see checks)",
                             "Raid: %s of %s %s" % ("sell-side" if g["side"] == 1 else "buy-side", eng.LVN[g["kind"]], px(g["level"])),
                             "Entry %s · Stop %s · Target %s (%gR) → close 100%%" % (px(g["entry"]), px(g["stop"]), px(g["tgt"]), rm),
                             "15m CHoCH closed %s WAT · %s" % (wat(b["e"]), SES.get(ses, ses)),
                             checks(al, w1, htf, kz), "Status: " + st, ev, (CFG.get("fired_evidence", "") if kz else CFG.get("fired_evidence_outside_kz", "")), "Engine rule on closed bars. Not financial advice."])
            out.append(dict(key="F|%s|%d" % (sym, b["t"]), stage="FIRED", plan=plan, kz=kz, text=txt,
                            trade=T("ICT plan" if plan else "ICT other", g["side"], b["e"], g["entry"], g["stop"], g["tgt"], plan=plan, kz=kz, w1=w1, htf=htf, with_bias=al) if st == "open" else None))
        S1EV = {"XAUUSD": {True: "Backtest gold ~17 months (W1 agrees, any hour, 2R): 158 trades, 48% win, PF 1.34.",
                           False: "Backtest gold ~17 months (W1 not aligned): 51 trades, 39% win, PF 0.77 (recent half 1.03). No proven edge — small size."},
                "BTCUSD": {True: "Backtest BTC 12 months (W1 agrees, any hour, 2R): 111 trades, PF 1.41, positive in both halves.",
                           False: "Backtest BTC 12 months (W1 not aligned, 2R): 121 trades, PF 1.11 (halves 0.98 / 1.24). Thin edge — small size."}}
        S1ON = CFG.get("s1_alerts", False) and sym in CFG.get("s1_symbols", ["XAUUSD"]); s1t = set()
        if S1ON:
            # S1 (Asian Session Intelligence v1.5, 10A / ICT v2.4 plan setup) at any hour: with the bias + raid in a D1 / H4 array, 2R.
            # W1 agrees -> full card (0.5%); W1 not aligned -> reduced card (0.25%). Gold backtest ~17 months: W1 agrees 158 trades
            # PF 1.34; W1 not aligned 51 trades PF 0.77 (recent half 1.03).
            for j, g in sorted(sig.items()):
                b = M15[j]; dn = "bull" if g["side"] == 1 else "bear"
                if b["e"] < NOW - CFG["fired_lookback_minutes"] * 60: continue
                x = E.bias(b["e"]); al = x["dir"] == dn; w1 = x["w1"] == dn
                htf = any(a[0] == dn and g["rl"] <= a[2] and g["rh"] >= a[1] for a in x["arr"])
                if not (al and htf): continue
                sg = g["side"]; tgt = g["entry"] + 2 * (g["entry"] - g["stop"]); st = "open"
                for y in M15[j + 1:]:
                    if (sg == 1 and y["l"] <= g["stop"]) or (sg == -1 and y["h"] >= g["stop"]): st = "already stopped out"; break
                    if (sg == 1 and y["h"] >= tgt) or (sg == -1 and y["l"] <= tgt): st = "target already hit"; break
                side = "BUY" if sg == 1 else "SELL"; s1t.add(b["t"])
                head = ("\U0001F7E2 " if sg == 1 else "\U0001F534 ") + "S1 %s %s · Asian Session v1.5" % (side, sym)
                txt = "\n".join([head + ("" if w1 else " · ⚠️ W1 NOT ALIGNED"),
                    "━━━━━━━━━━━━━━━━",
                    "ORDER: %s NOW at market ≈ %s" % (side, px(g["entry"])),
                    "STOP LOSS: %s · TAKE PROFIT: %s (2R) → close 100%%" % (px(g["stop"]), px(tgt)),
                    "RISK: %s" % ("0.5% (PROVISIONAL)" if w1 else "0.25%% — reduced size, W1 is %s" % (x["w1"] or "no trend")),
                    "━━━━━━━━━━━━━━━━",
                    "Raid: %s of %s %s · 15m CHoCH closed %s WAT" % ("sell-side" if sg == 1 else "buy-side", eng.LVN[g["kind"]], px(g["level"]), wat(b["e"])),
                    "Checks: with bias ✓ · raid in D1/H4 array ✓ · W1 %s" % ("agrees ✓" if w1 else "not aligned ✗"),
                    "Status: " + st,
                    S1EV.get(sym, {}).get(w1, "Backtest: not tested on this symbol."),
                    "Engine rule on closed bars. Not financial advice."])
                out.append(dict(key="S1|%s|%d" % (sym, b["t"]), stage="S1", plan=True, kz=True, text=txt,
                                trade=T("S1 W1 agrees" if w1 else "S1 W1 not aligned", sg, b["e"], g["entry"], g["stop"], tgt, plan=True, kz=eng.session(b["t"]) in eng.KZ) if st == "open" else None))
        for k in range(max(30, len(H1) - 6), len(H1)):
            b = H1[k]
            if b["e"] < NOW - CFG["raid_lookback_minutes"] * 60 or b["e"] + 40 * 900 <= NOW or E.atr_h1[k] is None: continue
            best = {}
            for kind, side, L in E.levels_for(H1, k):
                if (side == "SSL" and b["l"] < L and b["c"] > L) or (side == "BSL" and b["h"] > L and b["c"] < L):
                    if side not in best or eng.PRI[kind] < eng.PRI[best[side][0]]: best[side] = (kind, L)
            for side, (kind, L) in best.items():
                sg = 1 if side == "SSL" else -1; dn = "bull" if sg == 1 else "bear"
                if (sg, round(L, 8)) in fired: continue
                if any((y["c"] < L) if sg == 1 else (y["c"] > L) for y in H1[k + 1:]): continue          # raid void
                x = E.bias(b["e"]); al = x["dir"] == dn; w1 = x["w1"] == dn
                htf = any(a[0] == dn and b["l"] <= a[2] and b["h"] >= a[1] for a in x["arr"])
                ses = eng.session(NOW); kz = ses in eng.KZ; plan = al and ("w1" not in PC or w1) and ("array" not in PC or htf)
                ext = b["l"] if sg == 1 else b["h"]
                txt = "\n".join(["\U0001F7E1 GET READY — possible %s %s" % ("BUY" if sg == 1 else "SELL", sym),
                                 "H1 raid of %s %s closed back at %s WAT" % (eng.LVN[kind], px(L), wat(b["e"])),
                                 "Waiting for: a %s 15m CHoCH close before %s WAT" % ("bullish" if sg == 1 else "bearish", wat(b["e"] + 40 * 900)),
                                 "Stop would sit near %s (raid extreme + 0.15 x H1 ATR)" % px(ext - sg * 0.15 * E.atr_h1[k]),
                                 "Void if an H1 bar closes %s %s" % ("below" if sg == 1 else "above", px(L)),
                                 checks(al, w1, htf, kz), ev, "No entry yet. Not financial advice."])
                out.append(dict(key="R|%s|%d|%s" % (sym, b["t"], side), stage="GET READY", plan=plan, kz=kz, text=txt))
                if S1ON and al and htf:
                    s1t.add(b["t"])
                    out.append(dict(key="S1R|%s|%d|%s" % (sym, b["t"], side), stage="S1", plan=True, kz=True, text="\n".join([
                        "\U0001F7E1 S1 RAID SEEN — possible %s %s%s" % ("BUY" if sg == 1 else "SELL", sym, "" if w1 else " · ⚠️ W1 NOT ALIGNED"),
                        "H1 raid of %s %s closed back at %s WAT · inside a D1/H4 array ✓" % (eng.LVN[kind], px(L), wat(b["e"])),
                        "Waiting for: a %s 15m CHoCH close before %s WAT" % ("bullish" if sg == 1 else "bearish", wat(b["e"] + 40 * 900)),
                        "Stop would sit near %s · target 2R · risk %s" % (px(ext - sg * 0.15 * E.atr_h1[k]), "0.5%" if w1 else "0.25% (W1 not aligned)"),
                        "Void if an H1 bar closes %s %s" % ("below" if sg == 1 else "above", px(L)),
                        "No entry yet. Not financial advice."])))
        if s1t: out = [a for a in out if not (a["stage"] in ("FIRED", "GET READY") and int(a["key"].split("|")[2]) in s1t)]   # S1 card replaces it
        if CFG.get("pd_sweep_alerts", False) and sym in CFG.get("ref_symbols", ["XAUUSD"]):
            # Gold PDL / PDH sweep and reclaim, earlier version (09 Dec 2026). HEADS-UP when an H1 bar sweeps the previous day's
            # low / high and closes back inside; ENTRY at the first M15 CHoCH after that close (within 24 h, void on a close back
            # beyond the level). Stop = sweep extreme -/+ 0.15 H1 ATR, 2R. H4 trend not against. Backtest gold ~17 months:
            # 78 trades, 53% win, PF 1.49 (early 1.23, late 1.69); on average 30 min earlier than the H1-close version (PF 1.52).
            import bisect as _bs
            h4s, _ = eng.structure(E.comp["H4"]); h4E = E.ends["H4"]; me_ = [x_["e"] for x_ in M15]
            h4at = lambda t: (h4s[_bs.bisect_right(h4E, t) - 1] if _bs.bisect_right(h4E, t) > 0 else None)
            LB = NOW - CFG["fired_lookback_minutes"] * 60
            seen_pd = set()
            for j in range(max(41, len(H1) - 26), len(H1)):
                x = H1[j]; p_ = E.prevday(x["t"])
                if x["e"] > NOW or not p_ or E.atr_h1[j] is None: continue
                for sg, ok, lev, ext in ((1, x["l"] < p_["l"] < x["c"], p_["l"], x["l"]), (-1, x["h"] > p_["h"] > x["c"], p_["h"], x["h"])):
                    if not ok or h4at(x["e"]) == ("bear" if sg == 1 else "bull"): continue
                    if (p_["day"], sg) in seen_pd: continue                  # one heads-up / entry per level per day (first sweep bar)
                    seen_pd.add((p_["day"], sg))
                    side = "BUY" if sg == 1 else "SELL"; nm = "previous day's %s %s" % ("low" if sg == 1 else "high", px(lev))
                    if x["e"] >= LB:
                        out.append(dict(key="PDW|%s|%d|%d" % (sym, p_["day"], sg), stage="REFERENCE", plan=True, kz=True, text="\n".join([
                            "\U0001F7E8 HEADS-UP — %s XAUUSD · sweep and reclaim" % side,
                            "H1 swept the %s (%s %s) and closed back inside at %s · %s WAT" % (nm, "low" if sg == 1 else "high", px(ext), px(x["c"]), wat(x["e"])),
                            "No order yet. ENTRY alert follows on the first M15 change of character %s." % ("up" if sg == 1 else "down"),
                            "Void if price closes back %s %s." % ("below" if sg == 1 else "above", px(lev)), "Not financial advice."])))
                    dn = "bull" if sg == 1 else "bear"
                    for ev in E.m15_ev:
                        if ev["e"] < x["e"] or ev["e"] > min(NOW, x["t"] + 86400) or ev["type"] != "CHoCH" or ev["dir"] != dn: continue
                        k = _bs.bisect_right(me_, ev["e"]) - 1; seg = M15[_bs.bisect_left(me_, x["t"] + 900):k + 1]
                        if any((y["c"] < lev) if sg == 1 else (y["c"] > lev) for y in seg if y["e"] > x["e"]): break
                        if ev["e"] < LB: break
                        xt = min(y["l"] for y in seg) if sg == 1 else max(y["h"] for y in seg)
                        e_ = M15[k]["c"]; st_ = xt - sg * 0.15 * E.atr_h1[j]; rk = (e_ - st_) * sg
                        if rk <= 0: break
                        out.append(dict(key="PDE|%s|%d|%d" % (sym, p_["day"], sg), stage="REFERENCE", plan=True, kz=True,
                                        trade=T("Gold PD sweep", sg, ev["e"], e_, st_, e_ + sg * 2 * rk, plan=True, kz=eng.session(ev["e"] - 900) in eng.KZ), text="\n".join([
                            "\U0001F7E6 GOLD SWEEP ENTRY — %s %s XAUUSD · PDL / PDH sweep and reclaim" % ("\U0001F7E2" if sg == 1 else "\U0001F534", side),
                            "━━━━━━━━━━━━━━━━",
                            "ORDER: %s NOW at market ≈ %s" % (side, px(e_)),
                            "STOP LOSS: %s · TAKE PROFIT: %s (2R) → close 100%%" % (px(st_), px(e_ + sg * 2 * rk)),
                            "━━━━━━━━━━━━━━━━",
                            "Why: H1 swept the %s at %s WAT, closed back inside; M15 CHoCH closed %s WAT · H4 %s" % (nm, wat(x["e"]), wat(ev["e"]), h4at(ev["e"]) or "range"),
                            "Backtest gold ~17 months: 78 trades, 53% win, PF 1.49, positive in both halves. Paper trade first. Not financial advice."])))
                        break
        if CFG.get("ref_models", False) and sym in CFG.get("ref_symbols", ["XAUUSD"]):
            # ICT reference models (section 9): Money Candle C3 · PDL / PDH sweep reversal · Turtle Soup — H1 close entry, 2R,
            # skipped when the H4 trend is against. Backtest 08 Dec 2026 (~17 months, H4 filter): gold Money Candle C3 352 trades PF 1.32,
            # PDL / PDH sweep 64 PF 1.68, Turtle Soup 235 PF 1.19, positive in both halves; on the other 12 ICT instruments PF 0.88-0.96 -> gold only.
            REF_EV = {"Money Candle C3": "352 trades, PF 1.32", "PDL / PDH sweep reversal": "64 trades, PF 1.68", "Turtle Soup": "235 trades, PF 1.19"}
            REF_RULE = {"Money Candle C3": "H1: a counter candle, then a candle that takes the last 5 bars' extreme, then a close back beyond it",
                        "PDL / PDH sweep reversal": "H1 swept the previous day's low / high, closed back inside, then closed beyond the sweep bar's extreme",
                        "Turtle Soup": "H1 took the last confirmed H1 swing, closed back inside, then closed beyond the raid bar's extreme"}
            qq = api("GetQuote", symbol=bs); spread = (qq["ask"] - qq["bid"]) if isinstance(qq, dict) and qq.get("ask") else 0.0
            names, rs = E.ref_signals(); names = [m for m in names if m in CFG.get("ref_model_names", names)]; h4tr = (eng.structure([x for x in E.comp["H4"] if x["e"] <= NOW])[0] or [None])[-1]
            for mname in names:
                for j, gs in rs[mname].items():
                    if j >= len(H1) or H1[j]["e"] > NOW or H1[j]["e"] < NOW - CFG["fired_lookback_minutes"] * 60: continue
                    for g in gs:
                        if h4tr == ("bear" if g["side"] == 1 else "bull"): continue
                        side = "BUY" if g["side"] == 1 else "SELL"; ses = eng.session(H1[j]["t"]); kz_ = ses in eng.KZ
                        txt = "\n".join(["🟦 REFERENCE MODEL — %s %s %s · %s" % ("\U0001F7E2" if g["side"] == 1 else "\U0001F534", side, sym, mname),
                                         "━━━━━━━━━━━━━━━━",
                                         "ORDER: %s NOW at market ≈ %s" % (side, px(g["entry"])),
                                         "STOP LOSS: %s · TAKE PROFIT: %s (2R) → close 100%%" % (px(g["stop"]), px(g["tgt"])),
                                         "━━━━━━━━━━━━━━━━",
                                         "Why: %s · H1 closed %s WAT · H4 %s" % (REF_RULE[mname], wat(H1[j]["e"]), h4tr or "range"),
                                         "Backtest 08 Dec 2026, gold ~17 months: %s, positive in both halves (lost on the other ICT instruments, so gold only)." % REF_EV[mname],
                                         "Reference model — not the ICT plan setup. Paper trade first. Not financial advice."])
                        out.append(dict(key="REF|%s|%s|%d|%d" % (sym, mname, H1[j]["t"], g["side"]), stage="REFERENCE", plan=True, kz=True, text=txt,
                                        trade=T("Ref: " + mname, g["side"], H1[j]["e"], g["entry"], g["stop"], g["tgt"], plan=False, kz=kz_)))
        if CFG.get("gate_break_alerts", True):
            q = api("GetQuote", symbol=bs)
            if isinstance(q, dict) and q.get("ask") and q.get("bid"):
                spread = q["ask"] - q["bid"]; a15 = eng.atr14(M15); ds = gb.belong_day(E, NOW)
                r = gb.evaluate(E, ds, NOW, spread, a15, [b["t"] for b in M15])
                if r and r["bias"] != "NONE":
                    if r["state"] == "broken" and r["valid_t"]:
                        out.append(dict(key="GB-R|%s|%d|%d" % (sym, ds, r["conf_t"]), stage="GATE BREAK", plan=True, kz=True, text=gb_text(sym, r, "R", spread)))
                    if r["fill"] and r["fill"]["e"] >= NOW - CFG["fired_lookback_minutes"] * 60:
                        out.append(dict(key="GB-F|%s|%d" % (sym, ds), stage="GATE BREAK", plan=True, kz=True, text=gb_text(sym, r, "F", spread)))
        try:                                                                   # ICT live snapshot (09 Dec 2026)
            r6 = lambda v: None if v is None else float("%.6g" % v)
            xd = E.bias(NOW, detail=True); px_ = M15[-1]["c"]
            arrs = sorted(xd.get("htf_arrays") or [], key=lambda a: abs((a["lo"] + a["hi"]) / 2 - px_))[:8]
            lvs = sorted({(k_, s_, round(L_, 8)) for k_, s_, L_ in E.levels_for(H1, len(H1) - 1)}, key=lambda z: abs(z[2] - px_))[:10]
            LIVE[sym] = dict(sym=sym, t=NOW, price=r6(px_), direction=xd.get("direction"), verdict=xd.get("verdict"), caption=xd.get("caption"),
                             conf=xd.get("conf"), grade=xd.get("grade"), loc=xd.get("loc"),
                             st={tf: v["trend"] for tf, v in (xd.get("st") or {}).items()},
                             rng=xd.get("range") and dict(hi=r6(xd["range"]["hi"]), lo=r6(xd["range"]["lo"]), pos=xd["range"]["pos"] and round(xd["range"]["pos"])),
                             sweep=xd.get("sweep"), mss=xd.get("mss"), poi=xd.get("poi"), htf_poi=xd.get("htf_poi"),
                             arrays=[dict(tf=a["tf"], kind=a["kind"], dir=a["dir"], lo=r6(a["lo"]), hi=r6(a["hi"])) for a in arrs],
                             levels=[dict(kind=eng.LVN.get(k_, k_), side=s_, level=r6(L_)) for k_, s_, L_ in lvs],
                             asia=asia_info(E, sym, px_),
                             alerts=[dict(t=NOW, stage=a["stage"], plan=a["plan"], kz=a["kz"], head=a["text"].split("\n")[0][:120],
                                          line2=(a["text"].split("\n") + [""])[1][:160]) for a in out])
        except Exception as e: print(sym, "live snapshot failed:", type(e).__name__, e)
        return sym, out, "ok"
    except Exception as e:
        import traceback; traceback.print_exc(); return sym, None, "error: %s" % type(e).__name__


def send_whatsapp(text):
    """WhatsApp via CallMeBot (free, personal use). Spaced out: the free service drops bursts."""
    if not (WA_P and WA_K): return False
    for att in (1, 2):
        try:
            time.sleep(3)
            u = "https://api.callmebot.com/whatsapp.php?" + urllib.parse.urlencode(dict(phone=WA_P, text=text, apikey=WA_K))
            r = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "Mozilla/5.0"}), timeout=40); body = r.read().decode("utf-8", "replace").lower()
            if r.status == 200 and "error" not in body: return True
            print("whatsapp send: unexpected reply", r.status)
        except Exception as e:
            print("whatsapp send failed:", type(e).__name__, getattr(e, "code", ""))
    return False


LABEL = "🟦 [ICT v2.4]"          # first line of every message from this scanner; v3.11 sets its own (🟪 [PROCEDURE v3.11])


def send(text):
    text = LABEL + "\n" + text
    if not (TG_T and TG_C) and not (WA_P and WA_K): print("--- dry run (no Telegram / WhatsApp secrets) ---\n" + text + "\n"); return True
    ok = False
    if TG_T and TG_C:
        try:
            d = urllib.parse.urlencode(dict(chat_id=TG_C, text=text, disable_web_page_preview="true")).encode()
            r = json.load(urllib.request.urlopen(urllib.request.Request("https://api.telegram.org/bot%s/sendMessage" % TG_T, data=d), timeout=30))
            ok = bool(r.get("ok"))
        except Exception as e:
            print("telegram send failed:", type(e).__name__, getattr(e, "code", ""))
    if CFG.get("whatsapp", True) and send_whatsapp(text): ok = True
    return ok


WL = {}


def asia_info(E, sym, px_):
    """Asian Session v1.5 view for the Live page: Asian range metrics and the S1 state (asian_s1.build)."""
    try:
        here = os.path.dirname(os.path.abspath(__file__))
        if here not in sys.path: sys.path.insert(0, here)                         # python3 -I leaves the script folder off sys.path
        import asian_s1 as AS1
        _, info = AS1.build(E, sym, NOW, dict(bid=px_, ask=px_))
        r6 = lambda v: float("%.6g" % v) if isinstance(v, float) else v
        if info.get("ar"): info["ar"] = {k: r6(v) for k, v in info["ar"].items()}
        info.pop("price", None)
        return info
    except Exception as e:
        print(sym, "asia info failed:", type(e).__name__, e); return None
LIVE = {}                 # ICT live snapshot per symbol for the "Live" page (09 Dec 2026)
NAMES = {"PM": ("PMH", "PML"), "PW": ("PWH", "PWL"), "PD": ("PDH", "PDL"), "ASIA": ("Asia high", "Asia low")}


def watchlist_text(slot):
    """Twice-daily ICT watchlist: bias, grade, W1 / H4, premium or discount, nearest buy-side liquidity above and sell-side below."""
    L = ["\U0001F4CB ICT WATCHLIST — %s · %s WAT" % (slot, wat(NOW, "%a %d %b %H:%M")), "━━━━━━━━━━━━━━━━"]
    g = {"A": 0, "B": 1, "C": 2}
    for sym, w in sorted(WL.items(), key=lambda kv: (g.get(kv[1]["grade"], 3), kv[0])):
        d = {"bull": "\U0001F7E2 bullish", "bear": "\U0001F534 bearish"}.get(w["dir"], "⚪ no bias")
        tf = lambda v: {"bull": "▲", "bear": "▼", "bullish": "▲", "bearish": "▼"}.get(v, "↔")
        liq = " · ".join(t for t in (("BSL %s %s" % (NAMES[w["up"][0]][0], px(w["up"][2]))) if w["up"] else "",
                                       ("SSL %s %s" % (NAMES[w["dn"][0]][1], px(w["dn"][2]))) if w["dn"] else "") if t)
        L.append("%s %s · grade %s · W1 %s H4 %s · %s\n   %s" % (sym, d, w["grade"] or "–", tf(w["w1"]), tf(w["h4"]), w["loc"] or "mid-range", liq or "no mapped level near"))
    gb_on = CFG.get("gate_break_alerts", True)
    L += ["━━━━━━━━━━━━━━━━", "FIRED = with the bias, inside the London (08:00–11:00 WAT) or NY AM (13:00–16:00 WAT) killzone (winter times), 7 majors + gold + USTEC + BTCUSD, TP 2R. "
          + ("Gold Gate Break is on. " if gb_on else "") + ("Gold PDL / PDH sweep reversal alerts are on (any hour)." if CFG.get("ref_models") else ""), "Context only — not a trade signal. Not financial advice."]
    try:                                                                       # v3.11 status line (live monitor, 09 Dec 2026)
        hv = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "v311_state.json"))).get("health", {})
        if hv: L.append("🟪 v3.11 status: last scan %s WAT · %d/%d symbols · runs today %d · alerts today %d%s" % (
            wat(hv["last_run"]), hv.get("analysed", 0), hv.get("symbols", 0), hv.get("runs_today", 0), hv.get("sent_today", 0),
            (" · errors: " + ", ".join(hv["errors"])) if hv.get("errors") else ""))
    except Exception: pass
    return "\n".join(L)


def main():
    global HDR
    try: state = json.load(open(STATE_PATH))
    except Exception: state = {}
    LOG.extend(state.get("ict_log") or [])                                  # kept in state.json (committed every slot)
    try:                                                                     # plus any trade in ict_alerts.json not in it yet (seed, review backfill)
        have = {r.get("id") for r in LOG}; LOG.extend(r for r in json.load(open(LOG_PATH)) if r.get("id") not in have)
    except Exception: pass
    sent = state.setdefault("sent", {}); today = wat(NOW, "%Y-%m-%d"); manual = False        # shifts restart themselves, so the heartbeat is once a day only
    if not (KEY and UID): print("MT_API_KEY / MT_ACCOUNT_ID are not set"); sys.exit(1)
    fd, HDR = tempfile.mkstemp(); os.write(fd, ("x-api-key: " + KEY).encode()); os.close(fd); os.chmod(HDR, 0o600)
    try:
        syms = [l.strip().upper() for l in open(os.path.join(HERE, "symbols.txt")) if l.strip() and not l.startswith("#")]
        u = dt.datetime.fromtimestamp(NOW, dt.timezone.utc)
        weekend = u.weekday() == 5 or (u.weekday() == 4 and u.hour >= 21) or (u.weekday() == 6 and u.hour < 22)
        if weekend: syms = [s for s in syms if s in eng.CRYPTO]          # FX, gold, oil and indices are closed: crypto only
        ok = api("CheckConnect"); problem = None
        if ok is not True: problem = "Price feed not connected (%s)." % (ok.get("error") if isinstance(ok, dict) else ok)
        res = []
        if not problem:
            with ThreadPoolExecutor(CFG["threads"]) as ex: res = list(ex.map(scan, syms))
            bad = [s for s, a, n in res if a is None]
            if len(bad) == len(syms): problem = "Price feed returned no data for any symbol (%s)." % res[0][2]
            elif bad: print("no data:", [(s, n) for s, a, n in res if a is None])
    finally:
        os.remove(HDR)
    nyd = dt.datetime.fromtimestamp(NOW, eng.NY); mm = nyd.hour * 60 + nyd.minute
    for slot, m0 in (("pre-London", 60), ("pre-NY", 390)):                  # 01:00 and 06:30 New York = 07:00 / 12:30 WAT under EST
        k = "WL|%s|%s" % (nyd.date(), slot)
        if CFG.get("watchlist", True) and nyd.weekday() < 5 and m0 <= mm < m0 + 45 and k not in sent and WL:
            if send(watchlist_text(slot)): sent[k] = NOW
    # v3.11 live monitor (09 Dec 2026): v311_scan.py writes v311_state.json "health" every hourly run. Alert PcJ when it stalls
    # (no run for 80+ minutes while the FX market is open, or v3.11 paused), when 3+ symbols fail in one run, and when it recovers.
    try:
        hv = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "v311_state.json"))).get("health", {})
        u = dt.datetime.fromtimestamp(NOW, dt.timezone.utc)
        mkt = not (u.weekday() == 5 or (u.weekday() == 4 and u.hour >= 21) or (u.weekday() == 6 and u.hour < 22))
        lr = hv.get("last_run", 0); mon = state.setdefault("v311_monitor", {})
        if CFG.get("v311", {}).get("paused"): pass
        elif mkt and lr and NOW - lr > 80 * 60:
            if not mon.get("stalled") and send("🟪 [PROCEDURE v3.11] ⚠️ MONITOR\nv3.11 has not scanned since %s WAT (%d min). Alerts from v3.11 are stopped until it runs again. ICT alerts are unaffected." % (wat(lr), (NOW - lr) // 60)):
                mon["stalled"] = NOW
        elif mon.get("stalled") and NOW - lr <= 80 * 60:
            if send("🟪 [PROCEDURE v3.11] ✅ MONITOR\nv3.11 is scanning again (last run %s WAT, %d/%d symbols analysed)." % (wat(lr), hv.get("analysed", 0), hv.get("symbols", 0))):
                mon.pop("stalled", None)
        if len(hv.get("errors", [])) >= 3 and mon.get("err_run") != lr:
            if send("🟪 [PROCEDURE v3.11] ⚠️ MONITOR\nv3.11 run at %s WAT failed on %d symbols: %s. Other symbols scanned normally." % (wat(lr), len(hv["errors"]), ", ".join(hv["errors"]))):
                mon["err_run"] = lr
    except Exception as e: print("v3.11 monitor failed:", type(e).__name__)

    # Macro briefs (09 Dec 2026, Liquidity Map deleted): the scheduled brief tasks save liquidity-map/briefs/YYYY-MM-DD_HHMM_<kind>.txt;
    # each brief from today or yesterday is sent once to PcJ's chat, split under Telegram's 4096-character limit.
    bdir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "liquidity-map", "briefs")
    for fn in sorted(os.listdir(bdir)) if os.path.isdir(bdir) else []:
        k = "brief|" + fn
        if not fn.endswith(".txt") or k in sent or fn[:10] < wat(NOW - 86400, "%Y-%m-%d"): continue
        txt = open(os.path.join(bdir, fn), encoding="utf-8").read().strip(); parts = []
        while txt:
            cut = len(txt) if len(txt) <= 3800 else (txt.rfind("\n", 0, 3800) if txt.rfind("\n", 0, 3800) > 0 else 3800)
            parts.append(txt[:cut]); txt = txt[cut:].lstrip("\n")
        if parts and all(send(("📰 [MACRO BRIEF]\n" if i == 0 else "") + p_) for i, p_ in enumerate(parts)): sent[k] = NOW
    n = 0
    for s, alerts, note in res:
        for a in alerts or []:
            if a["key"] in sent: continue
            if a["stage"] == "FIRED" and not CFG["fired_alerts"]: continue
            if a["stage"] == "GET READY" and not CFG["get_ready_alerts"]: continue
            if a["stage"] == "GATE BREAK" and not CFG.get("gate_break_alerts", True): continue
            if a["stage"] == "REFERENCE" and not CFG.get("ref_models", False): continue
            if a["stage"] == "S1" and not CFG.get("s1_alerts", False): continue
            if a["stage"] in ("FIRED", "GET READY") and a["key"].split("|")[1] not in CFG.get("fired_symbols", syms): continue
            if CFG["plan_only"] and not a["plan"]: continue
            if CFG["killzone_only"] and not a["kz"] and a["stage"] != "GATE BREAK": continue
            if send(a["text"]):
                sent[a["key"]] = NOW; n += 1
                if a.get("trade") and not any(r.get("id") == a["key"] for r in LOG):
                    LOG.append(dict(a["trade"], id=a["key"], alerted=NOW, fired_wat=wat(a["trade"]["fired"], "%a %d %b %Y, %I:%M %p"),
                                    status="open", result_r=None, reason=None, exit=None, exit_wat=None))
    if problem and state.get("problem_day") != today:
        if send("⚠️ PcJ ICT scanner: " + problem + " Check the key / account in the metatraderapi.net dashboard."): state["problem_day"] = today
    live = sum(1 for s, a, nn in res if a is not None and nn == "ok")
    if not problem and (manual or (state.get("heartbeat") != today and int(wat(NOW, "%H")) >= CFG["heartbeat_hour_wat"])):
        if send("✅ PcJ ICT scanner is running — %s WAT. %d of %d symbols live, engine v%s. Alerts: ICT %s%s." % (wat(NOW, "%a %d %b %H:%M"), live, len(syms), eng.VERSION, "plan setup only" if CFG["plan_only"] else "all setup signals", " + Gate Break (v3.13 8B)" if CFG.get("gate_break_alerts", True) else "")) and not manual: state["heartbeat"] = today
    state["sent"] = {k: v for k, v in sent.items() if v > NOW - 4 * 86400}
    if LIVE:                                                                   # keep each symbol's alerts of the last 24 h (newest first, 8 max)
        old = (state.get("live") or {}).get("syms", {})
        for k_, v_ in LIVE.items():
            seen_h, keep = set(), []
            for a_ in v_["alerts"] + [x for x in old.get(k_, {}).get("alerts", []) if x.get("t", 0) >= NOW - 86400]:
                if a_["head"] not in seen_h: seen_h.add(a_["head"]); keep.append(a_)
            v_["alerts"] = keep[:8]
        state["live"] = dict(updated=NOW, syms=dict(old, **LIVE))
    state["ict_log"] = LOG
    json.dump(state, open(STATE_PATH, "w"), indent=0, sort_keys=True)
    print("scan %s WAT | symbols %d live %d | new alerts %d | %s" % (wat(NOW, "%d %b %H:%M"), len(syms), live, n, problem or "feed ok"))
    if problem: sys.exit(1)


if __name__ == "__main__":
    main()
