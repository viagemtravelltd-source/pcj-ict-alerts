"""Builds the documents for the "v3.11 Live" page (artifact database, collection "live" + doc "meta/status") from the
snapshot v311_scan.py keeps in v311_state.json["live"]. Prints one JSON array of db_write ops. H1 bars are packed:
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
json.dump(ops, sys.stdout, separators=(",", ":"))
