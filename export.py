"""Read-only candle export: PriceHistoryEx only. usage: export.py KEYDIR OUTDIR. Holds and prints no credentials."""
import calendar, datetime as dt, gzip, json, os, subprocess, sys, time
from urllib.parse import urlencode
kd, out = sys.argv[1], sys.argv[2]
uid = open(os.path.join(kd, ".uid")).read().strip(); hdr = "@" + os.path.join(kd, ".mtk")
PAGES = {"M15": 40, "H1": 12, "H4": 4, "D1": 1}
def api(**q):
    q["id"] = uid; code = ""
    for att in (1, 2, 3):
        r = subprocess.run(["curl", "-sS", "-m", "60", "-A", "curl/8.5.0", "-H", hdr, "-w", "\n%{http_code}", "https://app.metatraderapi.net/PriceHistoryEx?" + urlencode(q)], capture_output=True, text=True)
        body, _, code = r.stdout.rpartition("\n")
        if code == "200":
            try: return json.loads(body), code
            except Exception: return None, "non-json"
        time.sleep(5 * att)
    return None, code
tu = lambda s: calendar.timegm(dt.datetime.fromisoformat(s.replace("Z", "")).timetuple())
day = lambda t: dt.datetime.fromtimestamp(t, dt.timezone.utc).strftime("%Y-%m-%d %H:%M")
for sym in "XAUUSD EURUSD USOIL BTCUSD USTEC".split():
    for tf, pages in PAGES.items():
        allb = {}; frm = int(time.time()); code = ""
        for _ in range(pages):
            d, code = api(symbol=sym + "m", timeFrame=tf, numBars=2000 if tf == "D1" else 1001, **{"from": frm})
            if not isinstance(d, list) or not d: break
            n = len(allb)
            for b in d: allb.setdefault(tu(b["time"]), b)
            if len(allb) == n: break
            frm = min(allb); time.sleep(0.4)
        k = sorted(allb)
        if not k: print(sym, tf, "NO DATA", code); continue
        with gzip.open(os.path.join(out, f"{sym}_{tf}.csv.gz"), "wt") as f:
            for t in k:
                b = allb[t]; f.write(f'{t},{b["openPrice"]!r},{b["highPrice"]!r},{b["lowPrice"]!r},{b["closePrice"]!r},{b.get("spread")}\n')
        print(sym, tf, len(k), day(k[0]), day(k[-1]), flush=True)
