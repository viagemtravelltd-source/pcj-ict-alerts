"""WEIGHTY — the gold pathway for PcJ's chat (10 Dec 2026, named WEIGHTY at PcJ's request): Liquidity Map v2.1 gold SIGNALs only, in the 1R version (100% at 1R, W1 shown).
Same analysis and the same SIGNAL rules as lm_scan_v21.py (Setup A, RR 1.5+ to the first liquidity level, score 6/9+, strict
validation, fresh CHoCH, spread), on XAUUSD only. Own state (state/gold_pcj_sent.json) and own paper log
(state/gold_pcj_alerts.json). Sends to PcJ's chat (TG_*) only; run by .github/workflows/lm-gold.yml. Nothing else is sent."""
import argparse, importlib.util, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
sp = importlib.util.spec_from_file_location("L", os.path.join(HERE, "lm_scan_v21.py")); L = importlib.util.module_from_spec(sp); sp.loader.exec_module(L)
SYM = "XAUUSD"; STATE = os.path.join(HERE, "state", "gold_pcj_sent.json"); LOGF = os.path.join(HERE, "state", "gold_pcj_alerts.json")
L.watchlist = lambda now: [SYM]
_sp = importlib.util.spec_from_file_location("PX", os.path.join(os.path.dirname(HERE), "prop_exec.py")); PX = importlib.util.module_from_spec(_sp); _sp.loader.exec_module(PX)


class PXA:                                         # adapter: prop_exec calls api(ep, _acct=<prop account>, ...) through this scanner's feed call
    @staticmethod
    def api(ep, _acct=None, **q):
        old = os.environ.get("MT5API_ACCOUNT", "")
        if _acct: os.environ["MT5API_ACCOUNT"] = _acct
        try: return L.api(ep, **q)
        except SystemExit as e: return {"error": str(e)[:120]}          # the feed call exits on 401 / 403: never let that stop WEIGHTY
        finally: os.environ["MT5API_ACCOUNT"] = old
_sp = importlib.util.spec_from_file_location("NG", os.path.join(os.path.dirname(HERE), "news_guard.py")); NG = importlib.util.module_from_spec(_sp); _sp.loader.exec_module(NG)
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
    try: NG.flush(state, lambda t_: L.telegram(t_, a.dry_run, SYM, only="pcj", label=LABEL + "\n"), now)
    except Exception as e: print("news flush failed:", type(e).__name__)
    today = L.wat(now, "%Y-%m-%d"); day = state.setdefault("day|" + today, {})       # near misses of the day, for the NO TRADE note
    room = cfg.get("min_room", 1.25)                                            # 10 Dec 2026 12:30: room to the first liquidity level 1.25R+ (was 1.5R)
    win = cfg.get("choch_window_min", 60) * 60                                  # 10 Dec 2026: CHoCH within 1 h of the sweep H1 close (backtest PF 2.02 vs 1.50 at 10 h)
    for c in sorted(cands, key=lambda c: -c["score"]):
        if not c["fired"] or c.get("stage2") or c["setup"] != "A": continue
        key = f"{c['sym']}|{c['setup']}|{c['sg']}|{c['fired']}"
        if L.wat(c["fired"], "%Y-%m-%d") == today and key not in day:
            why = [w for w, bad in (("CHoCH %d min after the sweep (max %d)" % ((c["fired"] - c["raid_end"]) // 60, win // 60), bool(c.get("raid_end")) and c["fired"] - c["raid_end"] > win),
                                    ("room %.1fR < %g" % (c["rr"], room), c["rr"] < room), ("score %d/9 < %d" % (c["score"], L.MIN_SCORE), c["score"] < L.MIN_SCORE),
                                    ("spread too wide", not c["spread_ok"]), ("already hit " + str(c["outcome"]), c["outcome"] is not None)) if bad]
            if why: day[key] = dict(side="BUY" if c["sg"] == 1 else "SELL", entry=round(c["entry"], 2), t=c["fired"], why=", ".join(why))
        if c.get("raid_end") and c["fired"] - c["raid_end"] > win: continue
        ok = (now - c["fired"] <= 45 * 60 and now < c["expires"] and c["outcome"] is None and not c["blocked"] and c["spread_ok"]
              and c["rr"] >= room and c["score"] >= L.MIN_SCORE and not late_fri and key not in state)
        if not ok: continue
        if cfg.get("paused"): state[key] = now; continue
        good, why = L.validate(c, data, now)
        if not good:
            print("REJECTED", key, "-", why); state[key] = now
            day[key] = dict(side="BUY" if c["sg"] == 1 else "SELL", entry=round(c["entry"], 2), t=c["fired"], why=why.split(" rejected: ")[-1].split(" (")[0]); continue
        c["amdx"] = L.amdx_lines(SYM, data, now)
        c["T_liq"] = c["T"]; c["T"] = [c["entry"] + c["sg"] * c["risk"]]; c["exit_1r"] = True
        txt = L.card(c, quotes).replace("Why: Liquidity Map Setup A", "Why: WEIGHTY — Liquidity Map Setup A rules")
        txt = txt.replace("Exit rule (gold, 10 Dec 2026)", "CHoCH %d min after the sweep H1 close (window %d min)\nExit rule (gold, 10 Dec 2026)" % ((c["fired"] - c["raid_end"]) // 60, win // 60))
        txt = txt.replace("passed the 1.5R-to-liquidity entry rule", "room %.2fR to the first liquidity level (rule %gR+)" % (c["rr"], room))
        txt = txt.replace("Backtest 10 Dec 2026, gold ~17 months, RR 1.5+ entries, 1R exit: 61 trades, 59% win, PF 1.50, positive in both halves",
                          "Backtest 10 Dec 2026, gold ~17 months, WEIGHTY rules (1 h CHoCH, room 1.25R+, 1R exit): 63 trades, 59% win, PF 1.43, positive in both halves")
        held_ = NG.window(SYM, now)
        if NG.gate(state, key, txt, SYM, lambda t_: L.telegram(t_, a.dry_run, SYM, only="pcj", label=LABEL + "\n"), now):   # sent, or held around high-impact news
            state[key] = now; sent += 1; L.log_alert(log, c, key, now); state["sent|" + today] = now
            if not held_ and not a.dry_run:                                        # FTMO prop account (prop_exec.py, system WEIGHTY): live cards only
                try: m_ = PX.run(PXA, json.load(open(os.path.join(os.path.dirname(HERE), "config.json"))), state, SYM,
                                 dict(sg=c["sg"], entry=c["entry"], stop=c["stop"], tgt=c["T"][0]), key, now, system="WEIGHTY")
                except Exception as e: m_ = "🤖 PROP %s (WEIGHTY) — not placed: error %s" % (SYM, type(e).__name__)
                if m_: PX.notify(m_)                                              # FTMO notice (18 Dec 2026: only FTMO reaches PcJ)
    # NO TRADE note (PcJ's directive, 10 Dec 2026): once a weekday, first scan from 9:00 PM WAT, when WEIGHTY sent nothing that day.
    wn = L.dt.datetime.fromtimestamp(now, L.WAT)
    if cfg.get("no_trade_note", True) and wn.weekday() < 5 and wn.hour >= 21 and "sent|" + today not in state and "notrade|" + today not in state:
        g = data[SYM][1]["quote"]; px = (g["bid"] + g["ask"]) / 2
        near = sorted(day.values(), key=lambda x: x["t"])[-4:]
        L_ = ["NO TRADE — XAUUSD · %s" % wn.strftime("%a %d %b %Y"), "No gold setup met every WEIGHTY rule today. Capital preserved.",
              "Gold %.2f at %s WAT." % (px, wn.strftime("%I:%M %p").lstrip("0"))]
        if near:
            L_.append("Closest setups, and why they were rejected:")
            L_ += ["· %s %.2f (%s WAT) — %s" % (x["side"], x["entry"], L.wat(x["t"], "%I:%M %p").lstrip("0"), x["why"]) for x in near]
        else: L_.append("No sweep-and-CHoCH setup formed on gold today.")
        L_.append("Scanning continues tomorrow. Rules: sweep, M15 CHoCH within %d min, room %gR+, score 6/9+, 1R exit." % (win // 60, room))
        if L.telegram("\n".join(L_), a.dry_run, SYM, only="pcj", label=LABEL + "\n"): state["notrade|" + today] = now
    try:                                                                       # 11 Dec 2026: the three-system ALIGNMENT card (07:01 / 12:31 WAT digests) to PcJ's chat too
        ap_ = os.path.join(HERE, "state", "alignment_last.json")
        if os.path.exists(ap_):
            al_ = json.load(open(ap_))
            if al_["t"] > state.get("align_sent", 0) and now - al_["t"] <= 3600 and L.telegram(al_["text"], a.dry_run, None, only="pcj"): state["align_sent"] = al_["t"]
    except Exception as e: print("alignment copy failed:", type(e).__name__, e)
    for k in [k for k in state if k.startswith(("day|", "sent|", "notrade|")) and k.split("|")[1] < L.wat(now - 7 * 86400, "%Y-%m-%d")]: state.pop(k)
    if not (a.dry_run or a.from_dir):
        json.dump(state, open(STATE, "w"), indent=0); json.dump(log, open(LOGF, "w"), indent=0)
    print("WEIGHTY: candidates %d, sent %d" % (len(cands), sent))
    if not (a.dry_run or a.from_dir):                                          # MT4 levels files (mt4_export.py), committed with liquidity-map/state
        try:
            spx = importlib.util.spec_from_file_location("X", os.path.join(os.path.dirname(HERE), "mt4_export.py")); X = importlib.util.module_from_spec(spx); spx.loader.exec_module(X)
            print("mt4 files:", X.write())
        except Exception as e: print("mt4 export failed:", type(e).__name__, e)
    # OPTION2 (10 Dec 2026): raid-reversal cards, score 8/9+, XAUUSD + XAGUSD, PcJ's chat only. Runs here so it joins the loop at the next
    # slot (this caller already blanks Dayo's LM_TG_*). Own process, own state (state/option2_sent.json); a failure never stops WEIGHTY.
    try:
        import subprocess
        subprocess.run([sys.executable, os.path.join(HERE, "lm_option2.py")] + (["--dry-run"] if a.dry_run else []) + (["--from-dir", a.from_dir] if a.from_dir else []), timeout=300)
    except Exception as e: print("OPTION2 failed:", type(e).__name__, e)


if __name__ == "__main__":
    main()
