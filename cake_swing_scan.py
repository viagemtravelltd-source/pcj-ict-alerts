#!/usr/bin/env python3
"""TTA Cake swing rule: PAPER-ONLY scanner (prompt "TTA Cake Setup" v1.7, section 11A; added 13 Dec 2026).

Rule, exactly as backtested: three-candle H4 fractal in the direction of the H4 trend (close-based structure on
merged H4 bars), entry on the close of the next H4 candle in that direction that closes beyond the fractal's
right-hand candle (2nd or 3rd bar after the fractal). Stop = the further of 2 x H4 ATR14 and the fractal extreme
(+0.15 x ATR). Target 2R, stop to entry once +1R is touched. One paper position per symbol at a time.

This script NEVER places, modifies or closes an order and imports none of the execution modules. It only reads
candles (GET), keeps a paper log in cake_swing.json and sends Telegram messages marked PAPER.
Backtest behind it (Exness, about 18 months, 2R with breakeven at +1R): XAUUSD 65 trades +0.32R, XAGUSD 73 +0.26R,
EURUSD 45 +0.25R. Not a proven edge: the point of this log is to see whether live results match.
"""
import calendar, datetime as dt, importlib.util, json, os, subprocess, tempfile, time, urllib.parse, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__))
_s = importlib.util.spec_from_file_location("eng", os.path.join(HERE, "pcj_ict_engine.py")); eng = importlib.util.module_from_spec(_s); _s.loader.exec_module(eng)
SYMBOLS = ["XAUUSD", "XAGUSD", "EURUSD"]
LOG = os.path.join(HERE, "cake_swing.json"); BASE = "https://app.metatraderapi.net"
KEY = os.environ.get("MT_API_KEY", "").strip(); UID = os.environ.get("MT_ACCOUNT_ID", "").strip()
TG_T = os.environ.get("TG_BOT_TOKEN", "").strip(); TG_C = os.environ.get("TG_CHAT_ID", "").strip()
NOW = int(time.time()); HDR = None; WAT = dt.timezone(dt.timedelta(hours=1))
wat = lambda t: dt.datetime.fromtimestamp(t, WAT).strftime("%a %d %b %I:%M %p")


def api(ep, **q):
    q["id"] = UID
    for att in (1, 2):
        r = subprocess.run(["curl", "-sS", "-m", "45", "-A", "curl/8.5.0", "-H", "@" + HDR, "-w", "\n%{http_code}", f"{BASE}/{ep}?{urllib.parse.urlencode(q)}"], capture_output=True, text=True)
        body, _, code = r.stdout.rpartition("\n")
        if code == "200":
            try: return json.loads(body)
            except Exception: return None
        if att == 1 and code in ("000", "429", "500", "502", "503", "504"): time.sleep(8); continue
        return None


def bars(bsym, tf, n, length):
    tu = lambda s: calendar.timegm(dt.datetime.fromisoformat(s.replace("Z", "")).timetuple())
    d = api("PriceHistoryEx", symbol=bsym, timeFrame=tf, numBars=n, **{"from": NOW})
    if not (isinstance(d, list) and d): return []
    x = {tu(b["time"]): b for b in d}
    return [dict(t=k, e=k + length, o=v["openPrice"], h=v["highPrice"], l=v["lowPrice"], c=v["closePrice"]) for k, v in sorted(x.items())]


def signal(h4):
    """The swing signal on the LAST completed H4 bar, or None. Same code path as the backtest."""
    tr, _ = eng.structure(h4); A = eng.atr14(h4); m = len(h4) - 1
    if m < 20 or not A[m] or tr[m] is None: return None
    sd = 1 if tr[m] == "bull" else -1; x = h4[m]; a = A[m]
    lo = (lambda k: h4[k]["l"]) if sd == 1 else (lambda k: -h4[k]["h"])
    for i in (m - 2, m - 3):
        if not (lo(i) < lo(i - 1) and lo(i) < lo(i + 1)): continue
        ref = h4[i + 1]["h"] if sd == 1 else h4[i + 1]["l"]; p = h4[m - 1]
        if i == m - 3 and (p["c"] - p["o"]) * sd > 0 and (p["c"] - ref) * sd > 0: continue          # already triggered one bar earlier
        if (x["c"] - x["o"]) * sd > 0 and (x["c"] - ref) * sd > 0:
            ext = h4[i]["l"] if sd == 1 else h4[i]["h"]; c = x["c"]
            stop = min(c - 2 * a, ext - 0.15 * a) if sd == 1 else max(c + 2 * a, ext + 0.15 * a); risk = (c - stop) * sd
            return dict(side=sd, entry=c, stop=stop, risk=risk, tgt=c + sd * 2 * risk, one=c + sd * risk, t=x["e"], atr=a, fractal=ext)
    return None


def update(tr, h1):
    """Walk completed H1 bars after the entry: stop first (both in one bar = loss), then target, then breakeven move."""
    sd = tr["side"]
    for b in h1:
        if b["t"] < tr["t"] or b["e"] <= tr.get("seen", 0): continue
        stop = tr["entry"] if tr.get("be") else tr["stop"]
        if (sd == 1 and b["l"] <= stop) or (sd == -1 and b["h"] >= stop): tr.update(status="breakeven" if tr.get("be") else "stopped", R=0.0 if tr.get("be") else -1.0, exit_t=b["e"]); return
        if (sd == 1 and b["h"] >= tr["tgt"]) or (sd == -1 and b["l"] <= tr["tgt"]): tr.update(status="target", R=2.0, exit_t=b["e"]); return
        if not tr.get("be") and ((sd == 1 and b["h"] >= tr["one"]) or (sd == -1 and b["l"] <= tr["one"])): tr["be"] = True
        tr["seen"] = b["e"]


def send(text):
    text = "🧪 PAPER ONLY · TTA Cake swing (not a trade instruction)\n" + text
    if not (TG_T and TG_C): print("--- dry run ---\n" + text + "\n"); return
    try:
        d = urllib.parse.urlencode(dict(chat_id=TG_C, text=text, disable_web_page_preview="true")).encode()
        urllib.request.urlopen(urllib.request.Request("https://api.telegram.org/bot%s/sendMessage" % TG_T, data=d), timeout=30)
    except Exception as e: print("telegram send failed:", type(e).__name__)


def tally(trades):
    done = [t for t in trades if t.get("R") is not None]
    if not done: return "no closed paper trades yet"
    return "%d closed · %d target, %d breakeven, %d stopped · total %+.1fR · average %+.2fR" % (len(done), sum(t["status"] == "target" for t in done), sum(t["status"] == "breakeven" for t in done), sum(t["status"] == "stopped" for t in done), sum(t["R"] for t in done), sum(t["R"] for t in done) / len(done))


def main():
    global HDR
    S = json.load(open(LOG)) if os.path.exists(LOG) else dict(trades=[], last_summary="")
    if not (KEY and UID): print("no MT_API_KEY / MT_ACCOUNT_ID: nothing to do"); return
    fd, HDR = tempfile.mkstemp(); os.write(fd, ("x-api-key: " + KEY + "\n").encode()); os.close(fd); os.chmod(HDR, 0o600)
    try:
        for sym in SYMBOLS:
            bs = sym + "m"; h4 = [b for b in eng.merge_h4(bars(bs, "H4", 1001, 14400))[0] if b["e"] <= NOW]; h1 = [b for b in bars(bs, "H1", 1001, 3600) if b["e"] <= NOW]
            if len(h4) < 200 or not h1: print(sym, "no data this run"); continue
            dg = lambda v: ("%.5f" if v < 20 else "%.3f" if v < 500 else "%.2f") % v
            for tr in [t for t in S["trades"] if t["sym"] == sym and t.get("R") is None]:
                was_be = tr.get("be"); update(tr, h1)
                if tr.get("R") is not None:
                    send("%s %s closed: %s (%+.1fR) at %s WAT.\nPaper log: %s" % (sym, "long" if tr["side"] == 1 else "short", tr["status"], tr["R"], wat(tr["exit_t"]), tally(S["trades"])))
                elif tr.get("be") and not was_be:
                    send("%s %s reached +1R: paper stop moved to entry %s." % (sym, "long" if tr["side"] == 1 else "short", dg(tr["entry"])))
            g = signal(h4)
            if g and NOW - g["t"] <= 3 * 3600 and not any(t["sym"] == sym and (t.get("R") is None or t["t"] == g["t"]) for t in S["trades"]):
                S["trades"].append(dict(g, sym=sym)); sd = "LONG" if g["side"] == 1 else "SHORT"
                send("%s %s · H4 fractal with the H4 trend, signal bar closed %s WAT\nEntry %s · Stop %s · Target (2R) %s · stop to entry at %s (+1R)\nRisk per unit %s (2 x H4 ATR or beyond the fractal at %s)\nBacktest for this rule: gold +0.32R/65, silver +0.26R/73, EURUSD +0.25R/45. Unproven; logged to compare live with the backtest.\nPaper log: %s"
                     % (sym, sd, wat(g["t"]), dg(g["entry"]), dg(g["stop"]), dg(g["tgt"]), dg(g["one"]), dg(g["risk"]), dg(g["fractal"]), tally(S["trades"])))
            else:
                print(sym, "no new signal", "| open paper trade" if any(t["sym"] == sym and t.get("R") is None for t in S["trades"]) else "")
        wk = dt.datetime.fromtimestamp(NOW, WAT)
        if wk.weekday() == 5 and S.get("last_summary") != wk.strftime("%G-%V"):
            S["last_summary"] = wk.strftime("%G-%V"); op = [t for t in S["trades"] if t.get("R") is None]
            send("Weekly paper scorecard (%s)\n%s\nOpen: %s\nBacktest to beat: about +0.25R to +0.32R per trade." % (wk.strftime("%d %b %Y"), tally(S["trades"]), ", ".join("%s %s" % (t["sym"], "long" if t["side"] == 1 else "short") for t in op) or "none"))
    finally:
        os.remove(HDR)
    json.dump(S, open(LOG, "w"), indent=1)


if __name__ == "__main__": main()
