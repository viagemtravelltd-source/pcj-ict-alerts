"""Read-only check of the Exness account on MetaApi (metaapi.cloud), 11 Dec 2026. Places no orders.
Secrets: EXNESS_METAAPI_TOKEN (account access token), EXNESS_METAAPI_ACCOUNT (account id; falls back to config.json exness.account_id).
Writes exness_check.txt: platform, state, region, balance / equity / currency / leverage, open positions, and the broker name,
contract size, minimum lot and the dollar risk of 0.01 lot per point for the instruments the prop systems trade."""
import json, os, sys, urllib.request, urllib.error
HERE = os.path.dirname(os.path.abspath(__file__))
TOK = os.environ.get("EXNESS_METAAPI_TOKEN", "").strip()
CFG = json.load(open(os.path.join(HERE, "config.json")))
ACC = os.environ.get("EXNESS_METAAPI_ACCOUNT", "").strip() or CFG.get("exness", {}).get("account_id", "")
out = []


def get(url):
    try:
        r = urllib.request.urlopen(urllib.request.Request(url, headers={"auth-token": TOK, "Accept": "application/json"}), timeout=60)
        return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        try: body = json.loads(e.read() or b"null")
        except Exception: body = None
        return e.code, body
    except Exception as e:
        return 0, type(e).__name__


def main():
    if not TOK or not ACC: out.append("missing: " + ", ".join(n for n, v in (("EXNESS_METAAPI_TOKEN", TOK), ("account id", ACC)) if not v)); return
    c, a = get("https://mt-provisioning-api-v1.agiliumtrade.agiliumtrade.ai/users/current/accounts/" + ACC)
    if c != 200: out.append("provisioning: HTTP %s %s" % (c, (a or {}).get("message", "") if isinstance(a, dict) else a)); return
    reg = a.get("region", "new-york")
    out.append("account: platform %s · type %s · state %s · connection %s · region %s · server %s" % (
        a.get("platform"), a.get("type"), a.get("state"), a.get("connectionStatus"), reg, a.get("server")))
    B = "https://mt-client-api-v1.%s.agiliumtrade.ai/users/current/accounts/%s" % (reg, ACC)
    c, i = get(B + "/account-information")
    if c != 200: out.append("account-information: HTTP %s %s" % (c, (i or {}).get("message", "") if isinstance(i, dict) else i)); return
    out.append("balance %s · equity %s · currency %s · leverage %s · margin mode %s · trade allowed %s" % (
        i.get("balance"), i.get("equity"), i.get("currency"), i.get("leverage"), i.get("marginMode"), i.get("tradeAllowed")))
    c, p = get(B + "/positions"); out.append("open positions: %s" % (len(p) if isinstance(p, list) else "HTTP %s" % c))
    c, syms = get(B + "/symbols"); syms = syms if isinstance(syms, list) else []
    want = sorted(set(CFG.get("prop", {}).get("symbols", []) + [s for k in ("weighty", "pd_sweep", "option2") for s in CFG.get("prop", {}).get(k, {}).get("symbols", [])]))
    al = {"USTEC": ["USTEC", "US100", "NAS100"], "USOIL": ["USOIL", "XTIUSD", "USOil"], "XAUUSD": ["XAUUSD"], "XAGUSD": ["XAGUSD"]}
    for s in want:
        name = next((x for b in al.get(s, [s]) for x in (b, b + "m", b + "c", b + ".") if x in syms), None)
        if not name: out.append("%-7s -> not found" % s); continue
        c, sp = get(B + "/symbols/%s/specification" % name)
        if c != 200 or not isinstance(sp, dict): out.append("%-7s -> %s (no specification, HTTP %s)" % (s, name, c)); continue
        cs = sp.get("contractSize") or 0
        out.append("%-7s -> %s · contract %s · min lot %s · step %s · 0.01 lot = $%.4g per 1.0 price move" % (
            s, name, cs, sp.get("minVolume"), sp.get("volumeStep"), 0.01 * cs))


if __name__ == "__main__":
    try: main()
    except Exception as e: out.append("check failed: " + type(e).__name__)
    open(os.path.join(HERE, "exness_check.txt"), "w").write("\n".join(out) + "\n"); print("\n".join(out))
