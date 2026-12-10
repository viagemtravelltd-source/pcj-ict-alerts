"""Review of the ICT scanner's trade alerts since a date (10 Dec 2026).
The paper-trade log stopped on Wed 09 Dec 04:12 WAT (the Friday-close rollback dropped it). This replays the scanner at the
moment each missing alert was sent, rebuilds the trade it carried (entry, stop, target), then scores every alert since the
start date on M15 bars up to now with the scanner's own rules. Writes the merged log to ict_alerts.json and prints a summary.
Reads prices only. Sends nothing."""
import datetime as dt, json, os, sys, tempfile, time, importlib.util
HERE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sp = importlib.util.spec_from_file_location("A", os.path.join(HERE, "alert_scan.py")); A = importlib.util.module_from_spec(sp); sp.loader.exec_module(A)
A.TG_T = A.TG_C = ""                                                          # never send
fd, A.HDR = tempfile.mkstemp(); os.write(fd, ("x-api-key: " + A.KEY).encode()); os.close(fd); os.chmod(A.HDR, 0o600)
START = int(dt.datetime(2026, 12, 7, tzinfo=dt.timezone(dt.timedelta(hours=1))).timestamp())
REAL = int(time.time())
state = json.load(open(os.path.join(HERE, "state.json")))
log = json.load(open(A.LOG_PATH)); have = {r.get("id") for r in log} | {r.get("id") for r in state.get("ict_log") or []}
todo = sorted((v, k) for k, v in state["sent"].items() if v >= START and k.split("|")[0] in ("F", "S1", "PDE", "REF") and k not in have)
print("missing from the log:", len(todo), file=sys.stderr)
for v, k in todo:
    sym = k.split("|")[1]; A.LOG.clear(); A.NOW = int(v) - 30                  # the slot that sent it (sent time is just after the scan)
    try: _, out, note = A.scan(sym)
    except Exception as e: print(k, "replay failed", type(e).__name__, e, file=sys.stderr); continue
    a = next((x for x in out or [] if x["key"] == k), None)
    if not a or not a.get("trade"): print(k, "not rebuilt:", note, "found" if a else "absent", file=sys.stderr); continue
    log.append(dict(a["trade"], id=k, alerted=int(v), fired_wat=A.wat(a["trade"]["fired"], "%a %d %b %Y, %I:%M %p"),
                    status="open", result_r=None, reason=None, exit=None, exit_wat=None, backfilled=True))
    print(k, "rebuilt", file=sys.stderr)
A.NOW = REAL; A.LOG.clear(); A.LOG.extend(log)
for sym in sorted({r["sym"] for r in log if r["status"] == "open"}):
    try: A.scan(sym)                                                          # scan() resolves this symbol's open trades first
    except Exception as e: print(sym, "scoring failed", type(e).__name__, file=sys.stderr)
json.dump(A.LOG, open(A.LOG_PATH, "w"), indent=0)
wk = [r for r in A.LOG if r["alerted"] >= START]
print(json.dumps(dict(generated=REAL, since=START, trades=wk), indent=0))
os.remove(A.HDR)
