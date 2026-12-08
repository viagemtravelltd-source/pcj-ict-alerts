#!/usr/bin/env python3
"""PcJ Trading Intelligence - ICT plan-setup alert scanner (engine v2.4).

Runs the plan setup from pcj_ict_engine.py across symbols.txt and sends Telegram alerts:
  GET READY  an H1 bar raided a level inside a D1 / H4 array and closed back (with the bias, W1 agrees)
  FIRED      the 15m CHoCH closed after that raid: entry, stop, target (config fired_rmult, R multiple)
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
LOG_PATH = os.path.join(HERE, "ict_alerts.json")          # paper-trade log of every FIRED / Gate Break FILLED alert sent
LOG = []
BASE = "https://app.metatraderapi.net"
KEY = os.environ.get("MT_API_KEY", "").strip(); UID = os.environ.get("MT_ACCOUNT_ID", "").strip()
TG_T = os.environ.get("TG_BOT_TOKEN", "").strip(); TG_C = os.environ.get("TG_CHAT_ID", "").strip()
WA_P = os.environ.get("WA_PHONE", "").strip().replace(" ", ""); WA_K = os.environ.get("WA_APIKEY", "").strip()
NOW = int(time.time()); HDR = None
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


def gb_text(sym, r, stage, spread):
    """Telegram text for the Gate Break plan (procedure v3.13, 8B)."""
    sg = r["sg"]; side = "SELL" if sg == -1 else "BUY"; D0, Dm = r["D0"], r["Dm"]
    gname = "Bear Gate (PDL)" if sg == -1 else "Bull Gate (PDH)"; f = r["fill"]
    sweep = ("D0 high %s swept D-1 high %s and closed back below" % (px(D0["h"]), px(Dm["h"])) if sg == -1 else
             "D0 low %s swept D-1 low %s and closed back above" % (px(D0["l"]), px(Dm["l"])))
    lo, hi = sorted(r["box"][:2])
    ev = CFG["gate_break_evidence"].get(sym, CFG["gate_break_evidence"]["default"])
    L = (["⭐ TOP SETUP — one of the strongest-tested groups (backtest PF about 1.3 or better)"] if stage == "C" else []) + [("\U0001F7E1 GATE BREAK \u2014 GET READY: " if stage == "R" else "GATE BREAK CONFIRMED \u2014 why: " if stage == "C" else "\U0001F7E3 GATE BREAK \u2014 FILLED: ") + side + " " + sym,
         "Sweep bias %s: %s" % (r["bias"], sweep),
         "%s %s broken by M15 close at %s WAT" % (gname, px(r["gate"]), wat(r["conf_t"]))]
    if stage == "R" and "cstate" in r:
        L += ["Displacement %.1f x ATR15 · now: %s" % (r["X"] or 0, r["cstate"]),
              "No limit order. Wait for the CONFIRMED alert: price retests %s, then an M15 close back %s the retest pullback" % (px(r["gate"]), "above" if sg == 1 else "below"),
              "Then: entry at that close, stop beyond the retest %s + 0.5 x ATR15, target %.0fR" % ("low" if sg == 1 else "high", CFG.get("gate_break_rmult", 3.0)),
              "Plan dead on an M15 close back %s %s (reclaim) or a touch of the opposite gate %s" % ("below" if sg == 1 else "above", px(r["gate"] + sg * -0.5 * r["atr15"]), px(r["opp"]))]
    elif stage == "C":
        c_ = r["ctrade"]
        L.insert(1 if L[0].startswith("\u2b50") else 0, "%s %s %s NOW at market \u2248 %s \u00b7 SL %s \u00b7 TP %s (%.0fR)" % ("\U0001F7E2" if sg == 1 else "\U0001F534", side, sym, px(c_["entry"]), px(c_["stop"]), px(c_["tp"]), c_["tpR"]))
        L += ["Retest of the gate at %s WAT · M15 confirmation close at %s WAT %s the pullback %s %s" % (wat(c_["retest_t"]), wat(c_["e"]), "above" if sg == 1 else "below", "high" if sg == 1 else "low", px(c_["pull"])),
              "Entry %s · Stop %s (beyond the retest %s) · Target %s = %.0fR" % (px(c_["entry"]), px(c_["stop"]), "low" if sg == 1 else "high", px(c_["tp"]), c_["tpR"]),
              "Out on an M15 close beyond the opposite gate %s, or at the next day open" % px(r["opp"])]
    elif stage == "R":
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
        q = api("GetQuote", symbol=bs); spread = (q["ask"] - q["bid"]) if isinstance(q, dict) and q.get("ask") and q.get("bid") else 0.0
        ev = CFG["evidence"].get(sym, CFG["evidence"]["default"]); out = []; fired = set()
        try:                                                                   # watchlist summary (sent twice a day by main)
            x = E.bias(NOW); px_ = (q["ask"] + q["bid"]) / 2 if isinstance(q, dict) and q.get("bid") else M15[-1]["c"]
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
            plan = al and w1 and htf
            txt = "\n".join([("\U0001F7E2 FIRED — BUY " if g["side"] == 1 else "\U0001F534 FIRED — SELL ") + sym,
                             "MEETS EVERY PLAN CONDITION" if plan and kz else "Plan setup, outside the killzones" if plan else "NOT the plan setup (see checks)",
                             "Raid: %s of %s %s" % ("sell-side" if g["side"] == 1 else "buy-side", eng.LVN[g["kind"]], px(g["level"])),
                             "Entry %s · Stop %s · Target %s (%gR) → close 100%%" % (px(g["entry"]), px(g["stop"]), px(g["tgt"]), rm),
                             "15m CHoCH closed %s WAT · %s" % (wat(b["e"]), SES.get(ses, ses)),
                             checks(al, w1, htf, kz), "Status: " + st, ev, CFG.get("fired_evidence", ""), "Engine rule on closed bars. Not financial advice."])
            out.append(dict(key="F|%s|%d" % (sym, b["t"]), stage="FIRED", plan=plan, kz=kz, text=txt,
                            trade=None if st != "open" else dict(sym=sym, kind="ICT plan" if plan else "ICT other", sg=g["side"], fired=b["e"], entry=g["entry"],
                                                                stop=g["stop"], target=g["tgt"], spread=spread, plan=plan, kz=kz, w1=w1, htf=htf, with_bias=al)))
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
                ses = eng.session(NOW); kz = ses in eng.KZ; plan = al and w1 and htf
                ext = b["l"] if sg == 1 else b["h"]
                txt = "\n".join(["\U0001F7E1 GET READY — possible %s %s" % ("BUY" if sg == 1 else "SELL", sym),
                                 "H1 raid of %s %s closed back at %s WAT" % (eng.LVN[kind], px(L), wat(b["e"])),
                                 "Waiting for: a %s 15m CHoCH close before %s WAT" % ("bullish" if sg == 1 else "bearish", wat(b["e"] + 40 * 900)),
                                 "Stop would sit near %s (raid extreme + 0.15 x H1 ATR)" % px(ext - sg * 0.15 * E.atr_h1[k]),
                                 "Void if an H1 bar closes %s %s" % ("below" if sg == 1 else "above", px(L)),
                                 checks(al, w1, htf, kz), ev, "No entry yet. Not financial advice."])
                out.append(dict(key="R|%s|%d|%s" % (sym, b["t"], side), stage="GET READY", plan=plan, kz=kz, text=txt))
        if CFG.get("ref_models", False) and sym in CFG.get("ref_symbols", ["XAUUSD"]):
            # ICT reference models (section 9): Money Candle C3 · PDL / PDH sweep reversal · Turtle Soup — H1 close entry, 2R,
            # skipped when the H4 trend is against. Backtest 08 Dec 2026 (~17 months, H4 filter): gold Money Candle C3 352 trades PF 1.32,
            # PDL / PDH sweep 64 PF 1.68, Turtle Soup 235 PF 1.19, positive in both halves; on the other 12 ICT instruments PF 0.88-0.96 -> gold only.
            REF_EV = {"Money Candle C3": "352 trades, PF 1.32", "PDL / PDH sweep reversal": "64 trades, PF 1.68", "Turtle Soup": "235 trades, PF 1.19"}
            REF_RULE = {"Money Candle C3": "H1: a counter candle, then a candle that takes the last 5 bars' extreme, then a close back beyond it",
                        "PDL / PDH sweep reversal": "H1 swept the previous day's low / high, closed back inside, then closed beyond the sweep bar's extreme",
                        "Turtle Soup": "H1 took the last confirmed H1 swing, closed back inside, then closed beyond the raid bar's extreme"}
            names, rs = E.ref_signals(); h4tr = (eng.structure([x for x in E.comp["H4"] if x["e"] <= NOW])[0] or [None])[-1]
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
                                        trade=dict(sym=sym, kind="Ref: " + mname, sg=g["side"], fired=H1[j]["e"], entry=g["entry"], stop=g["stop"], target=g["tgt"],
                                                   spread=spread, plan=False, kz=kz_, w1=None, htf=None, with_bias=None)))
        if CFG.get("gate_break_alerts", True) and sym in CFG.get("gate_break_symbols", [sym]):
            if spread > 0:                            # confirmed-retest Gate Break: no limit order, a signal only after the M15 confirmation close
                a15 = eng.atr14(M15); ds = gb.belong_day(E, NOW); RM = CFG.get("gate_break_rmult", 3.0)
                r = gb.evaluate_confirm(E, ds, NOW, spread, a15, [b["t"] for b in M15], RM)
                if r and r["bias"] != "NONE" and r.get("valid_t"):
                    if r["cstate"] in ("waiting for retest", "retest: waiting for M15 confirmation"):
                        out.append(dict(key="GB-R|%s|%d|%d" % (sym, ds, r["conf_t"]), stage="GATE BREAK", plan=True, kz=True, text=gb_text(sym, r, "R", spread)))
                    c_ = r.get("ctrade")
                    if c_ and c_["e"] >= NOW - CFG["fired_lookback_minutes"] * 60:
                        out.append(dict(key="GB-C|%s|%d" % (sym, ds), stage="GATE BREAK", plan=True, kz=True, text=gb_text(sym, r, "C", spread),
                                        trade=dict(sym=sym, kind="Gate Break", sg=r["sg"], fired=c_["e"], entry=c_["entry"], stop=c_["stop"], target=c_["tp"],
                                                   spread=0.0, plan=True, kz=True, ds=ds, gb="confirm") if c_.get("status") == "open" else None))
                for rec in LOG:                       # Gate Break paper trades: scored by the playbook's own rules
                    if rec["status"] == "open" and rec["sym"] == sym and rec["kind"] == "Gate Break":
                        if rec.get("gb") == "confirm":
                            rr = gb.evaluate_confirm(E, rec["ds"], NOW, spread, a15, [b["t"] for b in M15], RM); f2 = rr and rr.get("ctrade")
                        else:
                            rr = gb.evaluate(E, rec["ds"], NOW, spread, a15, [b["t"] for b in M15]); f2 = rr and rr.get("fill")
                        if f2 and f2["status"] != "open":
                            rec.update(status="closed", result_r=round(f2["R"], 2), reason=f2["status"], exit=f2["exit_t"],
                                       exit_wat=wat(f2["exit_t"], "%a %d %b %Y, %I:%M %p") if f2.get("exit_t") else None)
        return sym, out, "ok"
    except Exception as e:
        return sym, None, "error: %s" % type(e).__name__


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


def scorecard():
    """Saturday: the week's ICT paper results and running totals."""
    d = dt.datetime.fromtimestamp(NOW, dt.timezone.utc); mon = d.replace(hour=0, minute=0, second=0, microsecond=0) - dt.timedelta(days=d.weekday())
    wk = [r for r in LOG if r["fired"] >= mon.timestamp()]
    def line(rs):
        c = [r for r in rs if r["status"] == "closed"]; R = [r["result_r"] for r in c]
        if not c: return "%d alerted, 0 closed" % len(rs)
        pos = sum(x for x in R if x > 0); neg = -sum(x for x in R if x < 0)
        return "%d alerted · %d closed · %d wins · %+.2fR · avg %+.2fR%s" % (len(rs), len(c), sum(x > 0 for x in R), sum(R), sum(R) / len(c), " · PF %.2f" % (pos / neg) if neg else "")
    L = ["📊 PcJ ICT · WEEKLY PAPER SCORECARD · week of %s" % mon.strftime("%d %b %Y"), "All alerts: " + line(wk)]
    for k in ("ICT plan", "ICT other", "Gate Break", "Ref: Money Candle C3", "Ref: PDL / PDH sweep reversal", "Ref: Turtle Soup"):
        rs = [r for r in wk if r["kind"] == k]
        if rs: L.append("  %s: %s" % (k, line(rs)))
    L.append("Running totals (all weeks):")
    for k in ("ICT plan", "ICT other", "Gate Break", "Ref: Money Candle C3", "Ref: PDL / PDH sweep reversal", "Ref: Turtle Soup"):
        c = [r for r in LOG if r["kind"] == k and r["status"] == "closed"]
        if c: L.append("  %s: %d closed · %+.2fR · avg %+.2fR" % (k, len(c), sum(r["result_r"] for r in c), sum(r["result_r"] for r in c) / len(c)))
    for r in [r for r in wk if r["status"] == "closed"][-8:]:
        L.append("  %s %s %s → %+.2fR (%s)" % (r["sym"], r["kind"], "BUY" if r["sg"] == 1 else "SELL", r["result_r"], r["reason"]))
    L.append("Paper results, engine rules. Log: ict_alerts.json. Not financial advice.")
    return "\n".join(L)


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


LABEL = "🟦 [ICT v2.4]"          # the first line of every message from this scanner; v3.11 and FTMO set their own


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
    L += ["━━━━━━━━━━━━━━━━", "Plan = bias + W1 agree + HTF array at the raid, inside the London (08:00–11:00 WAT) or NY AM (13:00–16:00 WAT) killzone (winter times). "
          + ("Gold Gate Break is on." if gb_on else ""), "Context only — not a trade signal. Not financial advice."]
    return "\n".join(L)


def main():
    global HDR
    if CFG.get("ict_paused"):
        print("ICT v2.4 paused (config.json ict_paused: true): nothing scanned or sent"); return
    try: state = json.load(open(STATE_PATH))
    except Exception: state = {}
    sent = state.setdefault("sent", {}); today = wat(NOW, "%Y-%m-%d"); manual = False
    try: LOG.extend(json.load(open(LOG_PATH)))
    except Exception: pass        # shifts restart themselves, so the heartbeat is once a day only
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
    n = 0
    for s, alerts, note in res:
        for a in alerts or []:
            if a["key"] in sent: continue
            if a["stage"] == "FIRED" and not CFG["fired_alerts"]: continue
            if a["stage"] == "GET READY" and not CFG["get_ready_alerts"]: continue
            if a["stage"] == "GATE BREAK" and not CFG.get("gate_break_alerts", True): continue
            if a["stage"] == "REFERENCE" and not CFG.get("ref_models", False): continue
            if CFG["plan_only"] and not a["plan"]: continue
            if CFG["killzone_only"] and not a["kz"] and a["stage"] != "GATE BREAK": continue
            if send(a["text"]):
                sent[a["key"]] = NOW; n += 1
                if a.get("trade"): LOG.append(dict(a["trade"], id=a["key"], alerted=NOW, fired_wat=wat(a["trade"]["fired"], "%a %d %b %Y, %I:%M %p"),
                                                   status="open", result_r=None, reason=None, exit=None, exit_wat=None))
    if problem and state.get("problem_day") != today:
        if send("⚠️ PcJ ICT scanner: " + problem + " Check the key / account in the metatraderapi.net dashboard."): state["problem_day"] = today
    live = sum(1 for s, a, nn in res if a is not None and nn == "ok")
    if not problem and (manual or (state.get("heartbeat") != today and int(wat(NOW, "%H")) >= CFG["heartbeat_hour_wat"])):
        if send("✅ PcJ ICT scanner is running — %s WAT. %d of %d symbols live, engine v%s. Alerts: ICT %s%s." % (wat(NOW, "%a %d %b %H:%M"), live, len(syms), eng.VERSION, "plan setup only" if CFG["plan_only"] else "all setup signals", " + Gate Break (v3.13 8B)" if CFG.get("gate_break_alerts", True) else "")) and not manual: state["heartbeat"] = today
    if dt.datetime.fromtimestamp(NOW, eng.NY).weekday() == 5 and int(wat(NOW, "%H")) >= 7 and state.get("scorecard_day") != today:
        if send(scorecard()): state["scorecard_day"] = today
    json.dump(LOG[-3000:], open(LOG_PATH, "w"), indent=1)
    state["sent"] = {k: v for k, v in sent.items() if v > NOW - 4 * 86400}
    json.dump(state, open(STATE_PATH, "w"), indent=0, sort_keys=True)
    print("scan %s WAT | symbols %d live %d | new alerts %d | %s" % (wat(NOW, "%d %b %H:%M"), len(syms), live, n, problem or "feed ok"))
    if problem: sys.exit(1)


if __name__ == "__main__":
    main()
