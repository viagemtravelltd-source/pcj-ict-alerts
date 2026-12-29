"""Automatic execution of ICT FIRED signals on PcJ's prop-firm MT5 account (10 Dec 2026).
Connection: the prop account is added in the metatraderapi.net dashboard (same API key as the scanners); its account id is the
GitHub secret PROP_MT_ACCOUNT_ID. Nothing here ever touches the data account (MT_ACCOUNT_ID).
Called by alert_scan.py right after a FIRED card is sent (never for a card held for news). Places ONE market order with the
card's stop and target, sized to risk `risk_pct` of the balance at the live price, after these guards:
  · config prop.enabled and not prop.paused; instrument in prop.symbols (default: fired_symbols)
  · daily loss: equity above day-start balance - daily_loss_pct (default 4%; firms usually allow 5%)
  · total loss: equity above the first balance seen - max_loss_pct (default 8%; firms usually allow 10%) — trips the kill switch
  · at most max_open (default 3) positions from this system, none already open on the instrument
  · price still on the right side: reward to the card's target >= min_rr (default 1.5) x risk from the live price
  · volume within the symbol's min / step / max, and at most max_lots
Every decision is reported to PcJ's chat. Idempotent: the same card is never sent twice (clientOrderId)."""
import datetime as dt, hashlib, json, os

PROP_ID = os.environ.get("PROP_MT_ACCOUNT_ID", "").strip()
if not PROP_ID:                                   # fallback (10 Dec 2026): the account UUID in config.json prop.account_id. A UUID alone cannot
    try:                                          # trade: every call also needs MT_API_KEY, which stays a GitHub secret.
        PROP_ID = (json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"))).get("prop", {}).get("account_id") or "").strip()
    except Exception: PROP_ID = ""
# FundedNext Stellar limits (daily %, max %) from fundednext.com/general-rules, 10 Dec 2026; the guards stop at 80% of each.
PLANS = {"stellar_2step": (5.0, 10.0), "stellar_1step": (3.0, 6.0), "stellar_lite": (4.0, 8.0), "stellar_instant": (None, 6.0),
         # FTMO (ftmo.com FAQ, 10 Dec 2026): daily floor = balance at midnight CE(S)T - X% of the initial capital; 2-Step max loss static
         # 10% of initial; 1-Step max loss 10% trailing the highest midnight balance (end of day).
         "ftmo_2step": (5.0, 10.0), "ftmo_1step": (3.0, 10.0)}
TRAILING = {"ftmo_1step"}


def notify(text, label="🤖 [FTMO]\n"):
    """FTMO-only messages to PcJ's chat (18 Dec 2026: every other signal alert is paused; FTMO order / skip / progress notices still go out).
    Uses FTMO_TG_TOKEN / FTMO_TG_CHAT_ID (set in the workflows from the TG_* secrets); prints only when they are blank."""
    import urllib.parse, urllib.request
    tok, chat = os.environ.get("FTMO_TG_TOKEN", "").strip(), os.environ.get("FTMO_TG_CHAT_ID", "").strip()
    try:   # 29 Dec 2026: PcJ "pause all alert" -> config.json "pcj_alerts_paused" mutes this channel (GitHub and Railway alike)
        if json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "config.json"))).get("pcj_alerts_paused"): tok = ""
    except Exception: pass
    text = os.environ.get("ALERT_TAG", "") + label + text   # ALERT_TAG: set on Railway while it runs beside GitHub (28 Dec 2026 comparison)
    if not (tok and chat): print("--- FTMO notice (not sent: FTMO_TG_* blank) ---\n" + text); return False
    try:
        d = urllib.parse.urlencode(dict(chat_id=chat, text=text[:4000], disable_web_page_preview="true")).encode()
        r = json.load(urllib.request.urlopen(urllib.request.Request("https://api.telegram.org/bot%s/sendMessage" % tok, data=d), timeout=30))
        return bool(r.get("ok"))
    except Exception as e:
        print("FTMO telegram send failed:", type(e).__name__, getattr(e, "code", "")); return False


def server_offset(now, firm="FTMO"):
    """Hour offset of the firm's daily reset clock: FTMO = Prague CE(S)T (UTC+1 / +2), FundedNext = server GMT+2 / +3;
    summer time from the last Sunday of March to the last Sunday of October."""
    y = dt.datetime.fromtimestamp(now, dt.timezone.utc).year
    last_sun = lambda m: max(d for d in (dt.datetime(y, m, k, 1, tzinfo=dt.timezone.utc) for k in range(25, 32)) if d.weekday() == 6)
    summer = last_sun(3).timestamp() <= now < last_sun(10).timestamp()
    return (2 if summer else 1) if firm.upper().startswith("FTMO") else (3 if summer else 2)


def limits(C):
    d, m = PLANS.get(C.get("plan", ""), (None, None))
    dl = C.get("daily_loss_pct") or (round(0.8 * d, 2) if d else 4.0); ml = C.get("max_loss_pct") or (round(0.8 * m, 2) if m else 8.0)
    return dl, ml
MAGIC = 24120
ALIASES = {"USTEC": ["USTEC", "US100", "NAS100", "NDX100", "US100.cash", "USTECm"], "BTCUSD": ["BTCUSD", "BTCUSD.", "BTCUSDm"],
           "XAUUSD": ["XAUUSD", "GOLD"], "XAGUSD": ["XAGUSD", "SILVER"], "USOIL": ["USOIL", "XTIUSD", "WTI", "USOIL.cash"]}


def _find(d, names, default=None):
    """First numeric value for any of `names` anywhere in a nested dict."""
    if isinstance(d, dict):
        for k, v in d.items():
            if k in names and isinstance(v, (int, float)): return v
        for v in d.values():
            r = _find(v, names, None)
            if r is not None: return r
    return default


def _api(A, ep, **q): return A.api(ep, _acct=PROP_ID, **q)


def _symbol(A, P, sym):
    cache = P.setdefault("symbols", {})
    if sym in cache: return cache[sym]
    cands = ([P.get("symbol_map", {}).get(sym)] if P.get("symbol_map", {}).get(sym) else []) + [sym + P.get("suffix", "")] + ALIASES.get(sym, [sym]) + [sym + x for x in ("m", ".r", ".pro", ".raw", ".cash", "+")]
    for c in cands:
        p = _api(A, "SymbolParams", symbol=c)
        if isinstance(p, dict) and p.get("symbolInfo"): cache[sym] = c; return c
    return None


def progress(A, CFG, state, now):
    """Every ICT scan: track the account towards the FTMO 1-Step target (+10% of the initial capital, all positions closed,
    best day <= 50% of the total profit). Notifies once when it is passed and pauses new prop trades (prop.target_pause), and
    once when the target is reached but the best-day rule still needs more trading days. Returns a list of messages."""
    C = CFG.get("prop", {}); out = []
    if not C.get("enabled") or not PROP_ID: return out
    P = state.setdefault("prop", {}); ini = C.get("initial_balance") or P.get("initial")
    acc = _api(A, "AccountSummary"); bal, eq = _find(acc, ("balance",)), _find(acc, ("equity",))
    if not bal or not ini: return out
    day = dt.datetime.fromtimestamp(now, dt.timezone(dt.timedelta(hours=server_offset(now, C.get("firm", "FTMO"))))).strftime("%Y-%m-%d")
    D = P.setdefault("daily", {}); last = P.get("track_day")
    if last != day:                                                              # close the previous day's result (balance based)
        if last and P.get("track_start") is not None: D[last] = round(bal - P["track_start"], 2)
        P["track_day"], P["track_start"] = day, bal
    today = bal - P["track_start"]; days = dict(D, **{day: round(today, 2)})
    profit = bal - ini; target = ini * C.get("target_pct", 10.0) / 100
    best = max([v for v in days.values() if v > 0] or [0]); pos_total = sum(v for v in days.values() if v > 0)
    best_ok = pos_total <= 0 or best <= 0.5 * pos_total
    if profit >= target:
        op = _api(A, "OpenedOrders"); open_n = len(op) if isinstance(op, list) else -1
        if open_n == 0 and best_ok and not P.get("passed"):
            P["passed"] = day
            if C.get("target_pause", True): P["killed"] = "target reached on %s — paused so the result is kept" % day
            out.append("🏆 FTMO %s PASSED — balance %s (+%s, %.2f%%), target +%s reached with all positions closed; best day %s = %.0f%% of profit (max 50%%). "
                       "New prop trades are PAUSED so the pass is kept: check the FTMO dashboard, then tell me when the next account is ready." %
                       ({"ftmo_1step": "1-STEP", "ftmo_2step": "2-STEP"}.get(C.get("plan"), C.get("plan", "")), format(round(bal, 2), ","), format(round(profit, 2), ","), profit / ini * 100,
                        format(round(target), ","), format(round(best, 2), ","), (best / pos_total * 100) if pos_total else 0))
        elif not best_ok and P.get("bestday_note") != day:
            P["bestday_note"] = day
            out.append("🎯 FTMO profit target reached (+%s, %.2f%%) but the best-day rule is not met yet: best day %s is %.0f%% of profit (max 50%%). "
                       "Trading continues normally until it evens out." % (format(round(profit, 2), ","), profit / ini * 100, format(round(best, 2), ","), best / pos_total * 100))
        elif open_n > 0 and P.get("target_open_note") != day:
            P["target_open_note"] = day
            out.append("🎯 FTMO profit target reached on the balance (+%s). %d position(s) still open; FTMO counts the pass once they close." % (format(round(profit, 2), ","), open_n))
    for m in (5.0, 7.5):                                                         # progress milestones, once each
        k = "ms%g" % m
        if profit >= ini * m / 100 and not P.get(k):
            P[k] = day; out.append("📈 FTMO progress: +%.1f%% (balance %s) of the +%.0f%% target." % (profit / ini * 100, format(round(bal, 2), ","), C.get("target_pct", 10.0)))
    return out


def housekeep(A, CFG, state, now):
    """Every scan: close this system's prop positions before the weekend (FundedNext accounts may not hold over the weekend).
    Returns a list of messages."""
    C = CFG.get("prop", {}); out = []
    if os.environ.get("EXEC_DISABLED") == "1": return out                          # shadow / standby host (Railway, 17 Dec 2026)
    if not C.get("enabled") or not PROP_ID or not C.get("weekend_flat", True): return out
    u = dt.datetime.fromtimestamp(now, dt.timezone.utc)
    if not (u.weekday() == 4 and (u.hour, u.minute) >= (20, 30)): return out
    P = state.setdefault("prop", {}); wk = u.strftime("%G-%V")
    if P.get("flat_week") == wk: return out
    op = _api(A, "OpenedOrders")
    if not isinstance(op, list): return out
    left = 0
    for o in op:
        if _find(o, ("expertId", "magic", "magicNumber")) != MAGIC: continue
        t = o.get("ticket"); r = _api(A, "OrderClose", ticket=t)
        ok = isinstance(r, dict) and (r.get("state") == 10009 or r.get("retcode") in (0, 10009))
        left += 0 if ok else 1
        out.append("🤖 PROP weekend close — %s %s ticket %s: %s" % (o.get("symbol"), o.get("type") or "", t, "closed" if ok else "FAILED, close it by hand (%s)" % str(r)[:100]))
    if left == 0: P["flat_week"] = wk
    return out


def run(A, CFG, state, sym, x, key, now, system="ICT FIRED"):
    """system: "ICT FIRED" (prop.symbols, min_rr) or "WEIGHTY" (prop.weighty: gold, 1R target, its own min_rr)."""
    """x = dict(sg, entry, stop, tgt). Returns a message for PcJ's chat, or None when the prop link is off."""
    C = CFG.get("prop", {})
    if os.environ.get("EXEC_DISABLED") == "1": print("EXEC_DISABLED: prop order not sent (%s %s)" % (system, sym)); return None
    if C.get("systems") and system not in C["systems"]: return None               # 27 Dec 2026: FTMO trades OPTION2 + WEIGHTY only
    if not C.get("enabled") or not PROP_ID: return None
    P = state.setdefault("prop", {}); orders = P.setdefault("orders", [])
    side = "BUY" if x["sg"] == 1 else "SELL"; head = "🤖 PROP %s %s%s — " % (side, sym, (" (%s)" % system) if system != "ICT FIRED" else "")
    if C.get("paused") or P.get("killed"): return head + "not placed: prop trading is paused" + (" (kill switch: %s)" % P["killed"] if P.get("killed") else "")
    S = {"WEIGHTY": C.get("weighty", {}), "PD SWEEP": C.get("pd_sweep", {}), "OPTION2": C.get("option2", {})}.get(system, {})
    if system in ("WEIGHTY", "PD SWEEP", "OPTION2"):
        if not S.get("enabled") or sym not in S.get("symbols", []): return None
    elif sym not in C.get("symbols", CFG.get("fired_symbols", [])): return None
    min_rr = S.get("min_rr", 0.8 if system == "WEIGHTY" else 1.5) if S else C.get("min_rr", 1.5)
    if any(o.get("key") == key for o in orders): return None
    acc = _api(A, "AccountSummary")
    bal, eq = _find(acc, ("balance",)), _find(acc, ("equity",))
    if not bal or eq is None: return head + "not placed: the prop account did not answer (%s)" % (acc.get("error") if isinstance(acc, dict) else "no data")
    day = dt.datetime.fromtimestamp(now, dt.timezone(dt.timedelta(hours=server_offset(now, C.get("firm", "FTMO"))))).strftime("%Y-%m-%d")
    if P.get("day") != day: P["day"], P["day_start"] = day, bal; P["hw"] = max(P.get("hw", 0), bal)
    P.setdefault("initial", C.get("initial_balance") or bal)
    dl, ml = limits(C); ini = P["initial"]
    if C.get("target_pause", True) and bal - ini >= ini * C.get("target_pct", 10.0) / 100:      # both ICT and WEIGHTY stop once the target is banked
        return head + "not placed: the FTMO profit target is reached (balance %.2f); new trades are paused to keep the pass" % bal
    floor_day = P["day_start"] - ini * dl / 100                                  # balance at the daily reset minus X% of the initial capital
    floor_max = (P.get("hw", ini) if C.get("plan") in TRAILING else ini) - ini * ml / 100
    u = dt.datetime.fromtimestamp(now, dt.timezone.utc)
    if C.get("weekend_flat", True) and (u.weekday() == 5 or (u.weekday() == 6 and u.hour < 22) or (u.weekday() == 4 and u.hour >= 19)): return head + "not placed: no new prop trades from 8 PM WAT Friday to 11 PM WAT Sunday (no weekend positions)"
    if eq <= floor_max:
        P["killed"] = "equity %.2f reached the total-loss guard %.2f (%.1f%%) on %s" % (eq, floor_max, ml, day); return head + "not placed. KILL SWITCH ON: " + P["killed"]
    if eq <= floor_day: return head + "not placed: daily-loss guard (equity %.2f, guard %.2f = day start %.2f - %.1f%% of %.0f)" % (eq, floor_day, P["day_start"], dl, ini)
    pd_, pm_ = PLANS.get(C.get("plan", ""), (5.0, 10.0))                         # the firm's own limits (a breach loses the account)
    hard_day = P["day_start"] - ini * (pd_ or 100) / 100
    hard_max = (P.get("hw", ini) if C.get("plan") in TRAILING else ini) - ini * pm_ / 100
    op = _api(A, "OpenedOrders")
    mine = [o for o in (op if isinstance(op, list) else []) if _find(o, ("expertId", "magic", "magicNumber")) == MAGIC]
    open_risk = 0.0                                                             # money still at risk on this system's open trades (entry to stop)
    for o in mine:
        po, so, lo = _find(o, ("openPrice", "priceOpen")), _find(o, ("stopLoss", "stoploss", "sl")), _find(o, ("lots", "volume"))
        pr = _find(o, ("profit",), 0.0)
        if po and so and lo:
            pp = _api(A, "SymbolParams", symbol=o.get("symbol")); si_ = pp.get("symbolInfo", {}) if isinstance(pp, dict) else {}
            if si_.get("tickSize") and si_.get("tickValue"): open_risk += max(0.0, abs(po - so) / si_["tickSize"] * si_["tickValue"] * lo + min(pr, 0))
            else: open_risk += bal * C.get("risk_pct", 0.5) / 100
        else: open_risk += bal * C.get("risk_pct", 0.5) / 100
    room = min(eq - hard_day, eq - hard_max) - open_risk - ini * C.get("buffer_pct", 0.2) / 100   # every open stop + this one must still leave a buffer
    if bal * C.get("risk_pct", 0.5) / 100 > room:
        return head + "not placed: a loss on this trade could take equity within %.1f%% of FTMO's limit (room left %.2f)" % (C.get("buffer_pct", 0.2), room + ini * C.get("buffer_pct", 0.2) / 100)
    if len(mine) >= C.get("max_open", 3): return head + "not placed: %d prop positions already open (max %d)" % (len(mine), C.get("max_open", 3))
    bs = _symbol(A, P, sym)
    if not bs: return head + "not placed: %s not found on the prop account (set prop.symbol_map)" % sym
    if any(str(o.get("symbol", "")).upper() == bs.upper() for o in mine): return head + "not placed: a position on %s is already open" % bs
    q = _api(A, "GetQuote", symbol=bs); p = _api(A, "SymbolParams", symbol=bs)
    if not (isinstance(q, dict) and q.get("bid") and q.get("ask")): return head + "not placed: no live price for %s" % bs
    px = q["ask"] if x["sg"] == 1 else q["bid"]; risk = (px - x["stop"]) * x["sg"]; rew = (x["tgt"] - px) * x["sg"]
    if risk <= 0 or rew <= 0: return head + "not placed: price %.5g is already past the stop or the target" % px
    if rew / risk < min_rr: return head + "not placed: price moved, only %.2fR left to the target from %.5g (min %.1fR)" % (rew / risk, px, min_rr)
    si = p.get("symbolInfo", {}) if isinstance(p, dict) else {}
    tick, tickv = si.get("tickSize"), si.get("tickValue")
    if not tick or not tickv: return head + "not placed: no tick size / value for %s" % bs
    # 11 Dec 2026: the feed's symbolGroup has minVolume/volumeStep in 1/10000 lot units (100 = 0.01 lot); lot fields first, unit fields scaled
    lf = lambda lots, units, d: _find(p, lots) if _find(p, lots) is not None else (_find(p, units) / 10000.0 if _find(p, units) is not None else d)
    vmin = lf(("minLots", "minLot", "lotMin"), ("minVolume", "volumeMin"), 0.01); vstep = lf(("lotsStep", "lotStep"), ("volumeStep", "stepVolume"), 0.01)
    vmax = lf(("maxLots", "maxLot", "lotMax"), ("maxVolume", "volumeMax"), 100.0)
    rp = C.get("risk_pct", 0.5); amt = bal * rp / 100; vol = amt / (risk / tick * tickv)
    vol = min(int(vol / vstep + 1e-9) * vstep, vmax, C.get("max_lots", 50.0)); vol = round(vol, 2)
    if vol < vmin: return head + "not placed: %.2f%% risk is below the minimum volume (%.2f lots) for this stop" % (rp, vmin)
    cid = "pcj-" + hashlib.sha1(key.encode()).hexdigest()[:16]
    r = _api(A, "OrderSend", symbol=bs, operation="Buy" if x["sg"] == 1 else "Sell", volume=vol, stoploss=x["stop"], takeprofit=x["tgt"],
             slippage=C.get("slippage_points", 30), comment="PcJ " + system, expertId=MAGIC, clientOrderId=cid)
    ok = isinstance(r, dict) and (r.get("state") == 10009 or r.get("retcode") in (0, 10009)) and r.get("ticket")
    orders.append(dict(key=key, sym=sym, bsym=bs, side=side, vol=vol, px=px, stop=x["stop"], tgt=x["tgt"], t=now, ok=bool(ok),
                       ticket=(r or {}).get("ticket") if isinstance(r, dict) else None, resp=str(r)[:200]))
    P["orders"] = orders[-200:]
    if ok:
        return head + "PLACED · %.2f lots %s at ≈ %.5g · SL %.5g · TP %.5g · risk ≈ %.2f (%.2f%% of %.2f) · ticket %s" % (vol, bs, r.get("openPrice") or px, x["stop"], x["tgt"], amt, rp, bal, r.get("ticket"))
    return head + "REFUSED by the broker: %s" % (str(r)[:160])
