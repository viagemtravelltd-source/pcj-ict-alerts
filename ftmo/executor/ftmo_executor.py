#!/usr/bin/env python3
"""PcJ FTMO executor — runs on YOUR Windows PC in Nigeria, next to your own MT5 terminal logged in to FTMO.

It reads the ICT FIRED signals the ICT scanner publishes (ftmo/ftmo_trades.json in pcj-ict-alerts, 10 Dec 2026) and places them
through the official MetaTrader5 Python package, which talks only to the MT5 terminal on this PC. Orders therefore
come from your terminal and your own internet connection, exactly as if you clicked them.

Safety:
  * DRY RUN by default. Nothing is sent until "live": true in executor.json.
  * Kill switch: create a file called STOP next to this script and it closes nothing but places nothing new;
    create CLOSEALL and it closes every PcJ position and deletes every PcJ pending order, then stops.
  * Independent guards from the live account (equity, so open losses count, as FTMO counts them):
      - daily: equity <= day-start balance - daily_stop_pct of the initial size -> close all PcJ trades, no new ones today
      - total: equity <= initial x (1 - max_stop_pct) -> close all PcJ trades, halt until restarted by hand
      - open risk cap, one trade per symbol, max lots per order, signal age limit, price-already-through check
  * Only touches orders and positions with its own magic number. Your manual trades are left alone.
Management:
  * single-target signals (trend pullback): one limit order, take-profit at TP1
  * multi-target signals (sweep): three limit orders 40 / 35 / 25 % with TP1 / TP2 / TP3; when the TP1 leg closes,
    the stops of the other legs move to entry
  * pending orders are deleted at the signal's expiry, or when the scanner marks the signal cancelled / expired
  * Friday: every PcJ position is closed and every PcJ pending order deleted at friday_close_utc (FTMO Standard
    accounts may not hold over the weekend)
"""
import datetime as dt, json, os, sys, time, urllib.request
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
CFG = json.load(open(os.path.join(HERE, "executor.json")))
STATE = os.path.join(HERE, "executor_state.json")
LOGF = os.path.join(HERE, "executor.log")
MAGIC = int(CFG.get("magic", 31125))
PRG = ZoneInfo("Europe/Prague"); UTC = dt.timezone.utc

try:
    import MetaTrader5 as mt5
except ImportError:                                   # lets the logic be tested off Windows with a stand-in module
    mt5 = None


def log(msg):
    line = "%s  %s" % (dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S"), msg)
    print(line)
    with open(LOGF, "a", encoding="utf-8") as f: f.write(line + "\n")


def notify(text):
    tok, chat = os.environ.get("PCJ_TG_TOKEN", ""), os.environ.get("PCJ_TG_CHAT_ID", "")
    if not (tok and chat): return
    try:
        import urllib.parse
        d = urllib.parse.urlencode(dict(chat_id=chat, text="[FTMO executor%s] %s" % ("" if CFG["live"] else " · DRY RUN", text))).encode()
        urllib.request.urlopen(urllib.request.Request("https://api.telegram.org/bot%s/sendMessage" % tok, data=d), timeout=20)
    except Exception as e:
        log("telegram failed: %s" % type(e).__name__)


def load_state():
    try: return json.load(open(STATE))
    except Exception: return {"done": {}, "groups": {}, "day": None, "day_start": None, "halted": False}


def save_state(st): json.dump(st, open(STATE, "w"), indent=1)


def fetch_signals():
    url = CFG["signals_url"] + "?t=%d" % int(time.time())
    req = urllib.request.Request(url, headers={"User-Agent": "pcj-executor", "Cache-Control": "no-cache"})
    d = json.load(urllib.request.urlopen(req, timeout=20))
    return d.get("signals", []) if isinstance(d, dict) else d


def sym(s): return CFG.get("symbol_map", {}).get(s, s + CFG.get("symbol_suffix", ""))


def mine(items): return [x for x in (items or []) if x.magic == MAGIC]


def tag(gid, leg): return "PcJ#%s#%d" % (gid, leg)


def gid_of(sig):
    """Short group id for the order comment (MT5 comments hold 31 characters): symbol + gap time + side."""
    p = sig["id"].split("|")
    return "%s%s%s" % (p[1][:6], p[2][-6:], "b" if sig["sg"] == 1 else "s")


def lots_for(si, risk_usd, dist, frac=1.0):
    if dist <= 0 or not si.trade_tick_size or not si.trade_tick_value: return 0.0
    v = risk_usd * frac / (dist / si.trade_tick_size * si.trade_tick_value)
    step = si.volume_step or 0.01
    v = int(v / step + 1e-9) * step
    v = min(v, si.volume_max, CFG["max_lots_per_order"])
    return round(v, 2) if v >= si.volume_min else 0.0


def send(req, what):
    if not CFG["live"]:
        log("DRY RUN · would send %s: %s" % (what, {k: v for k, v in req.items() if k != "magic"})); return True
    r = mt5.order_send(req)
    ok = r is not None and r.retcode in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_PLACED, mt5.TRADE_RETCODE_DONE_PARTIAL)
    log("%s %s -> %s %s" % ("OK" if ok else "FAILED", what, getattr(r, "retcode", None), getattr(r, "comment", mt5.last_error())))
    return ok


def close_position(p, why):
    t = mt5.symbol_info_tick(p.symbol)
    req = dict(action=mt5.TRADE_ACTION_DEAL, symbol=p.symbol, volume=p.volume, position=p.ticket, magic=MAGIC, deviation=20,
               type=mt5.ORDER_TYPE_SELL if p.type == mt5.POSITION_TYPE_BUY else mt5.ORDER_TYPE_BUY,
               price=t.bid if p.type == mt5.POSITION_TYPE_BUY else t.ask, type_filling=mt5.ORDER_FILLING_IOC, comment="PcJ close")
    return send(req, "close %s #%d (%s)" % (p.symbol, p.ticket, why))


def delete_order(o, why):
    return send(dict(action=mt5.TRADE_ACTION_REMOVE, order=o.ticket, magic=MAGIC), "delete %s pending #%d (%s)" % (o.symbol, o.ticket, why))


def close_all(why):
    for p in mine(mt5.positions_get()): close_position(p, why)
    for o in mine(mt5.orders_get()): delete_order(o, why)


def open_risk_usd():
    """Risk to stop of every PcJ position and pending order, in account currency."""
    tot = 0.0
    for x in mine(mt5.positions_get()) + mine(mt5.orders_get()):
        si = mt5.symbol_info(x.symbol); px = x.price_open
        vol = x.volume if hasattr(x, "volume") else x.volume_current
        if x.sl and si and si.trade_tick_size:
            d = abs(px - x.sl)
            if (getattr(x, "type", 0) in (0, 2) and x.sl >= px) or (getattr(x, "type", 0) in (1, 3) and x.sl <= px): d = 0   # stop at or past entry: no risk left
            tot += d / si.trade_tick_size * si.trade_tick_value * vol
    return tot


def place(sig, st, acct):
    s = sym(sig["sym"]); si = mt5.symbol_info(s)
    if si is None or not si.visible:
        if si is not None: mt5.symbol_select(s, True)
        si = mt5.symbol_info(s)
        if si is None: return "symbol %s not found on this account" % s
    t = mt5.symbol_info_tick(s); sg = sig["sg"]; entry, stop = sig["entry"], sig["stop"]
    if t is None: return "no price for %s" % s
    if sg == 1 and entry >= t.ask: return "price already at or below the buy limit (ask %s)" % t.ask
    if sg == -1 and entry <= t.bid: return "price already at or above the sell limit (bid %s)" % t.bid
    if abs((t.bid + t.ask) / 2 - entry) > CFG["max_distance_R"] * sig["risk"]: return "FTMO price too far from the signal"
    if any(p.symbol == s for p in mine(mt5.positions_get()) + mine(mt5.orders_get())): return "already a PcJ trade on %s" % s
    risk_usd = CFG["account_size"] * sig["rp"] / 100 * CFG.get("risk_multiplier", 1.0)
    if open_risk_usd() + risk_usd > CFG["account_size"] * CFG["max_open_risk_pct"] / 100: return "open risk cap"
    dist = abs(entry - stop); T = sig["T"]
    legs = [(T[0], 1.0)] if len(T) == 1 else list(zip(T, [0.40, 0.35, 0.25][:len(T)]))
    vols = [lots_for(si, risk_usd, dist, f) for _, f in legs]
    if any(v <= 0 for v in vols):                       # too small to split: one order at TP1
        legs = [(T[0], 1.0)]; vols = [lots_for(si, risk_usd, dist)]
        if vols[0] <= 0: return "lot size below the minimum"
    exp_ok = bool(si.expiration_mode & 4)              # SYMBOL_EXPIRATION_SPECIFIED
    fill = mt5.ORDER_FILLING_RETURN
    gid = gid_of(sig); digits = si.digits
    for i, ((tp, _), v) in enumerate(zip(legs, vols)):
        req = dict(action=mt5.TRADE_ACTION_PENDING, symbol=s, volume=v, magic=MAGIC, deviation=10,
                   type=mt5.ORDER_TYPE_BUY_LIMIT if sg == 1 else mt5.ORDER_TYPE_SELL_LIMIT,
                   price=round(entry, digits), sl=round(stop, digits), tp=round(tp, digits),
                   type_time=mt5.ORDER_TIME_SPECIFIED if exp_ok else mt5.ORDER_TIME_GTC, type_filling=fill, comment=tag(gid, i + 1))
        if exp_ok: req["expiration"] = int(sig["exp"])
        if not send(req, "%s %s limit leg %d" % ("BUY" if sg == 1 else "SELL", s, i + 1)): return "order rejected (see log)"
    st["groups"][gid] = dict(sig=sig["id"], sym=s, sg=sg, entry=entry, legs=len(legs), exp=sig["exp"], seen=[], be=False)
    notify("%s %s limit %s, stop %s, %d order(s), %.2f lots total, risk $%d" % ("BUY" if sg == 1 else "SELL", s, entry, stop, len(legs), sum(vols), risk_usd))
    return None


def manage(st, sigs):
    by_id = {x["id"]: x for x in sigs}; now = time.time()
    pos = mine(mt5.positions_get()); ords = mine(mt5.orders_get())
    for gid, g in list(st["groups"].items()):
        gp = [p for p in pos if p.comment.startswith("PcJ#%s#" % gid)]; go = [o for o in ords if o.comment.startswith("PcJ#%s#" % gid)]
        legs_open = {int(p.comment.split("#")[2]) for p in gp}
        for L in legs_open:
            if L not in g["seen"]: g["seen"].append(L)
        # TP1 leg closed while later legs are still open -> stops to entry
        if g["legs"] > 1 and not g["be"] and 1 in g["seen"] and 1 not in legs_open and gp:
            ok = True
            for p in gp:
                ok &= send(dict(action=mt5.TRADE_ACTION_SLTP, position=p.ticket, symbol=p.symbol, sl=p.price_open, tp=p.tp, magic=MAGIC), "stop to entry %s #%d" % (p.symbol, p.ticket))
            if ok: g["be"] = True; notify("%s: TP1 hit, stops on the remaining legs moved to entry" % g["sym"])
        sig = by_id.get(g["sig"])
        status = sig["status"] if sig else None
        if go and (now >= g["exp"] or status in ("cancelled", "expired")):
            for o in go: delete_order(o, "signal %s" % (status or "expired"))
            notify("%s: pending order deleted (%s)" % (g["sym"], status or "expired"))
        if not gp and not go and (now >= g["exp"] or g["seen"]): st["groups"].pop(gid)


def guards(st, acct):
    """Return True if new trades are allowed."""
    I = CFG["account_size"]; today = dt.datetime.now(PRG).strftime("%Y-%m-%d")
    if st["day"] != today: st["day"] = today; st["day_start"] = acct.balance; st["day_stopped"] = False; st["hw"] = max(st.get("hw") or I, acct.balance)
    if st.get("halted"): return False
    base = (st.get("hw") or I) if CFG.get("trailing_max_loss") else I      # FTMO 1-Step: max loss trails the highest midnight balance
    if acct.equity <= base - I * CFG["max_stop_pct"] / 100:
        close_all("max loss guard"); st["halted"] = True
        notify("MAX LOSS GUARD: equity %.0f. All PcJ trades closed. Halted until you restart it." % acct.equity); return False
    if acct.equity <= st["day_start"] - I * CFG["daily_stop_pct"] / 100:
        if not st.get("day_stopped"):
            close_all("daily loss guard"); st["day_stopped"] = True
            notify("DAILY LOSS GUARD: equity %.0f vs day start %.0f. All PcJ trades closed, no new trades today." % (acct.equity, st["day_start"]))
        return False
    return not st.get("day_stopped")


def friday_close(st):
    u = dt.datetime.now(UTC); h, m = CFG["friday_close_utc"]
    if u.weekday() == 4 and (u.hour, u.minute) >= (h, m) and st.get("fri") != u.strftime("%Y-%m-%d"):
        close_all("Friday close"); st["fri"] = u.strftime("%Y-%m-%d"); notify("Friday close: all PcJ trades closed, pending orders deleted.")
    return u.weekday() == 4 and (u.hour, u.minute) >= (h - 3, m)          # no new orders in the last 3 hours of the week


def loop_once(st):
    if os.path.exists(os.path.join(HERE, "CLOSEALL")):
        close_all("CLOSEALL file"); notify("CLOSEALL: every PcJ trade closed. Remove the CLOSEALL file and restart to resume."); return False
    acct = mt5.account_info()
    if acct is None: log("no account info: is MT5 open and logged in? %s" % (mt5.last_error(),)); return True
    if CFG.get("account_login") and acct.login != CFG["account_login"]:
        log("terminal is logged in to %s, executor.json expects %s: doing nothing" % (acct.login, CFG["account_login"])); return True
    try: sigs = fetch_signals()
    except Exception as e: log("signals unavailable: %s" % type(e).__name__); sigs = None
    allow = guards(st, acct)
    late = friday_close(st)
    if sigs is not None: manage(st, sigs)
    if sigs is None or not allow or late or os.path.exists(os.path.join(HERE, "STOP")): return True
    now = time.time()
    for sig in sigs:
        if sig["id"] in st["done"] or sig["status"] != "pending": continue
        if now - sig["created"] > CFG["max_signal_age_min"] * 60 or now >= sig["exp"]: st["done"][sig["id"]] = ["too old", now]; continue
        why = place(sig, st, acct)
        st["done"][sig["id"]] = [why or "placed", now]
        log("%s %s: %s" % (sig["sym"], sig["kind"], why or "placed"))
    st["done"] = {k: v for k, v in st["done"].items() if v[1] > now - 14 * 86400}
    return True


def main():
    if mt5 is None: sys.exit("The MetaTrader5 package is not installed: run  pip install MetaTrader5")
    kw = {}
    if CFG.get("terminal_path"): kw["path"] = CFG["terminal_path"]
    if not mt5.initialize(**kw): sys.exit("Could not connect to the MT5 terminal: %s" % (mt5.last_error(),))
    a = mt5.account_info(); ti = mt5.terminal_info()
    log("connected to %s, account %s (%s), balance %.2f, algo trading %s, mode %s" % (
        ti.name if ti else "?", a.login, a.server, a.balance, "ON" if ti and ti.trade_allowed else "OFF", "LIVE" if CFG["live"] else "DRY RUN"))
    if CFG["live"] and ti and not ti.trade_allowed: log("Algo Trading is OFF in MT5: turn it on (toolbar button) or orders will be rejected")
    notify("started on account %s, balance %.0f" % (a.login, a.balance))
    st = load_state()
    try:
        while True:
            try:
                if not loop_once(st): break
            except Exception as e:
                log("error: %s %s" % (type(e).__name__, e))
            save_state(st)
            time.sleep(CFG["poll_seconds"])
    finally:
        save_state(st); mt5.shutdown()


if __name__ == "__main__":
    main()
