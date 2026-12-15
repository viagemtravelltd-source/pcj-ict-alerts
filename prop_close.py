"""Close ALL open positions on the prop (FTMO) account, then report the balance. Run by .github/workflows/prop-close.yml
when prop_close_request.txt changes (PcJ request). Result in prop_close.txt."""
import importlib.util, json, os, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__)); sys.argv = sys.argv[:1]; sys.path.insert(0, HERE)
import alert_scan as A
fd, A.HDR = tempfile.mkstemp(); os.write(fd, ("x-api-key: " + A.KEY).encode()); os.close(fd); os.chmod(A.HDR, 0o600)
sp = importlib.util.spec_from_file_location("PX", os.path.join(HERE, "prop_exec.py")); PX = importlib.util.module_from_spec(sp); sp.loader.exec_module(PX)
out = []
try:
    if not PX.PROP_ID: out.append("NO PROP ACCOUNT ID")
    else:
        s = PX._api(A, "AccountSummary"); out.append("Before: balance %s · equity %s" % (PX._find(s, ("balance",)), PX._find(s, ("equity",))))
        op = PX._api(A, "OpenedOrders"); out.append("Open: %s" % (len(op) if isinstance(op, list) else op))
        for o in op if isinstance(op, list) else []:
            t = o.get("ticket"); r = PX._api(A, "OrderClose", ticket=t)
            ok = isinstance(r, dict) and (r.get("state") == 10009 or r.get("retcode") in (0, 10009) or r.get("closePrice"))
            out.append("CLOSE %s %s %s lots ticket %s open %s profit %s -> %s" % (o.get("symbol"), o.get("orderType") or o.get("type"), o.get("lots") or o.get("volume"),
                       t, o.get("openPrice"), o.get("profit"), ("closed at %s, profit %s" % (r.get("closePrice"), r.get("profit"))) if ok else "FAILED %s" % str(r)[:200]))
        time.sleep(3)
        op = PX._api(A, "OpenedOrders"); out.append("Still open: %s" % (len(op) if isinstance(op, list) else op))
        s = PX._api(A, "AccountSummary"); out.append("After: balance %s · equity %s" % (PX._find(s, ("balance",)), PX._find(s, ("equity",))))
finally:
    os.remove(A.HDR)
open(os.path.join(HERE, "prop_close.txt"), "w").write("\n".join(out) + "\n"); print("\n".join(out))
