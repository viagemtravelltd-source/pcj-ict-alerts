"""Exness live account (MetaApi, metaapi.cloud) auto-execution, 11 Dec 2026 — PcJ: "trade only forex not minding the risk".
Same signals as the FTMO account (ICT FIRED, PD SWEEP, OPTION2), forex instruments only (config.json exness.symbols), fixed lot
(exness.lot, the 0.01 minimum: a $40 account cannot size to a % risk). Every order carries the card's stop and target.
Checks: switched on, system and instrument listed, not already placed for this card, at most exness.max_open of these positions open,
none already open on the instrument, price still on the right side (>= min_rr x risk left to the target). No % risk cap, by request.
Token: secret EXNESS_METAAPI_TOKEN only (never in the repo). Account id: EXNESS_METAAPI_ACCOUNT or config.json exness.account_id."""
import hashlib, json, os, urllib.request, urllib.error
TOK = os.environ.get("EXNESS_METAAPI_TOKEN", "").strip()
PROV = "https://mt-provisioning-api-v1.agiliumtrade.agiliumtrade.ai/users/current/accounts/"
TAG = "PcJ"


def _http(method, url, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={"auth-token": TOK, "Accept": "application/json", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=60) as r: return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try: return e.code, json.loads(e.read() or b"null")
        except Exception: return e.code, None
    except Exception as e: return 0, type(e).__name__


def run(CFG, state, sym, x, key, now, system="ICT FIRED"):
    """x = dict(sg, entry, stop, tgt). Returns a Telegram line, or None when this card is not for the Exness account."""
    C = CFG.get("exness", {})
    if os.environ.get("EXEC_DISABLED") == "1": print("EXEC_DISABLED: exness order not sent (%s %s)" % (system, sym)); return None
    acc = os.environ.get("EXNESS_METAAPI_ACCOUNT", "").strip() or C.get("account_id", "")
    if not C.get("enabled") or not TOK or not acc: return None
    if system not in C.get("systems", ["ICT FIRED", "PD SWEEP", "OPTION2"]) or sym not in C.get("symbols", []): return None
    E = state.setdefault("exness", {}); done = E.setdefault("orders", [])
    if any(o.get("key") == key for o in done): return None
    side = "BUY" if x["sg"] == 1 else "SELL"; head = "💱 EXNESS %s %s (%s) — " % (side, sym, system)
    if C.get("paused"): return head + "not placed: Exness trading is paused"
    if not E.get("base"):
        c, a = _http("GET", PROV + acc)
        if c != 200 or not isinstance(a, dict): return head + "not placed: account lookup failed (HTTP %s)" % c
        E["base"] = "https://mt-client-api-v1.%s.agiliumtrade.ai/users/current/accounts/%s" % (a.get("region", "london"), acc)
    B = E["base"]; name = C.get("symbol_map", {}).get(sym, sym + C.get("suffix", "m"))
    c, pos = _http("GET", B + "/positions")
    if c != 200 or not isinstance(pos, list): return head + "not placed: the account did not answer (HTTP %s)" % c
    mine = [p for p in pos if str(p.get("comment", "")).startswith(TAG) or str(p.get("clientId", "")).startswith(TAG)]
    if any(p.get("symbol") == name for p in pos): return head + "not placed: a position is already open on %s" % name
    if len(mine) >= C.get("max_open", 3): return head + "not placed: %d PcJ positions already open (max %d)" % (len(mine), C.get("max_open", 3))
    c, q = _http("GET", B + "/symbols/%s/current-price" % name)
    if c != 200 or not isinstance(q, dict) or not q.get("bid"): return head + "not placed: no price for %s (HTTP %s)" % (name, c)
    px = q["ask"] if x["sg"] == 1 else q["bid"]
    if C.get("tp_r"):                                                           # 11 Dec 2026 09:04: TP capped at TP1 (1R from the card's entry and stop)
        x = dict(x, tgt=x["entry"] + x["sg"] * C["tp_r"] * abs(x["entry"] - x["stop"]))
    risk = (px - x["stop"]) * x["sg"]; rew = (x["tgt"] - px) * x["sg"]
    if risk <= 0: return head + "not placed: price %.5g is already beyond the stop %.5g" % (px, x["stop"])
    mr = C.get("min_rr", {}).get(system, 1.0) if isinstance(C.get("min_rr"), dict) else C.get("min_rr", 1.0)
    if rew / risk < mr: return head + "not placed: price moved, only %.2fR left to the target (min %.1fR)" % (rew / risk, mr)
    lot = C.get("lot_map", {}).get(sym, C.get("lot", 0.01))                   # 11 Dec 2026: BTCUSD its own lot (weekend crypto)
    c, r = _http("POST", B + "/trade", dict(actionType="ORDER_TYPE_BUY" if x["sg"] == 1 else "ORDER_TYPE_SELL", symbol=name, volume=lot,
                                          stopLoss=round(x["stop"], 6), takeProfit=round(x["tgt"], 6), comment=TAG + " " + {"ICT FIRED": "ICT", "PD SWEEP": "PD", "OPTION2": "O2"}.get(system, "")))   # MT4: comment + clientId share 26 characters
    ok = c == 200 and isinstance(r, dict) and (r.get("stringCode") in ("TRADE_RETCODE_DONE", "TRADE_RETCODE_PLACED", "TRADE_RETCODE_DONE_PARTIAL", "ERR_NO_ERROR") or bool(r.get("positionId") or r.get("orderId")))   # MT4 success = ERR_NO_ERROR
    done.append(dict(key=key, t=now, sym=sym, side=side, lot=lot, entry=px, stop=x["stop"], tgt=x["tgt"], ok=ok,
                     ticket=(r or {}).get("positionId") or (r or {}).get("orderId") if isinstance(r, dict) else None))
    E["orders"] = done[-200:]
    if not ok: return head + "not placed: broker said %s" % ((" ".join(str(r.get(k, "")) for k in ("stringCode", "message", "details") if r.get(k)))[:300] if isinstance(r, dict) else "HTTP %s" % c)
    c2, sp = _http("GET", B + "/symbols/%s/specification" % name)
    usd = risk * (sp.get("contractSize") or 0) * lot if isinstance(sp, dict) and "JPY" not in sym and not sym.startswith("USD") else None
    if usd is None and sym.startswith("USD") and isinstance(sp, dict): usd = risk * (sp.get("contractSize") or 0) * lot / px
    return head + "PLACED · %.2f lot %s at ≈ %.6g · SL %.6g · TP %.6g · risk ≈ %s · ticket %s" % (
        lot, name, px, x["stop"], x["tgt"], ("$%.2f" % usd) if usd else "n/a", done[-1]["ticket"])
