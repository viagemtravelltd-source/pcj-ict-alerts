#!/usr/bin/env python3
"""PcJ FTMO signals — the v3.11 scanner, filtered further for an FTMO 2-Step account.

Each 15-minute run:
  1. analyses every symbol in symbols.txt with v311_scan.analyse (same rules as the live v3.11 alerts)
  2. keeps only the setups that pass the FTMO filters in ftmo.json:
       setup type and symbol allowed · spread small against the stop · no high-impact news for either currency
       inside the blackout window · not after Friday 12:00 New York · account guards (see below)
  3. sends an "FTMO TRADE" card with the lot size for the FTMO account, then FILLED / CLOSED / CANCEL messages
  4. runs a paper copy of the FTMO account (ftmo_state.json, ftmo_trades.json): balance, day start (Prague
     midnight, as FTMO uses), trading days, phase target, and sends a daily account line and a Saturday review.
Account guards, before any new trade:
  · today's loss so far + risk of all open / pending trades + this trade  <=  daily_stop_pct   (FTMO limit 5%)
  · balance − all open risk − this trade  >=  initial × (1 − max_stop_pct)                    (FTMO limit 10%)
  · total open risk <= max_open_risk_pct · at most one trade per symbol · at most N trades per currency
  · no new trades once the phase target is reached (stop and let the minimum trading days complete)
Signals only: nothing is sent to any trading account. You place the order on FTMO yourself.
READ-ONLY on the price feed. No credentials in this file.
"""
import datetime as dt, json, os, sys, tempfile, time, urllib.request
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)                               # pcj-ict-alerts root: shared scanner code and config live there
sys.path.insert(0, ROOT); sys.argv = sys.argv[:1]
import v311_scan as V                                     # analysis rules (imports alert_scan: feed + Telegram / WhatsApp send)
A = V.A; eng = V.eng
A.LABEL = "🟨 [FTMO SIGNALS]"
F = json.load(open(os.path.join(HERE, "ftmo.json")))
STATE = os.path.join(HERE, "ftmo_state.json"); TRADES = os.path.join(HERE, "ftmo_trades.json")
NOW = V.NOW; UTC = dt.timezone.utc; PRG = ZoneInfo("Europe/Prague"); NYZ = ZoneInfo("America/New_York")
wat = V.wat
CCY = lambda s: (s[:3], s[3:6])

# optional separate Telegram chat for FTMO signals (falls back to the ICT chat)
if os.environ.get("FTMO_TG_TOKEN") and os.environ.get("FTMO_TG_CHAT_ID"):
    A.TG_T = os.environ["FTMO_TG_TOKEN"].strip(); A.TG_C = os.environ["FTMO_TG_CHAT_ID"].strip()


def money(x): return ("-$" if x < 0 else "$") + format(abs(int(round(x))), ",")


def prg_day(t): return dt.datetime.fromtimestamp(t, PRG).strftime("%Y-%m-%d")


# ------------------------------------------------------------------ news (Forex Factory weekly calendar)
def news_events(st):
    """High-impact events this week: list of (unix, currency, title). Cached for an hour in the state file."""
    c = st.get("news", {})
    if c.get("t", 0) > NOW - 3600 and "ev" in c: return c["ev"], True
    try:
        req = urllib.request.Request(F["news"]["url"], headers={"User-Agent": "Mozilla/5.0"})
        raw = json.load(urllib.request.urlopen(req, timeout=20)); ev = []
        for e in raw:
            if e.get("impact") != "High": continue
            try: t = int(dt.datetime.fromisoformat(e["date"]).timestamp())
            except Exception: continue
            ev.append((t, e.get("country", "").upper(), e.get("title", "")))
        st["news"] = {"t": NOW, "ev": ev}; return ev, True
    except Exception as e:
        print("news calendar unavailable:", type(e).__name__)
        return c.get("ev", []), bool(c.get("ev"))


def news_hit(ev, sym, a, b):
    """First high-impact event for either currency of sym between unix a and b."""
    cs = CCY(sym)
    for t, cur, title in sorted(ev):
        if a <= t <= b and cur in cs: return t, cur, title
    return None


# ------------------------------------------------------------------ paper FTMO account
def account(st, log):
    a = st.setdefault("acct", {})
    if not a:
        a.update(initial=F["account_size"], balance=F["account_size"], day=prg_day(NOW), day_start=F["account_size"],
                 days=[], phase=F["phase"], started=NOW, peak=F["account_size"], low=F["account_size"])
    d = prg_day(NOW)
    if a["day"] != d: a.update(day=d, day_start=a["balance"])
    return a


def open_risk(log):
    return sum(r["risk_usd"] for r in log if r["status"] in ("pending", "open"))


def target_pct(a): return F["targets"].get(a["phase"], 0)


def guards(a, log, sym, sg, risk_usd):
    """Return None if the trade may be taken, else the reason."""
    I = a["initial"]; orisk = open_risk(log); day_loss = max(0.0, a["day_start"] - a["balance"])
    if target_pct(a) and a["balance"] >= I * (1 + target_pct(a) / 100): return "phase target reached"
    if day_loss + orisk + risk_usd > I * F["daily_stop_pct"] / 100: return "daily loss budget (%.1f%%)" % F["daily_stop_pct"]
    if a["balance"] - orisk - risk_usd < I * (1 - F["max_stop_pct"] / 100): return "max loss budget (%.1f%%)" % F["max_stop_pct"]
    if orisk + risk_usd > I * F["max_open_risk_pct"] / 100: return "open risk cap (%.1f%%)" % F["max_open_risk_pct"]
    live = [r for r in log if r["status"] in ("pending", "open")]
    if any(r["sym"] == sym for r in live): return "already a trade on " + sym
    for c in CCY(sym):
        if sum(c in CCY(r["sym"]) for r in live) >= F["max_per_currency"]: return "%s exposure cap" % c
    return None


def card(R, s, risk_usd, lots, a, news_ok):
    side = "BUY" if s["sg"] == 1 else "SELL"; I = a["initial"]
    tps = " · ".join("TP%d %s (%.1fR)" % (i + 1, V.px(t), abs(t - s["entry"]) / s["risk"]) for i, t in enumerate(s["T"]))
    mg = "Close all at TP1" if len(s["T"]) == 1 else "Close 40% / 35% / 25% at TP1 / TP2 / TP3, stop to entry after TP1"
    prog = (a["balance"] - I) / I * 100; tgt = target_pct(a)
    L = ["\U0001F3C6 FTMO TRADE — %s LIMIT %s (%s)" % (side, R["sym"], s["kind"]),
         "%s limit %s · Stop %s" % ("Buy" if s["sg"] == 1 else "Sell", V.px(s["entry"]), V.px(s["stop"])), tps,
         "Risk %.2f%% = %s → %s lots on the %s account" % (risk_usd / I * 100, money(risk_usd), ("%.2f" % lots) if lots >= 0.01 else "below 0.01", money(I)),
         mg + " · Cancel if not filled by %s WAT" % wat(s["exp"]),
         "D1 %s · W1 %s · conviction %s%s" % (R["tD"], R["tW"], R["conv"], (" · " + s["zone"]) if s.get("zone") else ""),
         "Account (paper): %s (%+.2f%%%s) · day %s · open risk %.2f%%" % (money(a["balance"]), prog, (" of %d%% target" % tgt) if tgt else "",
                                                                         money(a["balance"] - a["day_start"]), (open_risk_cache[0] + risk_usd) / I * 100),
         ("News: no high-impact %s news in the next %d h; a pending order gets a CANCEL alert %d min before any" % ("/".join(CCY(R["sym"])), F["news"]["before_min"] // 60, F["news"]["cancel_before_min"])) if news_ok else "News: calendar not available, check it yourself",
         "Spreads differ on FTMO: if the FTMO price is far from these levels, skip the trade.",
         "Rule-based signal, paper-tested only. Not financial advice."]
    return "\n".join(L)


open_risk_cache = [0.0]


def main():
    if F.get("paused"):
        print("FTMO signals paused (ftmo.json \"paused\": true): nothing scanned or sent"); return
    try: st = json.load(open(STATE))
    except Exception: st = {}
    try: log = json.load(open(TRADES))
    except Exception: log = []
    sent = st.setdefault("sent", {}); n = 0
    def push(key, text):
        nonlocal n
        if key in sent: return False
        if A.send(text): sent[key] = NOW; n += 1; return True
        return False
    if not (A.KEY and A.UID): print("MT_API_KEY / MT_ACCOUNT_ID are not set"); sys.exit(1)
    a = account(st, log); ev, news_ok = news_events(st)
    u = dt.datetime.fromtimestamp(NOW, UTC); ny = dt.datetime.fromtimestamp(NOW, NYZ)
    weekend = u.weekday() == 5 or (u.weekday() == 4 and u.hour >= 21) or (u.weekday() == 6 and u.hour < 22)
    syms = [l.strip().upper() for l in open(os.path.join(HERE, "symbols.txt")) if l.strip() and not l.startswith("#")]
    out = []; notes = []
    fd, A.HDR = tempfile.mkstemp(); os.write(fd, ("x-api-key: " + A.KEY).encode()); os.close(fd); os.chmod(A.HDR, 0o600)
    try:
        if not weekend:
            for s in syms:
                try: R, note = V.analyse(s)
                except Exception as e: R, note = None, "error " + type(e).__name__
                if R: out.append(R)
                elif note != "ok": notes.append((s, note))
    finally:
        os.remove(A.HDR)
    for R in out:
        s = R["sym"]
        # ---- tracked trades: fills, closes, news cancels, expiry
        V.resolve(log, R)
        for r in log:
            if r["sym"] != s: continue
            if r.pop("_new_fill", False):
                push("F|" + r["id"], "\U0001F7E3 FTMO FILLED — %s %s at %s (%s WAT)\nStop %s · targets %s · risk %s" % (
                    "BUY" if r["sg"] == 1 else "SELL", s, V.px(r["entry"]), r["filled_wat"], V.px(r["stop"]), " / ".join(V.px(t) for t in r["T"]), money(r["risk_usd"])))
            if r["status"] == "pending":
                h = news_hit(ev, s, NOW, NOW + F["news"]["cancel_before_min"] * 60)
                if h:
                    r["status"] = "cancelled"; r["reason"] = "news"
                    push("C|" + r["id"], "❌ FTMO CANCEL — delete the %s %s limit at %s\nHigh-impact news: %s %s at %s WAT" % (
                        "buy" if r["sg"] == 1 else "sell", s, V.px(r["entry"]), h[1], h[2], wat(h[0], "%H:%M")))
            if r["status"] == "expired" and not r.get("told"):
                r["told"] = True
                push("X|" + r["id"], "⌛ FTMO EXPIRED — delete the unfilled %s %s limit at %s" % ("buy" if r["sg"] == 1 else "sell", s, V.px(r["entry"])))
            if r["status"] == "closed" and not r.get("booked"):
                r["booked"] = True; pnl = r["result_r"] * r["risk_usd"]; a["balance"] += pnl; r["pnl"] = round(pnl, 2)
                d = prg_day(r["filled"])
                if d not in a["days"]: a["days"].append(d)
                a["peak"] = max(a["peak"], a["balance"]); a["low"] = min(a["low"], a["balance"])
                push("Z|" + r["id"], "%s FTMO CLOSED — %s %s %+.2fR (%s) = %s\nAccount (paper): %s (%+.2f%%) · trading days %d" % (
                    "✅" if pnl > 0 else "\U0001F53B", "BUY" if r["sg"] == 1 else "SELL", s, r["result_r"], r["reason"], money(pnl),
                    money(a["balance"]), (a["balance"] - a["initial"]) / a["initial"] * 100, len(a["days"])))
    # ---- new setups through the FTMO filters
    for R in out:
        s = R["sym"]
        if ny.weekday() == 4 and ny.hour >= 12: break
        for x in R["setups"]:
            key = "S|%s|%d|%d" % (s, x["fvg"]["t"], x["sg"])
            if key in sent or x["kind"] not in F["kinds"]: continue
            why = None
            if R["spread"] / x["risk"] > F["max_spread_of_risk"]: why = "spread %.0f%% of the stop" % (100 * R["spread"] / x["risk"])
            elif F["sessions_utc"] and not (F["sessions_utc"][0] <= dt.datetime.fromtimestamp(NOW, UTC).hour < F["sessions_utc"][1]): why = "outside session"
            else:
                h = news_hit(ev, s, NOW - F["news"]["after_min"] * 60, x["exp"] + F["news"]["after_min"] * 60) if F["news"]["block_until_expiry"] else \
                    news_hit(ev, s, NOW - F["news"]["after_min"] * 60, NOW + F["news"]["before_min"] * 60)
                if h: why = "news %s %s" % (h[1], h[2])
            rp = F["risk_pct"].get(x["kind"], 0.5); risk_usd = a["initial"] * rp / 100
            if not why: why = guards(a, log, s, x["sg"], risk_usd)
            if why:
                sent[key] = NOW; st.setdefault("skipped", []).append([NOW, s, x["kind"], why]); continue
            open_risk_cache[0] = open_risk(log)
            ticks = x["risk"] / R["tick"]; lots = int(risk_usd / (ticks * R["tickv"]) * 100) / 100 if ticks and R["tickv"] else 0
            if push(key, card(R, x, risk_usd, lots, a, news_ok)):
                log.append(dict(id=key, sym=s, sg=x["sg"], kind=x["kind"], entry=x["entry"], stop=x["stop"], risk=x["risk"], T=x["T"],
                                rp=rp, risk_usd=risk_usd, lots=lots, exp=x["exp"], created=NOW, status="pending", result_r=None, reason=None))
    # ---- Friday: close open trades before the weekend (FTMO Standard accounts may not hold over the weekend)
    if u.weekday() == 4 and u.hour >= F.get("friday_close_alert_utc", 20):
        live = [r for r in log if r["status"] in ("pending", "open")]
        if live:
            push("W|" + A.wat(NOW, "%Y-%m-%d"), "\u23F0 FTMO WEEKEND — close open trades and delete pending orders before the Friday close:\n" + "\n".join(
                "%s %s %s at %s" % (r["sym"], "buy" if r["sg"] == 1 else "sell", "position" if r["status"] == "open" else "pending limit", V.px(r["entry"])) for r in live))
    # ---- phase status, daily line, Saturday review
    I = a["initial"]; tgt = target_pct(a)
    if a["balance"] <= I * (1 - F["ftmo_max_loss_pct"] / 100) and not a.get("breached"):
        a["breached"] = "max loss"; push("B|max", "⛔ FTMO PAPER ACCOUNT BREACHED the %d%% max loss. Review before trading on." % F["ftmo_max_loss_pct"])
    if a["day_start"] - a["balance"] >= I * F["ftmo_daily_loss_pct"] / 100 and a.get("breach_day") != a["day"]:
        a["breach_day"] = a["day"]; push("B|day|" + a["day"], "⛔ FTMO PAPER ACCOUNT hit the %d%% daily loss on %s." % (F["ftmo_daily_loss_pct"], a["day"]))
    if tgt and a["balance"] >= I * (1 + tgt / 100) and not a.get("target_hit"):
        a["target_hit"] = NOW
        push("T|" + a["phase"], "\U0001F389 FTMO %s TARGET REACHED (paper): %s, +%.2f%% · trading days %d of 4 minimum.\nNo new FTMO trades until you set the next phase in ftmo.json." % (
            a["phase"].upper(), money(a["balance"]), (a["balance"] - I) / I * 100, len(a["days"])))
    hw = int(A.wat(NOW, "%H"))
    if hw == F["daily_report_hour_wat"] and st.get("daily_day") != A.wat(NOW, "%Y-%m-%d") and not weekend:
        live = [r for r in log if r["status"] in ("pending", "open")]
        if A.send("\U0001F4CB FTMO DAILY (paper) — %s\nBalance %s (%+.2f%%%s) · today %s · trading days %d\nOpen / pending: %s\nRoom today: %s of the %.1f%% stop · open risk %.2f%%" % (
                A.wat(NOW, "%a %d %b"), money(a["balance"]), (a["balance"] - I) / I * 100, (" of %d%%" % tgt) if tgt else "", money(a["balance"] - a["day_start"]), len(a["days"]),
                ", ".join("%s %s (%s)" % (r["sym"], "buy" if r["sg"] == 1 else "sell", r["status"]) for r in live) or "none",
                money(I * F["daily_stop_pct"] / 100 - max(0, a["day_start"] - a["balance"]) - open_risk(log)), F["daily_stop_pct"], open_risk(log) / I * 100)):
            st["daily_day"] = A.wat(NOW, "%Y-%m-%d")
    if u.weekday() == 5 and hw >= 7 and st.get("review_day") != A.wat(NOW, "%Y-%m-%d"):
        c = [r for r in log if r["status"] == "closed"]; wk = [r for r in c if r["filled"] >= NOW - 7 * 86400]
        pnl = sum(r.get("pnl", 0) for r in wk); sk = [x for x in st.get("skipped", []) if x[0] >= NOW - 7 * 86400]
        reasons = {}
        for x in sk: k = x[3].split(" (")[0].split(" ")[0] if not x[3].startswith("news") else "news"; reasons[k] = reasons.get(k, 0) + 1
        if A.send("\U0001F4CA FTMO WEEKLY REVIEW (paper) — week to %s\nTrades closed %d · wins %d · %s · %+.2fR\nBalance %s (%+.2f%% since start) · lowest %s · trading days %d\nSkipped setups: %s\nFilled signals only count. Not financial advice." % (
                A.wat(NOW, "%d %b"), len(wk), sum(r["result_r"] > 0 for r in wk), money(pnl), sum(r["result_r"] for r in wk), money(a["balance"]),
                (a["balance"] - I) / I * 100, money(a["low"]), len(a["days"]), ", ".join("%s %d" % kv for kv in sorted(reasons.items())) or "none")):
            st["review_day"] = A.wat(NOW, "%Y-%m-%d")
    st["sent"] = {k: v for k, v in sent.items() if v > NOW - 14 * 86400}
    st["skipped"] = [x for x in st.get("skipped", []) if x[0] > NOW - 14 * 86400]
    json.dump(st, open(STATE, "w"), indent=0, sort_keys=True); json.dump(log[-2000:], open(TRADES, "w"), indent=1)
    print("FTMO scan %s WAT | %d analysed | alerts %d | balance %s | news %s | %s" % (A.wat(NOW, "%d %b %H:%M"), len(out), n, money(a["balance"]), "ok" if news_ok else "UNAVAILABLE", notes))


if __name__ == "__main__":
    main()
