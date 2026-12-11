"""One manual market order on the Exness account (MetaApi), placed when exness_order_request.json changes (PcJ's explicit request).
No stop / target unless given. Writes exness_order_result.txt. Token: secret EXNESS_METAAPI_TOKEN only."""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
import exness_exec as EX
R = json.load(open(os.path.join(HERE, "exness_order_request.json")))
CFG = json.load(open(os.path.join(HERE, "config.json"))); C = CFG.get("exness", {})
acc = os.environ.get("EXNESS_METAAPI_ACCOUNT", "").strip() or C.get("account_id", "")
out = []
c, a = EX._http("GET", EX.PROV + acc)
if c != 200: out.append("account lookup failed: HTTP %s" % c)
else:
    B = "https://mt-client-api-v1.%s.agiliumtrade.ai/users/current/accounts/%s" % (a.get("region", "london"), acc)
    name = R["sym"] + C.get("suffix", "m")
    c, q = EX._http("GET", B + "/symbols/%s/current-price" % name); out.append("price %s: %s" % (name, q if c == 200 else "HTTP %s" % c))
    body = dict(actionType="ORDER_TYPE_SELL" if R["side"].upper() == "SELL" else "ORDER_TYPE_BUY", symbol=name, volume=float(R["lot"]), comment="PcJ test")
    for k in ("stopLoss", "takeProfit"):
        if R.get(k): body[k] = R[k]
    c, r = EX._http("POST", B + "/trade", body)
    out.append("order %s → HTTP %s %s" % (body, c, json.dumps(r)[:400] if r is not None else ""))
open(os.path.join(HERE, "exness_order_result.txt"), "w").write("\n".join(out) + "\n"); print("\n".join(out))
