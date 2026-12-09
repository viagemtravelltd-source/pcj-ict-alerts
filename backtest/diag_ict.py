"""What the ICT scanner sees right now for the given symbols, over the last 24 hours: every FIRED / GET READY /
Gate Break it would build, with the plan checks, whether the alert filters would pass it, and a list of recent H1 raids.
Sends nothing. Usage (needs MT_API_KEY / MT_ACCOUNT_ID): python3 backtest/diag_ict.py XAUUSD"""
import os, sys, tempfile, datetime as dt
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
for k in ("TG_BOT_TOKEN", "TG_CHAT_ID", "WA_PHONE", "WA_APIKEY"): os.environ.pop(k, None)
import alert_scan as A
A.CFG["fired_lookback_minutes"] = 24 * 60; A.CFG["raid_lookback_minutes"] = 24 * 60
fd, A.HDR = tempfile.mkstemp(); os.write(fd, ("x-api-key: " + A.KEY).encode()); os.close(fd); os.chmod(A.HDR, 0o600)
try:
    print("now", A.wat(A.NOW, "%a %d %b %H:%M"), "WAT | filters: plan_only", A.CFG["plan_only"], "killzone_only", A.CFG["killzone_only"],
          "fired", A.CFG["fired_alerts"], "get_ready", A.CFG["get_ready_alerts"], "gate_break", A.CFG.get("gate_break_alerts"))
    for sym in sys.argv[1:]:
        s, alerts, note = A.scan(sym); print("\n=====", sym, "|", note, "|", len(alerts or []), "alerts built in the last 24 h")
        for a in alerts or []:
            ok = not (A.CFG["plan_only"] and not a["plan"]) and not (A.CFG["killzone_only"] and not a["kz"] and a["stage"] != "GATE BREAK")
            print("\n--- %s | plan %s | killzone %s | WOULD SEND: %s" % (a["stage"], a["plan"], a["kz"], "yes" if ok else "no (filtered)"))
            print(a["text"])
        bs = sym + A.CFG["broker_suffix"]
        C = {tf: A.bars(bs, tf, [2000, 1000, 500] if tf == "D1" else [1001, 401]) for tf in ("M15", "H1", "H4", "D1")}
        E = A.eng.Engine(C, A.NOW, sym); H1 = E.comp["H1"]
        print("\nRecent H1 raids (closed back inside a mapped level), last 24 h:")
        for k in range(len(H1) - 24, len(H1)):
            b = H1[k]
            for z in E.levels_for(H1, k):
                L = z[2]
                if b["l"] < L < b["c"] or b["h"] > L > b["c"]:
                    x = E.bias(b["e"]); side = "sell-side (buy idea)" if b["l"] < L < b["c"] else "buy-side (sell idea)"
                    print("  H1 %s WAT  %s %s %.2f  bias %s W1 %s session %s" % (A.wat(b["t"], "%a %H:%M"), z[0], side, L, x["dir"], x["w1"], A.eng.session(b["t"])))
        pd = E.prevday(A.NOW); print("Previous day high/low:", pd and (round(pd["h"], 2), round(pd["l"], 2)), "| last price", C["M15"][-1]["c"])
finally:
    os.remove(A.HDR)
