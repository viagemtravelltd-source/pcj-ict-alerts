"""One TEST card to PcJ's chat only: the gold 1R Liquidity Map SIGNAL format, built from the latest gold snapshot
(state/live.json). Clearly marked TEST, not a trade. Run by .github/workflows/lm-test.yml (PcJ's chat secrets only)."""
import importlib.util, json, os, sys, time
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
sp = importlib.util.spec_from_file_location("L", os.path.join(HERE, "lm_scan_v21.py")); L = importlib.util.module_from_spec(sp); sp.loader.exec_module(L)
g = json.load(open(os.path.join(HERE, "state", "live.json")))["syms"]["XAUUSD"]
tr = dict(g["tr"]); px = g["price"]; sg = 1 if g.get("dir") == "bullish" else -1; risk = 15.0
now = int(time.time()); entry = round(px, 2); stop = round(entry - sg * risk, 2)
up = lambda k: tr.get(k) == ("bullish" if sg == 1 else "bearish")
c = dict(sym="XAUUSD", setup="A", sg=sg, trends=tr, evidence="PAPER", fired=now - 60, kind="PD", level=round(entry - sg * 6, 2),
         st=dict(W1=up("W1"), D1=up("D1"), H4=up("H4"), H1=up("H1"), M15=True, zone=True, array=True, session=True), pos=35, score=7,
         grade=g.get("grade") or "B", spread=0.2, expires=now + 7200, entry=entry, stop=stop, risk=risk, dg=2, pip=0.01, contract=100, range20=35,
         amdx=g.get("amdx") or [])
c["T_liq"] = [round(entry + sg * 1.8 * risk, 2)]; c["T"] = [entry + sg * risk]; c["exit_1r"] = True
txt = L.card(c, {})
ok = L.telegram("🧪 TEST — NOT A TRADE. Format check of the new gold Liquidity Map SIGNAL (1R exit) built from the live gold price.\n" + txt,
                False, "XAUUSD", only="pcj", label="🟩 [LIQUIDITY MAP v2.1] · TEST\n")
print("sent" if ok else "not sent")
