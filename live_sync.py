"""Builds the data for the "v3.11 Live" page from the
snapshot v311_scan.py keeps in v311_state.json["live"]. With --page prints live.json (published beside the page);
without it, db_write ops. H1 bars are packed:
h1 = {"t0": first bar open (unix), "sc": price unit, "b": base, "s": "o,h,l,c,hrs;..." in base-36 units of sc relative to b}."""
import json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__))
L = json.load(open(os.path.join(HERE, "v311_state.json"))).get("live") or {}
def b36(n):
    s = "-" if n < 0 else ""; n = abs(n); d = ""
    while True:
        n, r = divmod(n, 36); d = "0123456789abcdefghijklmnopqrstuvwxyz"[r] + d
        if not n: return s + d
ops = []
for sym, d in sorted((L.get("syms") or {}).items()):
    bars = d.get("h1") or []
    if bars:
        p = abs(bars[-1][4]); sc = 0.01 if p >= 100 else 0.001 if p >= 10 else 0.00001
        if sym in ("BTCUSD", "USTEC"): sc = 1.0
        b = round(bars[0][1] / sc)
        s = ";".join(",".join([b36(round(v / sc) - b) for v in x[1:5]] + [b36((x[0] - bars[0][0]) // 3600)]) for x in bars)   # o,h,l,c,hours since t0
        d = dict(d, h1=dict(t0=bars[0][0], sc=sc, b=b, s=s))
    ops.append(dict(op="set", path="live/" + sym, data=d))
ops.append(dict(op="set", path="meta/status", data=dict(updated=L.get("updated"), n=len(ops))))
if "--page" in sys.argv:          # live.json for the page (published beside index.html): v3.11 + ICT v2.4 snapshots
    try: I = json.load(open(os.path.join(HERE, "state.json"))).get("live") or {}
    except Exception: I = {}
    try: LMJ = json.load(open(os.path.join(HERE, "liquidity-map", "state", "live.json")))
    except Exception: LMJ = {}
    try:                                                                       # 14 Dec 2026: TTA Cake scanner (snapshot + paper log)
        CS = json.load(open(os.path.join(HERE, "cake_state.json"))); CL = json.load(open(os.path.join(HERE, "cake_alerts.json")))
        CK = dict(health=CS.get("health"), live=CS.get("live") or {}, trades=CL[-80:])
    except Exception: CK = {}
    json.dump(dict(cake=CK, updated=L.get("updated"), syms={o["data"]["sym"]: o["data"] for o in ops if o["path"].startswith("live/")},
                   ict_updated=I.get("updated"), ict=I.get("syms") or {}, lm=LMJ), sys.stdout, separators=(",", ":"))
else:
    json.dump(ops, sys.stdout, separators=(",", ":"))
