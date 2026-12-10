"""Read-only M5 candle fetch for backtests (same feed and key files as pcj_ict_engine.py fetch). usage: fetch_m5.py SYMBOL KEYDIR OUTDIR [pages]"""
import calendar, datetime as dt, json, os, subprocess, sys, time
from urllib.parse import urlencode
sym, kd, out = sys.argv[1].upper(), sys.argv[2], sys.argv[3]; pages = int(sys.argv[4]) if len(sys.argv) > 4 else 110
uid = open(os.path.join(kd, ".uid")).read().strip(); hdr = "@" + os.path.join(kd, ".mtk")
def api(ep, **q):
    q["id"] = uid
    for att in (1, 2, 3):
        r = subprocess.run(["curl", "-sS", "-m", "60", "-A", "curl/8.5.0", "-H", hdr, "-w", "\n%{http_code}", f"https://app.metatraderapi.net/{ep}?{urlencode(q)}"], capture_output=True, text=True)
        body, _, code = r.stdout.rpartition("\n")
        if code == "200":
            try: return json.loads(body)
            except Exception: return None
        time.sleep(5 * att)
    return None
tu = lambda s: calendar.timegm(dt.datetime.fromisoformat(s.replace("Z", "")).timetuple())
allb = {}; frm = int(time.time())
for p in range(pages):
    d = api("PriceHistoryEx", symbol=sym + "m", timeFrame="M5", numBars=1001, **{"from": frm})
    if not isinstance(d, list) or not d: break
    new = 0
    for b in d:
        k = tu(b["time"])
        if k not in allb: allb[k] = b; new += 1
    if not new: break
    frm = min(allb)
bars = [dict(t=k, o=v["openPrice"], h=v["highPrice"], l=v["lowPrice"], c=v["closePrice"]) for k, v in sorted(allb.items())]
json.dump(bars, open(os.path.join(out, "m5.json"), "w"))
print("M5", sym, len(bars), "bars", dt.date.fromtimestamp(bars[0]["t"]) if bars else None)
