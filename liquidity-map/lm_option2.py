"""OPTION2 — raid-reversal pathway for PcJ's chat (10 Dec 2026, at PcJ's request). Separate from Dayo's Liquidity Map and from WEIGHTY.

Rule (backtest/raid_bt.py, 17 months, replay of the live raid_scan every 15 min, spread in):
  a Liquidity Map raid (previous day / week / month or Asia / London / NY session high-low) that is SWEPT or FAILED ACCEPTANCE,
  reversal score 8/9 or more the first time the stage is seen, M15 MSS already printed (10 Dec 2026 22:19; without it PF 0.79), on the shortlisted instruments only (XAUUSD, XAGUSD; EURUSD and USOIL
  added 10 Dec 2026 23:15: the only instruments of 33 positive in both halves of the data at TP1 and at 2R;
  EURCAD and GBPJPY added 11 Dec 2026 06:38 and removed 07:41 at PcJ's request). SELL after a high is raided, BUY after a low.
  Entry at the price at the card, SL 0.15 x H1 ATR beyond the raid extreme, TP1 1R, TP2 2R, close after 24 h.
  Gold + silver, score 8+: 195 trades · TP1 only 55% win PF 1.31 (+21R) · hold to 2R 49% win PF 1.51 (+39R).

Own state (state/option2_sent.json). Sends to PcJ's chat (TG_*) only; Dayo's chat (LM_TG_*) is blanked by the caller.
News hold as the other cards. FTMO prop orders from 11 Dec 2026 (prop_exec.py, system OPTION2, 2R target). Config: config.json liquidity_map.option2 {enabled, symbols, min_score}."""
import argparse, importlib.util, json, os, sys
HERE = os.path.dirname(os.path.abspath(__file__)); sys.path.insert(0, HERE)
sp = importlib.util.spec_from_file_location("L2", os.path.join(HERE, "lm_scan_v21.py")); L = importlib.util.module_from_spec(sp); sp.loader.exec_module(L)
_ex = importlib.util.spec_from_file_location("EX", os.path.join(os.path.dirname(HERE), "exness_exec.py")); EX = importlib.util.module_from_spec(_ex); _ex.loader.exec_module(EX)
_px = importlib.util.spec_from_file_location("PX", os.path.join(os.path.dirname(HERE), "prop_exec.py")); PX = importlib.util.module_from_spec(_px); _px.loader.exec_module(PX)


class PXA:                                         # adapter: prop_exec calls api(ep, _acct=<prop account>, ...) through this scanner's feed call
    @staticmethod
    def api(ep, _acct=None, **q):
        old = os.environ.get("MT5API_ACCOUNT", "")
        if _acct: os.environ["MT5API_ACCOUNT"] = _acct
        try: return L.api(ep, **q)
        except SystemExit as e: return {"error": str(e)[:120]}          # the feed call exits on 401 / 403: never let that stop OPTION2
        finally: os.environ["MT5API_ACCOUNT"] = old


_sp = importlib.util.spec_from_file_location("NG", os.path.join(os.path.dirname(HERE), "news_guard.py")); NG = importlib.util.module_from_spec(_sp); _sp.loader.exec_module(NG)
STATE = os.path.join(HERE, "state", "option2_sent.json")
LABEL = "🅾️ [OPTION2 · RAID REVERSAL]"
CFG = L.LMC.get("option2", {})
SYMS = CFG.get("symbols", ["XAUUSD", "XAGUSD"]); MIN = int(CFG.get("min_score", 8))
TGT_R = float(CFG.get("tgt_r", 1.0))                                            # target in R (1R from 15 Dec 2026, PcJ)
L.watchlist = lambda now: list(SYMS)
EVID = {"XAUUSD": "gold, score 8+ with MSS: 77 trades · TP1 PF 1.40 · 2R PF 1.74", "XAGUSD": "silver, score 8+ with MSS: 74 trades · TP1 PF 1.73 · 2R PF 1.98",
        "EURUSD": "EURUSD, score 8+ with MSS: 89 trades · TP1 PF 1.67 · 2R PF 1.64", "USOIL": "oil, score 8+ with MSS: 123 trades · TP1 PF 1.28 · 2R PF 1.36",
        "EURCAD": "EURCAD, score 8+ with MSS: 115 trades · TP1 PF 1.28 · 2R PF 1.14 (2R weak in older data)",
        "GBPJPY": "GBPJPY, score 8+ with MSS: 79 trades · TP1 PF 1.03 · 2R PF 1.33 (TP1 weak in recent data: prefer 2R)"}


def card(r, test=False):
    sg = -r["side"]; fx = r["fx"]; e = r["px"]; st = r["ext"] - sg * 0.15 * r["a1"]; risk = (e - st) * sg
    arr = "; ".join(f"{x['tf']} {x['dir']} {x['kind']}" for x in r["inside"]) or "none"
    L_ = ([f"🧪 TEST CARD (score {r['rs']}/9 — a live OPTION2 card needs {MIN}+). Not a trade."] if test else []) + [
        f"{r['sym']} {'BUY ⬆️' if sg == 1 else 'SELL ⬇️'} — raid of {r['name']} {fx(r['L'])} · {r['status']} · reversal score {r['rs']}/9",
        f"Session: {r['win']} · raided {L.wat(r['hit'], '%H:%M')} WAT · extreme {fx(r['ext'])}",
        f"Entry now ≈ {fx(e)}",
        f"SL {fx(st)} (just beyond the raid extreme) · risk {fx(risk)}",
        f"TP {fx(e + sg * TGT_R * risk)} ({TGT_R:g}R) · close after 24 h if not hit",
        f"Why: HTF array {arr} · W1 {r['tr']['W1']} / D1 {r['tr']['D1']} · {'premium' if r['pos'] >= 50 else 'discount'} ({r['pos']}%) · "
        f"M15 MSS {'✓ ' + L.wat(r['mss']['e'], '%H:%M') + ' WAT' if r['mss'] else '✗'} · displacement {'✓' if r['disp'] else '✗'}",
        f"Backtest 17 mo ({EVID.get(r['sym'], 'untested')}). All four (gold, silver, EURUSD, oil): 362 trades, positive in both halves of the data at TP1 and 2R.",
        "Reversal invalid beyond the SL. Not advice."]
    return "\n".join(L_)


def track(state, data, now, send):
    """Live results of the cards sent (17 Dec 2026): the same trade as the card (entry at the card price, SL beyond the raid
    extreme + 0.15 ATR, TP at TGT_R), resolved on closed M15 candles; 24 h max, then closed at the last close. Each close sends
    one result line with the running record."""
    T = state.get("track", [])
    for x in T:
        if x["status"] != "open" or x["sym"] not in data: continue
        M = [b for b in data[x["sym"]][0]["M15"] if b["t"] >= x["t"] - (x["t"] % 900) and b["t"] + 900 <= now]
        sg, e, st, tg = x["sg"], x["e"], x["st"], x["tgt"]; risk = (e - st) * sg; out = why = None
        if risk <= 0: x["status"] = "void"; continue
        for b in M:
            if (sg == 1 and b["l"] <= st) or (sg == -1 and b["h"] >= st): out, why = -1.0, "stop hit"; break
            if (sg == 1 and b["h"] >= tg) or (sg == -1 and b["l"] <= tg): out, why = round((tg - e) * sg / risk, 2), "TP hit"; break
        if out is None and now - x["t"] > 24 * 3600 and M: out, why = round((M[-1]["c"] - e) * sg / risk, 2), "24 h close"
        if out is None: continue
        x.update(status="closed", R=out, closed=now)
        done = [y["R"] for y in T if y["status"] == "closed"]
        send("%s %s %s — %s, %+.2fR\nOPTION2 live record: %d closed · %d%% wins · %+.1fR" % (
             "✅" if out > 0 else "❌", "BUY" if sg == 1 else "SELL", x["sym"], why, out,
             len(done), round(100 * sum(r > 0 for r in done) / len(done)), sum(done)))
    state["track"] = [x for x in T if x["status"] == "open" or x.get("closed", now) > now - 60 * 86400]


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--from-dir")
    a = ap.parse_args()
    if not CFG.get("enabled", True): print("OPTION2 disabled"); return
    data, now = L.load_all(a)
    data = {s: v for s, v in data.items() if s in SYMS}
    if not data: print("OPTION2: no data"); return
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    send = lambda t_: PX.notify(t_, label=LABEL + "\n")          # 27 Dec 2026: OPTION2 cards back on in PcJ's chat
    try: NG.flush(state, send, now)
    except Exception as e: print("news flush failed:", type(e).__name__)
    nyn = L.dt.datetime.fromtimestamp(now, L.NY); late_fri = nyn.weekday() == 4 and nyn.hour >= 12
    newest, sent = None, 0
    for s, (C, m) in data.items():
        try: rs, _ = L.raid_scan(s, C, m, now)
        except Exception as e: print(s, "raid scan failed:", type(e).__name__, e); continue
        for r in rs:
            if r["status"] not in ("SWEPT", "FAILED ACCEPTANCE"): continue
            key = f"o2|{s}|{r['side']}|{round(r['L'], 6)}|{r['ds']}"
            if newest is None or r["t_status"] > newest["t_status"]: newest = r
            if key in state: continue
            state[key] = now                                                    # first sight decides, as in the backtest
            if r["rs"] < MIN or now - r["t_status"] > 2 * 3600 or late_fri or CFG.get("paused"): continue
            if CFG.get("require_mss", True) and not r["mss"]: print("OPTION2 skip (no M15 MSS yet)", key); continue   # 10 Dec 2026 22:19: MSS before BUY / SELL
            if (r["px"] - r["ext"]) * r["side"] >= 0: continue                  # price already beyond the raid extreme
            held_ = NG.window(s, now)
            if NG.gate(state, key + "|card", card(r), s, send, now):
                sent += 1
                sg0 = -r["side"]; e0 = r["px"]; st0 = r["ext"] - sg0 * 0.15 * r["a1"]
                state.setdefault("track", []).append(dict(key=key, sym=s, sg=sg0, e=e0, st=st0, tgt=e0 + TGT_R * (e0 - st0), t=now, status="open"))
                if not held_ and not a.dry_run:                                     # FTMO prop account (prop_exec.py, system OPTION2, 2R target), 11 Dec 2026
                    sg = -r["side"]; e = r["px"]; st = r["ext"] - sg * 0.15 * r["a1"]
                    try: m_ = PX.run(PXA, json.load(open(os.path.join(os.path.dirname(HERE), "config.json"))), state, s,
                                     dict(sg=sg, entry=e, stop=st, tgt=e + TGT_R * (e - st)), key, now, system="OPTION2")
                    except Exception as ex: m_ = "🤖 PROP %s (OPTION2) — not placed: error %s" % (s, type(ex).__name__)
                    if m_: print("EXEC:", m_.replace("\n", " | ")[:400]); PX.notify(m_)
                    try:                                                                # Exness live account (exness_exec.py): forex only (EURUSD here)
                        m_ = EX.run(json.load(open(os.path.join(os.path.dirname(HERE), "config.json"))), state, s,
                                    dict(sg=sg, entry=e, stop=st, tgt=e + TGT_R * (e - st)), key, now, system="OPTION2")
                    except Exception as ex: m_ = "💱 EXNESS %s (OPTION2) — not placed: error %s" % (s, type(ex).__name__)
                    if m_: print("EXEC:", m_.replace("\n", " | ")[:400]); send(m_)
    try: track(state, data, now, send)
    except Exception as ex: print("OPTION2 tracking failed:", type(ex).__name__, ex)
    if not state.get("intro5"):                                                  # one-time: pathway live + a test card
        txt = ("OPTION2 update: now also trades on the FTMO account (1% risk, 2R target, same guards as the other systems). Cards to your chat only; Dayo's feed and WEIGHTY unchanged.\n"
               f"Instruments: {', '.join(SYMS)} .\n"
               f"Alert: a swept or reclaimed raid with reversal score {MIN}/9+ and the M15 MSS printed → entry at the card, SL beyond the raid extreme, TP1 1R, TP2 2R, 24 h max.")
        if send(txt): state["intro5"] = now
    if not (a.dry_run or a.from_dir): json.dump(state, open(STATE, "w"), indent=0)
    print("OPTION2: cards sent", sent)


if __name__ == "__main__":
    main()
