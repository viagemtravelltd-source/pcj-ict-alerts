"""Re-score the live Liquidity Map cards (state/cards.json) at other targets (17 Dec 2026, PcJ "try it with tp1").
Raid cards: same entry / stop as the card, target 1R / 1.5R / 2R (2R = what the scanner logs). ARMED cards: the limit
fill as logged, target TP1 (as logged) and 2R. 24 h max, closed candles. Read-only feed calls; prints a report."""
import collections, importlib.util, json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__)); LM = os.path.join(os.path.dirname(HERE), "liquidity-map"); sys.path.insert(0, LM)
sys.argv = sys.argv[:1]
sp = importlib.util.spec_from_file_location("L", os.path.join(LM, "lm_scan_v21.py")); L = importlib.util.module_from_spec(sp); sp.loader.exec_module(L)
cards = json.load(open(os.path.join(LM, "state", "cards.json")))
syms = sorted({c["sym"] for c in cards}); L.watchlist = lambda now: syms
class A: from_dir = None; dry_run = True
data, now = L.load_all(A)

def sim(c, R):
    if c["sym"] not in data: return None
    M = [b for b in data[c["sym"]][0]["M15"] if b["t"] >= c["t"] and b["t"] + 900 <= now]
    sg, e, st = c["sg"], c["entry"], c["stop"]; risk = (e - st) * sg
    if risk <= 0 or not M: return None
    if c["kind"] == "armed":
        i = next((i for i, b in enumerate(M) if (b["l"] <= e if sg == 1 else b["h"] >= e)), None)
        if i is None or (M[i]["t"] - c["t"]) > 10 * 3600: return None
        M = M[i:]
    tgt = c["tp1"] if R == "tp1" else e + sg * R * risk
    t_end = M[0]["t"] + 24 * 3600
    for b in M:
        if b["t"] > t_end: return round((b["o"] - e) * sg / risk, 2)
        if (sg == 1 and b["l"] <= st) or (sg == -1 and b["h"] >= st): return -1.0
        if (sg == 1 and b["h"] >= tgt) or (sg == -1 and b["l"] <= tgt): return round((tgt - e) * sg / risk, 2)
    return None if now < t_end else round((M[-1]["c"] - e) * sg / risk, 2)

def row(lab, rows, R):
    r = [x for x in (sim(c, R) for c in rows) if x is not None]
    if not r: return "%-34s %-4s none" % (lab, R)
    g = sum(a for a in r if a > 0); l = -sum(a for a in r if a < 0)
    return "%-34s %-4s n=%4d  win %3d%%  net %+7.1fR  avg %+.2f  PF %.2f" % (lab, R, len(r), round(100 * sum(a > 0 for a in r) / len(r)), sum(r), sum(r) / len(r), g / l if l else 0)

raid = [c for c in cards if c["kind"] == "raid"]; armed = [c for c in cards if c["kind"] == "armed"]
groups = [("raid, all", raid)] + [("raid " + v, [c for c in raid if c.get("verdict") == v]) for v in
          ("REVERSAL candidate", "BREAKOUT CONFIRMED — retest held", "CONTINUATION candidate", "UNCLEAR")] + \
         [("raid score 8+", [c for c in raid if c.get("rs", 0) >= 8]), ("raid in London / NY AM", [c for c in raid if c.get("sess")]),
          ("raid kept (no UNCLEAR / CONT.)", [c for c in raid if c.get("verdict") in ("REVERSAL candidate", "BREAKOUT CONFIRMED — retest held")])]
out = ["Live LM cards %s to %s, re-scored (feed candles; 24 h max)" % (time.strftime("%d %b", time.gmtime(min(c["t"] for c in cards))), time.strftime("%d %b %H:%M UTC", time.gmtime(now)))]
for lab, g in groups:
    for R in (1, 1.5, 2): out.append(row(lab, g, R))
    out.append("")
for R in ("tp1", 2): out.append(row("ARMED limit cards", armed, R))
res = {}
for lab, g in groups[1:3] + groups[5:]:
    for c in g:
        for R in (1, 2):
            v = sim(c, R)
            if v is not None: res.setdefault(lab, {}).setdefault(c["sym"], {}).setdefault(str(R), []).append(v)
json.dump(res, open(os.path.join(HERE, "results", "lm_cards_by_pair.json"), "w"))
txt = "\n".join(out); print(txt); open(os.path.join(HERE, "results", "lm_cards_tp.txt"), "w").write(txt + "\n")
