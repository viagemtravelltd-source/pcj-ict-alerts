"""Read-only check of the prop (FTMO) account link: connection, balance / equity, and the broker names of the ICT FIRED symbols.
Places nothing. Run by .github/workflows/prop-check.yml; result in prop_check.txt."""
import importlib.util, json, os, sys, tempfile
HERE = os.path.dirname(os.path.abspath(__file__)); sys.argv = sys.argv[:1]; sys.path.insert(0, HERE)
import alert_scan as A
fd, A.HDR = tempfile.mkstemp(); os.write(fd, ("x-api-key: " + A.KEY).encode()); os.close(fd); os.chmod(A.HDR, 0o600)
sp = importlib.util.spec_from_file_location("PX", os.path.join(HERE, "prop_exec.py")); PX = importlib.util.module_from_spec(sp); sp.loader.exec_module(PX)
out = []
if not PX.PROP_ID: out.append("NO PROP ACCOUNT ID: set the secret PROP_MT_ACCOUNT_ID or config.json prop.account_id")
else:
    c = PX._api(A, "CheckConnect"); out.append("CheckConnect: %s" % str(c)[:120])
    s = PX._api(A, "AccountSummary")
    out.append("Account: balance %s · equity %s · currency %s · leverage %s" % tuple(PX._find(s, (k,)) if k != "currency" else (s.get("currency") if isinstance(s, dict) else None) for k in ("balance", "equity", "currency", "leverage")))
    if isinstance(s, dict) and s.get("error"): out.append("AccountSummary error: %s" % s["error"])
    P = {}
    for sym in A.CFG.get("prop", {}).get("symbols", A.CFG.get("fired_symbols", [])) + A.CFG.get("prop", {}).get("weighty", {}).get("symbols", []) + [x for x in A.CFG.get("prop", {}).get("pd_sweep", {}).get("symbols", []) if x != "XAUUSD"] + [x for x in A.CFG.get("prop", {}).get("option2", {}).get("symbols", []) if x not in ("XAUUSD", "EURUSD")]:
        b = PX._symbol(A, dict(symbol_map=A.CFG.get("prop", {}).get("symbol_map", {}), suffix=A.CFG.get("prop", {}).get("suffix", ""), symbols=P), sym)
        q = PX._api(A, "GetQuote", symbol=b) if b else {}
        out.append("%-7s -> %s %s" % (sym, b or "NOT FOUND", ("bid %s ask %s" % (q.get("bid"), q.get("ask"))) if isinstance(q, dict) and q.get("bid") else ""))
    for b_ in ("XAUUSD", "EURUSD"):                                             # 11 Dec 2026: volume fields as the account reports them
        p_ = PX._api(A, "SymbolParams", symbol=b_)
        def walk(d, path=""):
            if isinstance(d, dict):
                for k, v in d.items(): walk(v, path + "." + k)
            elif isinstance(d, (int, float)) and any(w in path.lower() for w in ("vol", "lot", "contract", "tick", "point", "digit", "stop")): out.append("  %s%s = %s" % (b_, path, d))
        walk(p_)
    o = PX._api(A, "OpenedOrders"); out.append("Open orders / positions: %s" % (len(o) if isinstance(o, list) else o))
os.remove(A.HDR)
open(os.path.join(HERE, "prop_check.txt"), "w").write("\n".join(out) + "\n"); print("\n".join(out))
