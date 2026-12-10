"""WEIGHTY — the gold pathway for PcJ's chat (10 Dec 2026, named WEIGHTY at PcJ's request): Liquidity Map v2.1 gold SIGNALs only, in the 1R version (100% at 1R, W1 shown).
Same analysis and the same SIGNAL rules as lm_scan_v21.py (Setup A, RR 1.5+ to the first liquidity level, score 6/9+, strict
validation, fresh CHoCH, spread), on XAUUSD only. Own state (state/gold_pcj_sent.json) and own paper log
(state/gold_pcj_alerts.json). Sends to PcJ's chat (TG_*) only; run by .github/workflows/lm-gold.yml. Nothing else is sent."""
import argparse, importlib.util, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
sp = importlib.util.spec_from_file_location("L", os.path.join(HERE, "lm_scan_v21.py")); L = importlib.util.module_from_spec(sp); sp.loader.exec_module(L)
SYM = "XAUUSD"; STATE = os.path.join(HERE, "state", "gold_pcj_sent.json"); LOGF = os.path.join(HERE, "state", "gold_pcj_alerts.json")
L.watchlist = lambda now: [SYM]
LABEL = "⚖️ [WEIGHTY · GOLD]"


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--from-dir")
    a = ap.parse_args()
    data, now = L.load_all(a)
    data = {s: v for s, v in data.items() if s == SYM}
    if not data: print("no gold data"); return
    quotes = {s: (m["quote"]["bid"] + m["quote"]["ask"]) / 2 for s, (_, m) in data.items()}
    C, m = data[SYM]; cands = L.analyse(SYM, C, m, now)
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    log = json.load(open(LOGF)) if os.path.exists(LOGF) else []
    L.resolve(log, data, now)
    nyn = L.dt.datetime.fromtimestamp(now, L.NY); late_fri = nyn.weekday() == 4 and nyn.hour >= 12; sent = 0
    cfg = L.LMC.get("weighty", L.LMC.get("gold_pcj", {}))
    for c in sorted(cands, key=lambda c: -c["score"]):
        if not c["fired"] or c.get("stage2") or c["setup"] != "A": continue
        win = cfg.get("choch_window_min", 60) * 60                              # 10 Dec 2026: CHoCH within 1 h of the sweep H1 close (backtest PF 2.02 vs 1.50 at 10 h)
        if c.get("raid_end") and c["fired"] - c["raid_end"] > win: continue
        key = f"{c['sym']}|{c['setup']}|{c['sg']}|{c['fired']}"
        ok = (now - c["fired"] <= 45 * 60 and now < c["expires"] and c["outcome"] is None and not c["blocked"] and c["spread_ok"]
              and c["rr"] >= 1.5 and c["score"] >= L.MIN_SCORE and not late_fri and key not in state)
        if not ok: continue
        if cfg.get("paused"): state[key] = now; continue
        good, why = L.validate(c, data, now)
        if not good: print("REJECTED", key, "-", why); state[key] = now; continue
        c["amdx"] = L.amdx_lines(SYM, data, now)
        c["T_liq"] = c["T"]; c["T"] = [c["entry"] + c["sg"] * c["risk"]]; c["exit_1r"] = True
        txt = L.card(c, quotes).replace("Why: Liquidity Map Setup A", "Why: WEIGHTY — Liquidity Map Setup A rules")
        txt = txt.replace("Exit rule (gold, 10 Dec 2026)", "CHoCH %d min after the sweep H1 close (window %d min; backtest 41 trades, 66%% win, PF 2.02)\nExit rule (gold, 10 Dec 2026)" % ((c["fired"] - c["raid_end"]) // 60, win // 60))
        if L.telegram(txt, a.dry_run, SYM, only="pcj", label=LABEL + "\n"): state[key] = now; sent += 1; L.log_alert(log, c, key, now)
    if not (a.dry_run or a.from_dir):
        json.dump(state, open(STATE, "w"), indent=0); json.dump(log, open(LOGF, "w"), indent=0)
    print("WEIGHTY: candidates %d, sent %d" % (len(cands), sent))


if __name__ == "__main__":
    main()
