"""Catch-up for Liquidity Map v2.1 (10 Dec 2026): the scanner was deleted Wed 09 Dec 16:54 WAT and reinstated Thu 10 Dec 08:07.
Replays every 30 minutes of that gap with the live rules (analyse + the SIGNAL gate + strict validation) and sends the second
chat (Dayo, LM_TG_*) one catch-up summary, then each missed SIGNAL card marked MISSED with how it has done since.
Run once from the catchup workflow. Usage: python3 liquidity-map/catchup_v21.py START_UNIX [END_UNIX] [--dry-run]"""
import os, sys, argparse, datetime as dt
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.environ.pop("TG_BOT_TOKEN", None); os.environ.pop("TG_CHAT_ID", None)         # second chat only
import lm_scan_v21 as L

ap = argparse.ArgumentParser(); ap.add_argument("start", type=int); ap.add_argument("end", type=int, nargs="?"); ap.add_argument("--dry-run", action="store_true")
a = ap.parse_args()
data, now = L.load_all(argparse.Namespace(from_dir=None)); end = a.end or now
quotes = {s: (m["quote"]["bid"] + m["quote"]["ask"]) / 2 for s, (C, m) in data.items()}
print("loaded", len(data), "instruments:", " ".join(sorted(data)), file=sys.stderr); seen = 0
W = lambda t, f="%a %H:%M": dt.datetime.fromtimestamp(t, L.WAT).strftime(f)
found, rejected = {}, 0
for t in range(a.start, end, 1800):
    nyn = dt.datetime.fromtimestamp(t, L.NY); late_fri = nyn.weekday() == 4 and nyn.hour >= 12
    for s, (C, m) in data.items():
        try: cands = L.analyse(s, C, m, t)
        except Exception as e: print(s, W(t), "analyse failed:", type(e).__name__); continue
        for c in cands:
            if not c["fired"] or c.get("stage2") or not (a.start <= c["fired"] <= end): continue
            seen += 1
            key = f"{c['sym']}|{c['setup']}|{c['sg']}|{c['fired']}"
            if key in found: continue
            ok = (t - c["fired"] <= 45 * 60 and t < c["expires"] and c["outcome"] is None and not c["blocked"] and c["evidence"] != "NOT SUPPORTED"
                  and c["spread_ok"] and c["rr"] >= 1.5 and c["score"] >= L.MIN_SCORE and not (late_fri and s not in L.CRYPTO))
            if not ok: continue
            good, why = L.validate(c, data, t)
            if not good: rejected += 1; continue
            found[key] = c
print("fired candidates seen in the window:", seen, file=sys.stderr)
# how each one has done since: the same candidate seen now
done = {}
for key, c in found.items():
    try:
        for x in L.analyse(c["sym"], data[c["sym"]][0], data[c["sym"]][1], now):
            if f"{x['sym']}|{x['setup']}|{x['sg']}|{x['fired']}" == key: done[key] = x.get("outcome"); break
    except Exception: pass
head = ["⏪ CATCH-UP — what Liquidity Map v2.1 would have sent while it was off",
        "Window: %s – %s WAT (scanner deleted, now reinstated)" % (W(a.start), W(end)),
        "SIGNALs that passed every live rule: %d · rejected by strict validation: %d" % (len(found), rejected)]
for key, c in sorted(found.items(), key=lambda kv: kv[1]["fired"]):
    head.append("• %s %s %s · Setup %s · fired %s WAT · now: %s" % (c["sym"], "BUY" if c["sg"] == 1 else "SELL", L.f(c, c["entry"]), c["setup"], W(c["fired"]), done.get(key) or "still open / no result yet"))
if not found: head.append("No SIGNAL passed the strict rules in that window — nothing was missed on the trade side.")
head.append("Missed SIGNALs follow as cards marked MISSED. The watchlist and today's brief come with the next normal run. Not financial advice.")
msgs = ["\n".join(head)] + ["⏪ MISSED (sent late — check price before acting)\n" + L.card(c, quotes, head="MISSED SIGNAL") + "\nResult since: " + (done.get(k) or "still open / no result yet")
                            for k, c in sorted(found.items(), key=lambda kv: kv[1]["fired"])]
for m_ in msgs:
    print(m_, "\n---")
    if not a.dry_run: L.telegram(m_, False, only="second")
