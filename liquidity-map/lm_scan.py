#!/usr/bin/env python3
"""PcJ Liquidity Map — 28-pair scanner and Telegram alerts (prompt v1.5).

Runs every 15 minutes on GitHub Actions. Contains NO credentials: everything comes from
environment variables (repository secrets):
  MT5API_KEY      MetaTrader API key (metatraderapi.net) — use a READ-ONLY key
  MT5API_ACCOUNT  MetaTrader API account UUID
  LM_TG_TOKEN     Telegram bot token for the Liquidity Map chat
  LM_TG_CHAT_ID   Telegram chat id for that chat
  TG_BOT_TOKEN    Telegram bot token of the ICT alerts (alerts are copied there too)
  TG_CHAT_ID      Telegram chat id of the ICT alerts
Optional (repository variables): LM_BALANCE (account balance for lot sizes, default 10000),
LM_MIN_SCORE (minimum confluences for an alert, default 6).

  python lm_scan.py                 normal run (sends alerts)
  python lm_scan.py --dry-run       print messages, send nothing
  python lm_scan.py --digest        force the Top-5 digest now
  python lm_scan.py --from-dir DIR  read saved candles (DIR/<PAIR>/meta.json, candles.json) instead of the API
Read-only: only GET endpoints of the MetaTrader API are called.
"""
import argparse, bisect, calendar, datetime as dt, json, os, statistics, subprocess, sys, time, urllib.parse, urllib.request
from concurrent.futures import ThreadPoolExecutor
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))   # the repo's pcj_ict_engine.py (engine v2.4)
import pcj_ict_engine as eng

PAIRS = ("EURUSD GBPUSD AUDUSD NZDUSD USDCAD USDCHF USDJPY EURGBP EURAUD EURNZD EURCAD EURCHF EURJPY GBPAUD "
         "GBPNZD GBPCAD GBPCHF GBPJPY AUDNZD AUDCAD AUDCHF AUDJPY NZDCAD NZDCHF NZDJPY CADCHF CADJPY CHFJPY").split()
CRYPTO = ["BTCUSD"]                      # scanned every day, weekends included
# Evidence status per setup (prompt v1.5, EVIDENCE BY INSTRUMENT). Anything not listed = PAPER (untested).
EVIDENCE = {"EURUSD": {"A": "NOT SUPPORTED", "C": "PAPER"}}
BASE = "https://app.metatraderapi.net"
NY, WAT, UTC = eng.NY, eng.WAT, dt.timezone.utc
HERE = os.path.dirname(os.path.abspath(__file__)); STATE = os.path.join(HERE, "state", "sent.json")
BAL = float(os.environ.get("LM_BALANCE") or 10000); MIN_SCORE = int(os.environ.get("LM_MIN_SCORE") or 6)
PRI = {"PM": 0, "PW": 1, "PD": 2, "ASIA": 3, "LON": 4}
# Setup C (H4 Money Candle) pairs, 09 Dec 2026: the 28-pair backtest (~17 months, D1 agrees, 2R) lost overall (PF 0.94);
# these 13 pairs had PF >= 1.0 and were kept (together PF 1.17, 706 trades, both halves positive — chosen on the same data).
C_PAIRS = set("CADJPY USDCAD GBPAUD EURCAD AUDJPY EURUSD AUDUSD NZDUSD USDJPY AUDNZD NZDCHF EURCHF CHFJPY USOIL USTEC BTCUSD XAUUSD".split())
# USOIL / USTEC added 09 Dec 2026 for Setup C only (backtest D1 agrees, 2R: USOIL 66 trades PF 1.82, USTEC 72 trades PF 1.59, both halves
# positive; their Setup A lost: PF 0.65 / 0.80). BTCUSD (12 months): Setup C + D1 44 trades PF 1.61, both halves positive; Setup A PF 0.90.
C_ONLY = ["USOIL", "USTEC"]
C_ONLY_ALL = C_ONLY + ["BTCUSD"]                    # Setup C only (no Setup A) on these
# Setup A pairs, 09 Dec 2026: 28-pair backtest (~17 months, TP1 >= 1.5R, level targets 40/35/25) lost overall (PF 0.82);
# kept only the pairs positive in both halves: GBPUSD PF 1.32 (72), USDJPY 1.23 (61), NZDCAD 1.22 (73) — chosen on the same data.
A_PAIRS = set("GBPUSD USDJPY NZDCAD XAUUSD".split())
# XAUUSD added 09 Dec 2026 (gold ~12 months): Setup A 62 trades PF 1.36 (early 1.51, late 1.07); Setup C + D1 64 trades PF 1.09.
GOLD = ["XAUUSD"]
NAME = {"PM": "previous month", "PW": "previous week", "PD": "previous day", "ASIA": "Asian", "LON": "London"}
wat = lambda t, f="%a %d %b %H:%M": dt.datetime.fromtimestamp(t, WAT).strftime(f)

def session(t):
    """PcJ session windows, New York time: Asian 20-24, London 02-05, London lunch 05-07, NY AM 09:30-12, NY lunch 12-13:30, NY PM 13:30-16."""
    lt = dt.datetime.fromtimestamp(t, NY); m = lt.hour * 60 + lt.minute
    return ("Asian" if m >= 1200 else "London" if 120 <= m < 300 else "London lunch" if 300 <= m < 420 else "NY AM" if 570 <= m < 720
            else "NY lunch" if 720 <= m < 810 else "NY PM" if 810 <= m < 960 else "Off-hours")


# ------------------------------------------------------------------ data
def api(ep, **q):
    q["id"] = os.environ["MT5API_ACCOUNT"]
    for att in range(3):
        r = subprocess.run(["curl", "-sS", "-m", "60", "-A", "curl/8.5.0", "-H", "x-api-key: " + os.environ["MT5API_KEY"], "-w", "\n%{http_code}",
                            f"{BASE}/{ep}?{urllib.parse.urlencode(q)}"], capture_output=True, text=True)
        body, _, code = r.stdout.rpartition("\n")
        if code == "200":
            try: return json.loads(body)
            except Exception: return None
        if code in ("401", "402", "403"): raise SystemExit(f"MetaTrader API refused the request (HTTP {code}) — check the key, balance or account.")
        time.sleep(5 * (att + 1))
    return None

tu = lambda s: calendar.timegm(dt.datetime.fromisoformat(s.replace("Z", "")).timetuple())

def pull(sym, now):
    b = sym + "m"; C = {}
    for tf, n in (("M15", 1001), ("H1", 1001), ("H4", 1001), ("D1", 600)):
        d = api("PriceHistoryEx", symbol=b, timeFrame=tf, numBars=n, **{"from": now})
        if not isinstance(d, list) or not d: return None
        C[tf] = [dict(t=tu(x["time"]), o=x["openPrice"], h=x["highPrice"], l=x["lowPrice"], c=x["closePrice"], s=x.get("spread")) for x in d]
    p = api("SymbolParams", symbol=b); q = api("GetQuote", symbol=b)
    if not p or not q: return None
    si = p["symbolInfo"]
    return C, dict(symbol=sym, pull_unix=now, quote=dict(bid=q["bid"], ask=q["ask"], time=q["time"]), spec=dict(digits=si["digits"], point=si["points"], contractSize=si["contractSize"]))

def watchlist(now):
    """28 FX pairs + BTC while FX is open; BTC alone on the weekend."""
    return (PAIRS + GOLD + C_ONLY + CRYPTO) if market_open(now) else list(CRYPTO)

def load_all(args):
    now = int(time.time()); out = {}
    if args.from_dir:
        for s in PAIRS + GOLD + C_ONLY + CRYPTO:
            p = os.path.join(args.from_dir, s)
            if os.path.exists(p + "/meta.json"): out[s] = (json.load(open(p + "/candles.json")), json.load(open(p + "/meta.json")))
        return out, max(m["pull_unix"] for _, m in out.values())
    if api("CheckConnect") is not True: raise SystemExit("MetaTrader API: CheckConnect is not true — reconnect the account in the dashboard.")
    names = api("SymbolList") or []
    want = [s for s in watchlist(now) if s + "m" in names]
    with ThreadPoolExecutor(4) as ex: res = list(ex.map(lambda s: (s, pull(s, now)), want))
    return {s: r for s, r in res if r}, now


# ------------------------------------------------------------------ analysis (rules = prompt v1.5)
def analyse(sym, C, meta, now):
    E = eng.Engine(C, now, sym); H1, M15, H4 = E.comp["H1"], E.comp["M15"], E.comp["H4"]
    q = meta["quote"]; px = (q["bid"] + q["ask"]) / 2; spread = q["ask"] - q["bid"]; dg = meta["spec"]["digits"]
    lw = {}
    for b in M15:
        lt = dt.datetime.fromtimestamp(b["t"], NY)
        if 2 <= lt.hour < 5:
            x = lw.setdefault(lt.date(), dict(h=b["h"], l=b["l"], n=0, end=0)); x["h"] = max(x["h"], b["h"]); x["l"] = min(x["l"], b["l"]); x["n"] += 1; x["end"] = max(x["end"], b["e"])
    LON = [x for _, x in sorted(lw.items()) if x["n"] >= 10]; lon_e = [x["end"] for x in LON]
    def lon_at(t):
        i = bisect.bisect_right(lon_e, t) - 1
        return LON[i] if i >= 0 and t - LON[i]["end"] < 20 * 3600 else None
    def levels(t):
        lv = []
        for kind, x in (("PM", E.prevper(t, "MN")), ("PW", E.prevper(t, "W1")), ("PD", E.prevday(t)), ("ASIA", E.asia_at(t)), ("LON", lon_at(t))):
            if x: lv += [(kind, "H", x["h"]), (kind, "L", x["l"])]
        return lv
    def targets(t, entry, sg, risk):
        c = sorted({L for k, s_, L in levels(t) if (L - entry) * sg > 0}, key=lambda L: abs(L - entry)); o = []
        for L in c:
            if o and abs(L - o[-1]) < 0.1 * risk: continue
            o.append(L)
        return o[:3]
    B = E.bias(now, detail=True)
    tr = {tf: B["st"][tf]["trend"] for tf in ("W1", "D1", "H4", "H1", "M15")}
    sess = session(now)
    m15t = [b["t"] for b in M15]; out = []

    def stamps(sg, mss, arr_lo, arr_hi, rr):
        dn, up = ("bullish", "bearish") if sg == 1 else ("bearish", "bullish")
        d = "bull" if sg == 1 else "bear"
        return dict(W1=tr["W1"] == dn, D1=tr["D1"] == dn, H4=tr["H4"] != up, H1=tr["H1"] == dn,
                    zone=B["range"]["loc"] == ("discount" if sg == 1 else "premium"), M15=mss,
                    array=any(a[0] == d and arr_lo <= a[2] and arr_hi >= a[1] for a in B["arr"]),
                    RR=rr >= 1.5, session=sess in ("London", "NY AM"))

    # ---- Setup A: H1 sweep of a mapped level, then M15 CHoCH
    seen = set()
    for k in range(len(H1) - 1, max(30, len(H1) - 30), -1):
        b = H1[k]; best = {}
        for kind, s_, L in levels(b["t"]):
            if s_ == "L" and b["l"] < L and b["c"] > L: sg = 1
            elif s_ == "H" and b["h"] > L and b["c"] < L: sg = -1
            else: continue
            if sg not in best or PRI[kind] < PRI[best[sg][0]]: best[sg] = (kind, L)
        for sg, (kind, L) in best.items():
            if any((x["c"] < L) if sg == 1 else (x["c"] > L) for x in H1[k + 1:]): continue          # void
            dn = "bull" if sg == 1 else "bear"; a = E.atr_h1[k]
            ev = next((e for e in E.m15_ev if e["type"] == "CHoCH" and e["dir"] == dn and b["e"] < e["e"] <= b["e"] + 40 * 900), None)
            if ev:
                key = ("A", sg, ev["e"])
                if key in seen: continue
                seen.add(key)
                seg = M15[bisect.bisect_left(m15t, b["t"]):ev["j"] + 1]; ext = min(x["l"] for x in seg) if sg == 1 else max(x["h"] for x in seg)
                entry = M15[ev["j"]]["c"]; stop = ext - sg * .15 * a; risk = (entry - stop) * sg
                if risk <= 0: continue
                T = targets(ev["e"], entry, sg, risk); rr = abs(T[0] - entry) / risk if T else 0
                hit = next((("stopped" if ((x["l"] <= stop) if sg == 1 else (x["h"] >= stop)) else "TP1 hit") for x in M15[ev["j"] + 1:]
                            if ((x["l"] <= stop) if sg == 1 else (x["h"] >= stop)) or (T and ((x["h"] >= T[0]) if sg == 1 else (x["l"] <= T[0])))), None)
                out.append(dict(sym=sym, setup="A", sg=sg, kind=kind, level=L, fired=ev["e"], raid_end=b["e"], entry=entry, stop=stop, risk=risk, T=T, rr=rr,
                                outcome=hit, st=stamps(sg, True, b["l"], b["h"], rr)))
            elif now - b["e"] <= 40 * 900 and (px - L) * sg > 0 and ("A", sg, "pending") not in seen:   # live price must still be back inside the level
                seen.add(("A", sg, "pending"))
                stop = (b["l"] if sg == 1 else b["h"]) - sg * .15 * a; T = targets(now, px, sg, abs(px - stop))
                lim = (T[0] + 1.5 * stop) / 2.5 if T else None                     # worst entry with TP1 >= 1.5R
                rr = abs(T[0] - px) / abs(px - stop) if T and (px - stop) * sg > 0 else 0
                out.append(dict(sym=sym, setup="A", sg=sg, kind=kind, level=L, fired=None, raid_end=b["e"], entry=px, stop=stop, risk=abs(px - stop), T=T, rr=rr,
                                limit=lim, outcome=None, st=stamps(sg, False, b["l"], b["h"], max(rr, 1.5 if lim and (lim - px) * sg >= 0 else rr))))
    # ---- Setup C: H4 Money Candle at a mapped level
    A4 = eng.atr14(H4); evE = [e["e"] for e in E.m15_ev]
    for sg in (1, -1):
        dn = "bull" if sg == 1 else "bear"
        for back in (0, 1):
            j = len(H4) - 1 - back
            if j < 3: continue
            c1, c2, c3 = H4[j - 2], H4[j - 1], H4[j]
            strong = (c1["c"] - c1["o"]) * -sg >= .5 * (c1["h"] - c1["l"]) > 0
            take = (c2["l"] < c1["l"]) if sg == 1 else (c2["h"] > c1["h"])
            recl = (c3["c"] > c2["h"] and c3["c"] > c3["o"]) if sg == 1 else (c3["c"] < c2["l"] and c3["c"] < c3["o"])
            ext = min(c2["l"], c3["l"]) if sg == 1 else max(c2["h"], c3["h"])
            hit = [(k_, L) for k_, s_, L in levels(c2["t"]) if (s_ == "L" and sg == 1 and ext < L < c3["c"]) or (s_ == "H" and sg == -1 and c3["c"] < L < ext)]
            if not (strong and take and recl and hit): continue
            kind, L = min(hit, key=lambda x: PRI[x[0]])
            entry = c3["c"]; stop = ext - sg * .15 * A4[j]; risk = (entry - stop) * sg; tg = entry + sg * 2 * risk
            bu = any(E.m15_ev[i]["type"] == "CHoCH" and E.m15_ev[i]["dir"] == dn for i in range(bisect.bisect_right(evE, c2["t"]), bisect.bisect_right(evE, c3["e"])))
            later = [x for x in M15 if x["t"] >= c3["e"]]
            res = next((("stopped" if ((x["l"] <= stop) if sg == 1 else (x["h"] >= stop)) else "target hit") for x in later
                        if ((x["l"] <= stop) if sg == 1 else (x["h"] >= stop)) or ((x["h"] >= tg) if sg == 1 else (x["l"] <= tg))), None)
            st = stamps(sg, bu, min(entry, stop), max(entry, stop), 2.0)
            out.append(dict(sym=sym, setup="C", sg=sg, kind=kind, level=L, fired=c3["e"], entry=entry, stop=stop, risk=risk, T=[tg], rr=2.0, outcome=res, st=st,
                            c_times=(wat(c1["t"], "%H:%M"), wat(c2["t"], "%H:%M"), wat(c3["t"], "%H:%M")), blocked=not st["D1"]))
        c1, c2 = H4[-2], H4[-1]                                                     # stage 2: C3 is the bar forming now
        strong = (c1["c"] - c1["o"]) * -sg >= .5 * (c1["h"] - c1["l"]) > 0
        take = (c2["l"] < c1["l"]) if sg == 1 else (c2["h"] > c1["h"]); ext = c2["l"] if sg == 1 else c2["h"]
        lv = [(k_, L) for k_, s_, L in levels(c2["t"]) if (s_ == "L" and sg == 1 and ext < L) or (s_ == "H" and sg == -1 and ext > L)]
        if strong and take and lv and (px - ext) * sg > 0:
            kind, L = min(lv, key=lambda x: PRI[x[0]]); stop = ext - sg * .15 * A4[-1]
            out.append(dict(sym=sym, setup="C", sg=sg, kind=kind, level=L, fired=None, stage2=True, c3_close=H4[-1]["e"] + 14400, entry=px, stop=stop, risk=abs(px - stop),
                            T=[], rr=2.0, outcome=None, st=stamps(sg, False, min(px, stop), max(px, stop), 2.0), blocked=tr["D1"] != ("bullish" if sg == 1 else "bearish")))
    if sym not in C_PAIRS: out = [c for c in out if c["setup"] != "C"]           # Setup C only on the pairs that did not lose in the backtest
    if sym in C_ONLY_ALL: out = [c for c in out if c["setup"] == "C"]           # oil / Nasdaq / BTC: Setup C only
    if sym not in A_PAIRS: out = [c for c in out if c["setup"] != "A"]           # Setup A only on its 3 tested pairs
    sp = [b["s"] for b in H1[-300:] if b.get("s") is not None]
    for c in out:
        c.update(px=px, spread=spread, dg=dg, contract=meta["spec"]["contractSize"], grade=B["grade"], verdict=B["verdict"], pos=round(B["range"]["pos"]),
                 trends=tr, score=sum(c["st"].values()), evidence=EVIDENCE.get(sym, {}).get(c["setup"], "PAPER"),
                 spread_ok=c["risk"] > 0 and spread <= 0.2 * c["risk"], blocked=c.get("blocked", False), pd=E.prevday(now))
    return out


# ------------------------------------------------------------------ sizing and text
def usd_per_unit(sym, quotes):
    """USD value of a 1.00 price move on 1 unit of the base currency (i.e. per unit of quote currency)."""
    q = sym[3:]
    if q == "USD" or sym in C_ONLY or sym in GOLD: return 1.0
    if "USD" + q in quotes: return 1 / quotes["USD" + q]
    if q + "USD" in quotes: return quotes[q + "USD"]
    return None

def lots(c, quotes):
    u = usd_per_unit(c["sym"], quotes)
    if not u or c["risk"] <= 0: return None
    return int(BAL * 0.01 / (c["risk"] * c["contract"] * u) * 100) / 100

f = lambda c, x: f"{x:.{c['dg']}f}"
pip = lambda c: 1.0 if c["sym"] in CRYPTO or c["sym"] == "USTEC" else 0.1 if c["sym"] in GOLD else 0.01 if c["sym"].endswith("JPY") or c["sym"] == "USOIL" else 0.0001
unit = lambda c: "points" if c["sym"] in CRYPTO or c["sym"] in C_ONLY else "pips"
TICK = lambda b: "✓" if b else "✗"

def card(c, quotes, head="SIGNAL"):
    side = "BUY" if c["sg"] == 1 else "SELL"; st = c["st"]; tr = c["trends"]
    L = [f"PcJ LIQUIDITY MAP · {c['sym']} · Setup {c['setup']} · {side} · {c['evidence']}",
         (f"{head}: M15 CHoCH closed {wat(c['fired'], '%H:%M')} WAT · raided {NAME[c['kind']]} {'low' if c['sg'] == 1 else 'high'} {f(c, c['level'])}" if c["setup"] == "A" else
          f"{head}: H4 Money Candle C3 closed {wat(c['fired'], '%H:%M')} WAT (C1 {c['c_times'][0]}, C2 {c['c_times'][1]}) · raided {NAME[c['kind']]} {'low' if c['sg'] == 1 else 'high'} {f(c, c['level'])}")]
    tps = " · ".join(f"TP{i + 1} {f(c, t)} ({abs(t - c['entry']) / c['risk']:.1f}R)" for i, t in enumerate(c["T"]))
    L.append(f"Entry {f(c, c['entry'])} · SL {f(c, c['stop'])} · {tps}" + (" · 40/35/25, BE after TP1" if c["setup"] == "A" else " · single exit"))
    lt = lots(c, quotes); L.append(f"Risk {c['risk'] / pip(c):.1f} {unit(c)} · {'%.2f lots at 1%% of $%s' % (lt, format(int(BAL), ',')) if lt else 'lots n/a'} — PAPER: journal only" if c["evidence"] != "CLEARED" else "")
    L.append(f"Top-down: W1 {tr['W1']} {TICK(st['W1'])} · D1 {tr['D1']} {TICK(st['D1'])} · H4 {tr['H4']} {TICK(st['H4'])}")
    L.append(f"Bottom-up: M15 CHoCH {TICK(st['M15'])} · H1 {tr['H1']} {TICK(st['H1'])} · zone {c['pos']}% {TICK(st['zone'])} · D1/H4 array {TICK(st['array'])} · session {TICK(st['session'])}")
    L.append(f"Confluences {c['score']}/9 · bias grade {c['grade']} · spread {c['spread'] / pip(c):.1f} {unit(c)}")
    L.append(("Backtested 04 Dec 2026: within noise of zero" if c["sym"] in EVIDENCE else "Untested on these rules") + " — paper trade only. Expires end of the current session" + ("; crypto trades through the weekend." if c["sym"] in CRYPTO else "; flat before Friday close.") + " Not advice.")
    return "\n".join(x for x in L if x)

def digest(cands, quotes, now):
    live = [c for c in cands if not c["blocked"] and c["evidence"] != "NOT SUPPORTED" and c["spread_ok"] and c["outcome"] is None
            and (c.get("stage2") or (c["setup"] == "A" and c["fired"] is None and c.get("limit")) or (c["fired"] and now - c["fired"] <= 3600))]
    live.sort(key=lambda c: (-c["score"], -(c["rr"] or 0)))
    top = live[:5]
    L = [f"PcJ LIQUIDITY MAP · TOP {len(top)} WATCHLIST · {wat(now)} WAT", ("28 pairs + BTCUSD scanned" if market_open(now) else "Weekend: BTCUSD only") + " · paper only · ranked by confluences (not a probability)"]
    for i, c in enumerate(top, 1):
        side = "BUY" if c["sg"] == 1 else "SELL"; miss = ", ".join(k for k, v in c["st"].items() if not v) or "none"
        if c.get("stage2"): what = f"Money Candle stage 2 — C3 closes {wat(c['c3_close'], '%H:%M')} WAT; SL ≈ {f(c, c['stop'])}"
        elif c["setup"] == "A" and c["fired"] is None:
            what = f"raided {NAME[c['kind']]} {f(c, c['level'])} — waiting for M15 CHoCH; valid entry {'≤' if c['sg'] == 1 else '≥'} {f(c, c['limit'])}, SL ≈ {f(c, c['stop'])}, TP1 {f(c, c['T'][0])}"
        else: what = f"fired {wat(c['fired'], '%H:%M')} — entry {f(c, c['entry'])}, SL {f(c, c['stop'])}"
        L.append(f"{i}. {c['sym']} {side} · Setup {c['setup']} · {c['score']}/9 · missing: {miss}\n   {what}")
    if not top: L.append("Nothing passes the filters right now. Stand aside.")
    return "\n".join(L)

def destinations():
    """Every Telegram chat that gets the alerts: the Liquidity Map bot and the ICT bot, when their secrets are set."""
    out = []
    for tok, chat in (("LM_TG_TOKEN", "LM_TG_CHAT_ID"), ("TG_BOT_TOKEN", "TG_CHAT_ID")):
        t, c = os.environ.get(tok), os.environ.get(chat)
        if t and c and (t, c) not in out: out.append((t, c))
    return out

LABEL = "🟩 [LIQUIDITY MAP v1.7 · PcJ chat · 09 Dec filters]"   # 04 Dec build + 09 Dec filters; the second chat runs v2.1 (lm_scan_v21.py)


def telegram(text, dry):
    text = LABEL + "\n" + text
    dest = destinations()
    if dry or not dest: print("----- (not sent)\n" + text); return True
    ok = 0
    for i, (tok, chat) in enumerate(dest, 1):
        data = urllib.parse.urlencode(dict(chat_id=chat, text=text, disable_web_page_preview="true")).encode()
        try:
            with urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", data, timeout=30) as r: ok += r.status == 200
        except Exception as e: print(f"telegram error (chat {i} of {len(dest)}):", type(e).__name__)
    print(f"telegram: delivered to {ok} of {len(dest)} chats")
    return ok > 0


# ------------------------------------------------------------------ main
def market_open(now):
    u = dt.datetime.fromtimestamp(now, UTC)
    return not (u.weekday() == 5 or (u.weekday() == 6 and u.hour < 22) or (u.weekday() == 4 and u.hour >= 21))

# ------------------------------------------------------------------ three-system alignment (Liquidity Map · v3.11 · ICT)
def _fr(b, k):
    out = []
    for i in range(k, len(b) - k):
        if b[i]["h"] > max(x["h"] for x in b[i - k:i]) and b[i]["h"] >= max(x["h"] for x in b[i + 1:i + k + 1]): out.append((i, "H", b[i]["h"]))
        if b[i]["l"] < min(x["l"] for x in b[i - k:i]) and b[i]["l"] <= min(x["l"] for x in b[i + 1:i + k + 1]): out.append((i, "L", b[i]["l"]))
    return out


def _tr(piv):                                                                  # v3.11 trend rule (same as v311_scan.trend)
    hs = [p for p in piv if p[1] == "H"][-2:]; ls = [p for p in piv if p[1] == "L"][-2:]
    if len(hs) < 2 or len(ls) < 2: return "range"
    return "bullish" if hs[1][2] > hs[0][2] and ls[1][2] > ls[0][2] else "bearish" if hs[1][2] < hs[0][2] and ls[1][2] < ls[0][2] else "range"


def _ema(v, n):
    if len(v) < n: return None
    e = sum(v[:n]) / n; k = 2 / (n + 1)
    for x in v[n:]: e = x * k + e * (1 - k)
    return e


def align_block(data, cands, now):
    """One view per system per instrument: ICT = engine bias (grade A-D), v3.11 = D1 trend + conviction, Liquidity Map = its best live
    setup (direction, score). ICT and v3.11 views only for their own 14 instruments (symbols.txt)."""
    try: SYM14 = {l.strip().upper() for l in open(os.path.join(HERE, "..", "symbols.txt")) if l.strip() and not l.startswith("#")}
    except Exception: SYM14 = set()
    live = [c for c in cands if not c["blocked"] and c["evidence"] != "NOT SUPPORTED" and c["spread_ok"] and c["outcome"] is None and c.get("expires", now + 1) > now
            and (c.get("stage2") or (c["setup"] == "A" and c["fired"] is None and c.get("limit")) or (c["fired"] and now - c["fired"] <= 3600))]
    best = {}
    for c in sorted(live, key=lambda c: -c["score"]): best.setdefault(c["sym"], c)
    rows = []
    for sym, (C, meta) in data.items():
        v = {}
        if sym in SYM14:
            try:
                E = eng.Engine(C, now, sym); x = E.bias(now)
                if x["dir"] in ("bull", "bear"): v["ICT"] = (1 if x["dir"] == "bull" else -1, "grade %s" % (x["grade"] or "–"))
                d1 = [b for b in E.comp["D1"] if b["e"] <= now]; h4 = [b for b in E.comp["H4"] if b["e"] <= now]; w1 = [b for b in E.comp["W1"] if b["e"] <= now]
                tD, tH4, tW = _tr(_fr(d1[-400:], 2)), _tr(_fr(h4[-400:], 3)), _tr(_fr(w1, 2))
                if tD != "range":
                    q = meta["quote"]; price = q["bid"]; cl = [b["c"] for b in d1]; e50, e200 = _ema(cl, 50), _ema(cl, 200)
                    ok = lambda e: e is not None and ((price > e) if tD == "bullish" else (price < e))
                    base = 2 if tD == tH4 and ok(e50) and ok(e200) else 1 if (tD == tH4 or tH4 == "range") and (ok(e50) or ok(e200)) else 0
                    conv = ["Low", "Medium", "High"][max(0, min(2, base + (1 if tW == tD else -1 if tW != "range" and tW != tD else 0)))]
                    v["v3.11"] = (1 if tD == "bullish" else -1, conv)
            except Exception as e: print(sym, "align failed:", type(e).__name__)
        if sym in best: c = best[sym]; v["LM"] = (c["sg"], "Setup %s %d/9" % (c["setup"], c["score"]))
        if len(v) < 2: continue
        ups = [k for k, (d, _) in v.items() if d == 1]; dns = [k for k, (d, _) in v.items() if d == -1]
        rows.append((sym, v, ups, dns))
    arrow = lambda d: "▲" if d == 1 else "▼"
    fmt = lambda v: " · ".join("%s %s %s" % (k, arrow(d), note) for k, (d, note) in v.items())
    three = [r for r in rows if len(r[1]) == 3 and (len(r[2]) == 3 or len(r[3]) == 3)]
    two = [r for r in rows if r not in three and (len(r[2]) == 0 or len(r[3]) == 0)]
    clash = [r for r in rows if r[2] and r[3]]
    L = ["\U0001F9ED ALIGNMENT — Liquidity Map · v3.11 · ICT · %s WAT" % wat(now, "%a %d %b %H:%M"), "━━━━━━━━━━━━━━━━", "✅ ALL THREE AGREE"]
    L += ["%s %s %s\n   %s" % ("\U0001F7E2" if r[2] else "\U0001F534", "BUY" if r[2] else "SELL", r[0], fmt(r[1])) for r in three] or ["none"]
    L += ["", "\U0001F7E1 TWO AGREE, NONE AGAINST"]
    L += ["%s %s %s\n   %s" % ("\U0001F7E2" if r[2] else "\U0001F534", "BUY" if r[2] else "SELL", r[0], fmt(r[1])) for r in two] or ["none"]
    L += ["", "⚔️ CONFLICT — stand aside or wait"]
    L += ["%s · %s" % (r[0], fmt(r[1])) for r in clash] or ["none"]
    L += ["━━━━━━━━━━━━━━━━", "ICT = bias grade · v3.11 = D1 trend + conviction · LM = best live setup. Agreement is context, not a signal. Not financial advice."]
    return "\n".join(L)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--dry-run", action="store_true"); ap.add_argument("--digest", action="store_true"); ap.add_argument("--from-dir")
    a = ap.parse_args()
    data, now = load_all(a); print("pairs loaded:", len(data))
    quotes = {s: (m["quote"]["bid"] + m["quote"]["ask"]) / 2 for s, (_, m) in data.items()}
    cands = []
    for s, (C, m) in data.items():
        try: cands += analyse(s, C, m, now)
        except Exception as e: print(s, "analysis failed:", type(e).__name__, e)
    state = json.load(open(STATE)) if os.path.exists(STATE) else {}
    nyn = dt.datetime.fromtimestamp(now, NY); late_fri = nyn.weekday() == 4 and nyn.hour >= 12; sent = 0
    for c in sorted(cands, key=lambda c: -c["score"]):
        if not c["fired"] or c.get("stage2"): continue
        key = f"{c['sym']}|{c['setup']}|{c['sg']}|{c['fired']}"
        fresh = now - c["fired"] <= 45 * 60
        ok = (fresh and c["outcome"] is None and not c["blocked"] and c["evidence"] != "NOT SUPPORTED" and c["spread_ok"] and c["rr"] >= 1.5
              and c["score"] >= MIN_SCORE and not (late_fri and c["sym"] not in CRYPTO) and key not in state)
        if ok and telegram(card(c, quotes), a.dry_run): state[key] = now; sent += 1
    slot = None
    if 1 <= nyn.hour < 2 and nyn.minute >= 45: slot = "pre-London"
    if nyn.hour == 8 and 15 <= nyn.minute < 30: slot = "pre-NY"
    if a.digest or slot:
        k = f"digest|{nyn.date()}|{slot or 'manual'}"
        if a.digest or k not in state:
            if telegram(digest(cands, quotes, now), a.dry_run): state[k] = now
            try: telegram(align_block(data, cands, now), a.dry_run)                # three-system alignment (LM · v3.11 view · ICT), both chats
            except Exception as e: print("alignment failed:", type(e).__name__, e)
    # Macro briefs: the scheduled brief tasks save each brief as liquidity-map/briefs/YYYY-MM-DD_HHMM_<kind>.txt;
    # every brief from today or yesterday that has not gone out yet is sent (this copy runs for PcJ's chat).
    bdir = os.path.join(HERE, "briefs"); wd = dt.datetime.fromtimestamp(now, WAT).date()
    for fn in sorted(os.listdir(bdir)) if os.path.isdir(bdir) else []:
        if not fn.endswith(".txt") or f"brief|{fn}" in state: continue
        try: day = dt.date.fromisoformat(fn[:10])
        except ValueError: continue
        if day < wd - dt.timedelta(days=1): continue
        txt = open(os.path.join(bdir, fn), encoding="utf-8").read().strip(); parts = []
        while txt:                                                             # Telegram limit 4096 characters: split on line breaks
            cut_at = len(txt) if len(txt) <= 3900 else (txt.rfind("\n", 0, 3900) if txt.rfind("\n", 0, 3900) > 0 else 3900)
            parts.append(txt[:cut_at]); txt = txt[cut_at:].lstrip("\n")
        if parts and all(telegram(p_, a.dry_run) for p_ in parts): state[f"brief|{fn}"] = now
    cut = now - 7 * 86400; state = {k: v for k, v in state.items() if v >= cut}
    if not a.dry_run and not a.from_dir:
        os.makedirs(os.path.dirname(STATE), exist_ok=True); json.dump(state, open(STATE, "w"), indent=0, sort_keys=True)
    print("candidates", len(cands), "| alerts sent", sent)

if __name__ == "__main__":
    main()
