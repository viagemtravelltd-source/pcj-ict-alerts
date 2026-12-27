"""Live alert review (27 Dec 2026): resolves every live alert / order in backtest/live_review_in.json on feed candles
(M15 where covered, else H1; stop first when one candle touches both; open trades marked at the last close).
Read-only feed calls. Writes backtest/results/live_review.json."""
import json, os, sys, tempfile, time
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, os.path.dirname(HERE)); sys.argv = sys.argv[:1]
import alert_scan as A
NOW = int(time.time())
fd, A.HDR = tempfile.mkstemp(); os.write(fd, ("x-api-key: " + A.KEY).encode()); os.close(fd); os.chmod(A.HDR, 0o600)
T = json.load(open(os.path.join(HERE, "live_review_in.json"))); out = []; cache = {}
try:
    for sym in sorted({x["sym"] for x in T}):
        bs = sym + A.CFG.get("broker_suffix", "")
        try:
            cache[sym] = {"M15": [dict(b, e=b["t"] + 900) for b in A.bars(bs, "M15", [1001, 600]) if b["t"] + 900 <= NOW],
                          "H1": [dict(b, e=b["t"] + 3600) for b in A.bars(bs, "H1", [800, 500]) if b["t"] + 3600 <= NOW]}
        except Exception as e: print("fetch", sym, e); cache[sym] = {"M15": [], "H1": []}
finally:
    os.remove(A.HDR)
for x in T:
    C = cache.get(x["sym"], {}); M = C.get("M15", [])
    B = M if M and M[0]["t"] <= x["t"] else C.get("H1", [])
    bars = [b for b in B if b["t"] >= x["t"] - (x["t"] % (900 if B is M else 3600))]
    sg, e, st, tg = x["sg"], x["entry"], x["stop"], x["tgt"]; risk = (e - st) * sg; r = None; why = None; texit = None
    if risk <= 0 or not bars: out.append(dict(x, R=None, why="no data")); continue
    for b in bars:
        if (sg == 1 and b["l"] <= st) or (sg == -1 and b["h"] >= st): r, why, texit = -1.0, "stop", b["e"]; break
        if (sg == 1 and b["h"] >= tg) or (sg == -1 and b["l"] <= tg): r, why, texit = round((tg - e) * sg / risk, 2), "target", b["e"]; break
    if r is None: r, why = round((bars[-1]["c"] - e) * sg / risk, 2), "open"
    out.append(dict(x, R=r, why=why, exit=texit, tf="M15" if B is M else "H1"))
json.dump(out, open(os.path.join(HERE, "results", "live_review.json"), "w"))
print("resolved", len(out))
