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
import amdx as AX                        # price-action AMDX read (08 Dec 2026)
import sessions as SS                     # session windows (New York time, DST-correct), session highs / lows, AMDX quarter
import dayo_copy as DC                    # copy of Dayo's ARMED + BREAKOUT cards to PcJ, info only (27 Dec 2026)

PAIRS = ("EURUSD GBPUSD AUDUSD NZDUSD USDCAD USDCHF USDJPY EURGBP EURAUD EURNZD EURCAD EURCHF EURJPY GBPAUD "
         "GBPNZD GBPCAD GBPCHF GBPJPY AUDNZD AUDCAD AUDCHF AUDJPY NZDCAD NZDCHF NZDJPY CADCHF CADJPY CHFJPY").split()
CRYPTO = ["BTCUSD"]                      # scanned every day, weekends included
OTHERS = ["XAUUSD", "XAGUSD", "USOIL", "USTEC"]    # metals / oil / index (silver added 07 Dec 2026, untested = PAPER)
# Evidence status per setup (prompt v1.5, EVIDENCE BY INSTRUMENT). Anything not listed = PAPER (untested).
EVIDENCE = {"EURUSD": {"A": "PAPER", "C": "PAPER"}}   # Setup A on FX re-tested 07 Dec 2026 with the 50% retrace entry
BASE = "https://app.metatraderapi.net"
NY, WAT, UTC = eng.NY, eng.WAT, dt.timezone.utc
HERE = os.path.dirname(os.path.abspath(__file__)); STATE = os.path.join(HERE, "state", "sent_v21.json")   # own state: runs beside the Friday-close lm_scan.py (second chat only)
BAL = float(os.environ.get("LM_BALANCE") or 10000); MIN_SCORE = int(os.environ.get("LM_MIN_SCORE") or 6)
PRI = {"PM": 0, "PW": 1, "PD": 2, "ASIA": 3, "LON": 4}
NAME = {"PM": "previous month", "PW": "previous week", "PD": "previous day", "ASIA": "Asian", "LON": "London"}
wat = lambda t, f="%a %d %b %H:%M": dt.datetime.fromtimestamp(t, WAT).strftime(f)

def t12(t):
    """Sat 05 Dec 2026, 2:15 PM — WAT, 12-hour clock."""
    d = dt.datetime.fromtimestamp(t, WAT)
    return d.strftime("%a %d %b %Y, ") + d.strftime("%I:%M %p").lstrip("0")

def friday_cap(t):
    """Friday 12:00 New York time of the week containing t (or the next one if t is already past it)."""
    d = dt.datetime.fromtimestamp(t, NY)
    fri = (d + dt.timedelta(days=(4 - d.weekday()) % 7)).replace(hour=12, minute=0, second=0, microsecond=0)
    if fri.timestamp() < t: fri += dt.timedelta(days=7)
    return int(fri.timestamp())

def expiry(c):
    """Prompt v1.8 Step 5A."""
    if c["setup"] == "A": e = c["fired"] + 7200 if c["fired"] else c["raid_end"] + 36000
    else: e = c["c3_close"] if c.get("stage2") else c["fired"] + 14400
    ref = c["fired"] or c.get("raid_end") or (c["c3_close"] - 14400)       # when the setup appeared
    if c["sym"] not in CRYPTO: e = min(e, friday_cap(ref))
    return e

def session(t):
    """PcJ session table (New York time, converted with the America/New_York zone so EST / EDT is automatic):
    Asia 20:00-00:00 · London 02:00-05:00 · London lunch raid 05:00-07:00 · NY AM 09:30-12:00 · NY lunch raid
    12:00-13:30 · NY PM 13:30-16:00 · otherwise Off-hours. WAT = NY + 6 h (EST) / + 5 h (EDT). See sessions.py."""
    return SS.session(t)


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
    """28 FX pairs + gold, oil, Nasdaq + BTC while FX is open; BTC alone on the weekend."""
    return (PAIRS + OTHERS + CRYPTO) if market_open(now) else list(CRYPTO)

def load_all(args):
    now = int(time.time()); out = {}
    if args.from_dir:
        for s in PAIRS + OTHERS + CRYPTO:
            p = os.path.join(args.from_dir, s)
            if os.path.exists(p + "/meta.json"): out[s] = (json.load(open(p + "/candles.json")), json.load(open(p + "/meta.json")))
        return out, max(m["pull_unix"] for _, m in out.values())
    if api("CheckConnect") is not True: raise SystemExit("MetaTrader API: CheckConnect is not true — reconnect the account in the dashboard.")
    names = api("SymbolList") or []
    want = [s for s in watchlist(now) if s + "m" in names]
    with ThreadPoolExecutor(4) as ex: res = list(ex.map(lambda s: (s, pull(s, now)), want))
    return {s: r for s, r in res if r}, now


# ------------------------------------------------------------------ analysis (rules = prompt v1.5)
TRS = {}


def live_snapshot(cands, sbook, now, data=None, state=None):
    """Liquidity Map v2.1 view for the PcJ Live page (10 Dec 2026): liquidity-map/state/live.json, one entry per instrument."""
    r6 = lambda v: None if v is None else float("%.6g" % v)
    out = {}
    for s, t in TRS.items():
        cs = [c for c in cands if c["sym"] == s and (c.get("stage2") or c.get("limit") or (c["fired"] and now - c["fired"] <= 24 * 3600))]
        rb = (sbook.get(s) or {})
        out[s] = dict(sym=s, t=now, price=r6(t["price"]), tr=t["tr"], dir=t["dir"], grade=t["grade"], h1=[[b[0]] + [r6(v) for v in b[1:]] for b in t["h1"]],
                      setups=[dict(setup=c["setup"], sg=c["sg"], level=r6(c["level"]), kind=c["kind"], fired=c["fired"], entry=r6(c["entry"]), stop=r6(c["stop"]),
                                   T=[r6(x) for x in (c["T"] or [])], rr=c.get("rr"), score=c.get("score"), outcome=c.get("outcome"),
                                   blocked=bool(c.get("blocked")), evidence=c.get("evidence"), stage2=bool(c.get("stage2")), limit=r6(c.get("limit")),
                                   expires=c.get("expires"), sent=f"{c['sym']}|{c['setup']}|{c['sg']}|{c['fired']}" in (state or ()),
                                   why=", ".join(w for w, bad in (("RR %.1f < 1.5" % (c.get("rr") or 0), (c.get("rr") or 0) < 1.5), (f"score {c.get('score')}/9 < {MIN_SCORE}", (c.get("score") or 0) < MIN_SCORE),
                                                                  ("blocked", bool(c.get("blocked"))), ("spread too wide", not c.get("spread_ok", True))) if bad)) for c in sorted(cs, key=lambda c: -(c.get("score") or 0))[:6]],
                      levels=[dict(key=S["key"], h=r6(S["h"]), l=r6(S["l"]), end=S["end"]) for S in (rb.get("levels") or [])][-6:],
                      raids=[dict(side=r["side"], L=r6(r["L"]), name=r["name"], status=r["status"], hit=r["hit"], verdict=r["verdict"].split(" (")[0],
                                  rs=r["rs"], cs=r["cs"], sess=r["sess_only"], mss=bool(r["mss"]), win=r["win"]) for r in (rb.get("raids") or [])][-6:],
                      amdx=(amdx_lines(s, data, now) if data and s in data else _AMDX.get(s)) or [])
    return dict(updated=now, syms=out)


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
    B["arr"] = list(B["arr"]) + [(x["dir"], x["lo"], x["hi"]) for x in htf_arrays(E, now) if x["tf"] == "W1"]   # weekly FVG / OB count too
    tr = {tf: B["st"][tf]["trend"] for tf in ("W1", "D1", "H4", "H1", "M15")}
    TRS[sym] = dict(tr=tr, dir=B.get("direction"), grade=B.get("grade"), price=px,
                    h1=[[b["t"], b["o"], b["h"], b["l"], b["c"]] for b in H1[-72:]])   # for the Live page snapshot
    sess = session(now)
    m15t = [b["t"] for b in M15]; out = []

    def stamps(sg, mss, arr_lo, arr_hi, rr, t=None):
        dn, up = ("bullish", "bearish") if sg == 1 else ("bearish", "bullish")
        d = "bull" if sg == 1 else "bear"
        return dict(W1=tr["W1"] == dn, D1=tr["D1"] == dn, H4=tr["H4"] != up, H1=tr["H1"] == dn,
                    zone=B["range"]["loc"] == ("discount" if sg == 1 else "premium"), M15=mss,
                    array=any(a[0] == d and arr_lo <= a[2] and arr_hi >= a[1] for a in B["arr"]),
                    RR=rr >= 1.5, session=session(t or now) in ("London", "NY AM"))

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
                stop = ext - sg * .15 * a
                retrace = sym not in OTHERS and sym not in CRYPTO                  # FX: limit at 50% of the displacement leg (backtest PF 1.12 vs 0.95)
                if retrace:
                    legx = max(x["h"] for x in seg) if sg == 1 else min(x["l"] for x in seg)
                    entry = ext + (legx - ext) * 0.5
                else: entry = M15[ev["j"]]["c"]                                   # gold (and untested symbols): the CHoCH close, as tested (gold PF 1.79)
                risk = (entry - stop) * sg
                if risk <= 0: continue
                T = targets(ev["e"], entry, sg, risk); rr = abs(T[0] - entry) / risk if T else 0
                after = M15[ev["j"] + 1:]; fill_by = ev["e"] + 16 * 900
                if retrace:                                                        # the limit must fill before TP1 is reached and within 4 h
                    fi = None
                    for q, x in enumerate(after):
                        if T and ((x["h"] >= T[0]) if sg == 1 else (x["l"] <= T[0])): break
                        if x["t"] >= fill_by: break
                        if (x["l"] <= entry) if sg == 1 else (x["h"] >= entry): fi = q; break
                    hit = None if fi is not None or (now < fill_by and not (after and T and any(((x["h"] >= T[0]) if sg == 1 else (x["l"] <= T[0])) for x in after))) else "not filled"
                    after = after[fi:] if fi is not None else []
                else: hit = None
                hit = hit or next((("stopped" if ((x["l"] <= stop) if sg == 1 else (x["h"] >= stop)) else "TP1 hit") for x in after
                            if ((x["l"] <= stop) if sg == 1 else (x["h"] >= stop)) or (T and ((x["h"] >= T[0]) if sg == 1 else (x["l"] <= T[0])))), None)
                out.append(dict(sym=sym, setup="A", sg=sg, kind=kind, level=L, fired=ev["e"], raid_end=b["e"], entry=entry, stop=stop, risk=risk, T=T, rr=rr,
                                outcome=hit, st=stamps(sg, True, b["l"], b["h"], rr, ev["e"]), limit_entry=retrace, fill_by=fill_by if retrace else None))
            elif now - b["e"] <= 40 * 900 and (px - L) * sg > 0 and ("A", sg, "pending") not in seen:   # live price must still be back inside the level
                seen.add(("A", sg, "pending"))
                stop = (b["l"] if sg == 1 else b["h"]) - sg * .15 * a; T = targets(now, px, sg, abs(px - stop))
                lim = (T[0] + 1.5 * stop) / 2.5 if T else None                     # worst entry with TP1 >= 1.5R
                trig = None                                                          # nearest confirmed M15 swing beyond price: the CHoCH line
                for pp in range(len(M15) - 3, max(len(M15) - 120, 2), -1):
                    v = M15[pp]["h"] if sg == 1 else M15[pp]["l"]
                    if (eng.is_sh(M15, pp) if sg == 1 else eng.is_sl(M15, pp)) and (v - px) * sg > 0 and (trig is None or (v - trig) * sg < 0): trig = v
                rr = abs(T[0] - px) / abs(px - stop) if T and (px - stop) * sg > 0 else 0
                out.append(dict(sym=sym, setup="A", sg=sg, kind=kind, level=L, fired=None, raid_end=b["e"], entry=px, stop=stop, risk=abs(px - stop), T=T, rr=rr,
                                limit=lim, trigger=trig, outcome=None, st=stamps(sg, False, b["l"], b["h"], max(rr, 1.5 if lim and (lim - px) * sg >= 0 else rr))))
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
            st = stamps(sg, bu, min(entry, stop), max(entry, stop), 2.0, c3["e"])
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
    sp = [b["s"] for b in H1[-300:] if b.get("s") is not None]
    for c in out:
        c.update(px=px, spread=spread, dg=dg, contract=meta["spec"]["contractSize"], grade=B["grade"], verdict=B["verdict"], pos=round(B["range"]["pos"]),
                 trends=tr, score=sum(c["st"].values()), evidence=EVIDENCE.get(sym, {}).get(c["setup"], "PAPER"),
                 spread_ok=c["risk"] > 0 and spread <= 0.2 * c["risk"], blocked=c.get("blocked", False), pd=E.prevday(now))
        c["expires"] = expiry(c)
        if c.get("fill_by"): c["expires"] = max(c["expires"], c["fill_by"])     # a retrace limit stays valid until its fill deadline
    return out


# ------------------------------------------------------------------ sizing and text
def usd_per_unit(sym, quotes):
    """USD value of a 1.00 price move on 1 unit of the base currency (i.e. per unit of quote currency)."""
    q = sym[3:]
    if q == "USD" or sym in OTHERS: return 1.0
    if "USD" + q in quotes: return 1 / quotes["USD" + q]
    if q + "USD" in quotes: return quotes[q + "USD"]
    return None

def lots(c, quotes):
    u = usd_per_unit(c["sym"], quotes)
    if not u or c["risk"] <= 0: return None
    return int(BAL * 0.01 / (c["risk"] * c["contract"] * u) * 100) / 100

f = lambda c, x: f"{x:.{c['dg']}f}"
PIPS = {"XAUUSD": 0.1, "XAGUSD": 0.01, "USOIL": 0.01, "USTEC": 1.0, "BTCUSD": 1.0}
pip = lambda c: PIPS.get(c["sym"], 0.01 if c["sym"].endswith("JPY") else 0.0001)
unit = lambda c: "points" if c["sym"] in ("BTCUSD", "USTEC") else "pips"
TICK = lambda b: "✓" if b else "✗"

TOP_TAG = "⭐ TOP SETUP — one of the strongest-tested groups (backtest PF about 1.3 or better)"


BAR = "━━━━━━━━━━━━━━━━"


def action_block(c, quotes):
    """The order, plainly: direction, order type and price, stop, targets with what to close, size, validity."""
    side = "BUY" if c["sg"] == 1 else "SELL"; dot = "🟢" if c["sg"] == 1 else "🔴"; lim = c.get("limit_entry")
    order = f"{side} LIMIT at {f(c, c['entry'])}" if lim else f"{side} NOW at market ≈ {f(c, c['entry'])}"
    parts = [40, 35, 25] if c["setup"] == "A" and len(c["T"]) > 1 else [100]
    tps = [f"TP{i + 1} {f(c, t)} ({abs(t - c['entry']) / c['risk']:.1f}R) → close {w}%" for i, (t, w) in enumerate(zip(c["T"], parts if len(parts) == len(c["T"][:len(parts)]) else [100]))]
    lt = lots(c, quotes)
    L = [f"{dot} {side} {c['sym']} — {order}", BAR,
         f"ORDER: {order}" + (f" · valid until {wat(c['fill_by'], '%H:%M')} WAT · cancel if TP1 trades before it fills" if lim else ""),
         f"STOP LOSS: {f(c, c['stop'])} ({c['risk'] / pip(c):.1f} {unit(c)})",
         "TAKE PROFIT: " + " · ".join(tps[:len(parts)]) + (" · after TP1 move SL to entry" if len(parts) > 1 else ""),
         f"SIZE: {'%.2f lots at 1%% of $%s' % (lt, format(int(BAL), ',')) if lt else 'size to 1% risk'} (paper)", BAR]
    return L


# ---------------------------------------------------------------- VALIDATION GATE (08 Dec 2026, config liquidity_map.strict)
# Backtest of the live Setup A entries (~17 months, 3,141 trades) and Setup C (1,522 D1-aligned trades):
#   Setup C (Money Candle): PF 0.94, no subset with an edge (killzone 0.94, focus pairs 0.96; NZDCAD 0.41, GBPNZD 0.80)  -> no SIGNAL
#   Setup A on the 9 validated instruments: PF 1.65 · on every other instrument: PF 0.95                                    -> others no SIGNAL
#   Location in the 20-day range (9 validated): buy in discount / sell in premium PF 1.82 vs the wrong half PF 1.45           -> wrong half no SIGNAL
#   Tested and NOT adopted (made results worse or no better): H1 agreement (1.42 vs 1.76), W1+D1+H4 all agreeing (1.60 vs 1.66),
#   killzone-only (1.48 vs 1.74), no opposing D1/W1 array ahead (no better), prior-day raid of the target side (mixed: 1.48 vs 1.72 on the 9,
#   1.13 vs 0.88 elsewhere). These stay as information on the card, not as gates.
VALIDATED = {"GBPAUD", "AUDCHF", "EURAUD", "GBPUSD", "AUDNZD", "EURCHF", "XAUUSD", "CADCHF", "EURGBP"}


def range_pos(C, now):
    d1 = [b for b in C["D1"] if b["t"] + 86400 <= now][-20:]
    if len(d1) < 10: return None
    hi, lo = max(b["h"] for b in d1), min(b["l"] for b in d1)
    return None if hi <= lo else (hi, lo)


def validate(c, data, now):
    """(ok, reason). Strict gate for SIGNALs, both chats."""
    if not LMC.get("strict", True): return True, ""
    if c["setup"] == "C": return False, "Setup C rejected: no backtested edge (PF 0.94, 1,522 trades)"
    if c["sym"] not in VALIDATED: return False, "%s rejected: Setup A not validated on this instrument (non-validated pairs PF 0.95)" % c["sym"]
    rp = range_pos(data[c["sym"]][0], now)
    if rp:
        hi, lo = rp; pos = (c["entry"] - lo) / (hi - lo) * 100
        if (c["sg"] == 1 and pos > 50) or (c["sg"] == -1 and pos < 50):
            return False, "%s %s rejected: entry at %d%% of the 20-day range (buying premium / selling discount, PF 1.45 vs 1.82)" % (c["sym"], "BUY" if c["sg"] == 1 else "SELL", round(pos))
        c["range20"] = round(pos)
    return True, ""


_AMDX = {}


def amdx_lines(sym, data, now):
    if sym not in _AMDX:
        try: _AMDX[sym] = AX.lines(AX.read(eng.Engine(data[sym][0], now, sym), now, SS))
        except Exception as e: print(sym, "amdx failed:", type(e).__name__); _AMDX[sym] = []
    return _AMDX[sym]


def card(c, quotes, head="SIGNAL"):
    side = "BUY" if c["sg"] == 1 else "SELL"; st = c["st"]; tr = c["trends"]
    L = ([TOP_TAG] if c["setup"] == "A" and c["sym"] == "XAUUSD" and not c.get("limit_entry") else []) + action_block(c, quotes) + [f"Why: Liquidity Map Setup {c['setup']} · {c['evidence']}",
         (f"{head}: M15 CHoCH closed {wat(c['fired'], '%H:%M')} WAT · raided {NAME[c['kind']]} {'low' if c['sg'] == 1 else 'high'} {f(c, c['level'])}" if c["setup"] == "A" else
          f"{head}: H4 Money Candle C3 closed {wat(c['fired'], '%H:%M')} WAT (C1 {c['c_times'][0]}, C2 {c['c_times'][1]}) · raided {NAME[c['kind']]} {'low' if c['sg'] == 1 else 'high'} {f(c, c['level'])}")]
    if c.get("limit_entry"): L.append("Entry rule: limit at 50% of the move from the sweep to the CHoCH (FX)")
    L.append(f"Top-down: W1 {tr['W1']} {TICK(st['W1'])} · D1 {tr['D1']} {TICK(st['D1'])} · H4 {tr['H4']} {TICK(st['H4'])}")
    L.append(f"Bottom-up: M15 CHoCH {TICK(st['M15'])} · H1 {tr['H1']} {TICK(st['H1'])} · zone {c['pos']}% {TICK(st['zone'])} · D1/H4/W1 array {TICK(st['array'])} · session {TICK(st['session'])}")
    L.append(f"Confluences {c['score']}/9 · bias grade {c['grade']} · spread {c['spread'] / pip(c):.1f} {unit(c)}")
    ev = ("Backtest 07 Dec 2026, 28 FX pairs, 50% retrace entry: 3,065 trades, PF 1.12, profit comes from a few large runners" if c.get("limit_entry") else
          "Backtest 10 Dec 2026, gold ~17 months, RR 1.5+ entries, 1R exit: 61 trades, 59% win, PF 1.50, positive in both halves" if c.get("exit_1r") else
          "Backtest 07 Dec 2026, gold, CHoCH-close entry: 76 trades, PF 1.79" if c["sym"] == "XAUUSD" and c["setup"] == "A" else
          "Backtested 04 Dec 2026: within noise of zero" if c["sym"] in EVIDENCE else "Untested on these rules")
    if c.get("exit_1r"):                                                      # gold 1R version (PcJ's gold pathway, lm_gold_pcj.py)
        w1ok = tr["W1"] == ("bullish" if c["sg"] == 1 else "bearish")
        L.append("Exit rule (gold, 10 Dec 2026): 100% at 1R · passed the 1.5R-to-liquidity entry rule (first level " + f(c, c["T_liq"][0]) + ")")
        L.append("W1 " + ("agrees ✓ — backtest 27 trades, 67% win, PF 1.89" if w1ok else "against ✗ (shown, not required) — backtest 34 trades, 53% win, PF 1.26"))
    if c.get("range20") is not None: L.append(f"Validation ✓ validated instrument · entry at {c['range20']}% of the 20-day range ({'discount' if c['sg'] == 1 else 'premium'})")
    L += c.get("amdx", [])
    L.append(f"Expires {t12(c['expires'])} WAT · {ev} — paper trade only. Not advice.")
    return "\n".join(x for x in L if x)

# ---------------------------------------------------------------- RAID MONITOR
# Every raid of the previous day / week / month high or low, on every instrument, judged against the HTF picture.
# Stages (one message each): RAID (price trades through the level on M15) -> SWEPT or ACCEPTED (first H1 close
# after the raid) -> MSS (M15 change of character + displacement away from the raid, for swept raids).
RAID_KINDS = {"PD": ("previous day", "PDH", "PDL"), "PW": ("previous week", "PWH", "PWL"), "PM": ("previous month", "PMH", "PML")}


def htf_arrays(E, now):
    """Unfilled FVGs and unbroken order blocks on D1 (last 60 bars) and W1 (last 52 bars), completed bars only."""
    out = []
    for tf, n in (("D1", 60), ("W1", 52)):
        b = [x for x in E.comp[tf] if x["e"] <= now]
        if len(b) < 10: continue
        out += eng.pd_arrays(b, eng.structure(b)[1], tf, n)
    return out


def raid_scan(sym, C, meta, now):
    E = eng.Engine(C, now, sym); H1, M15 = E.comp["H1"], E.comp["M15"]
    H1c = [b for b in H1 if b["e"] <= now]; M15c = [b for b in M15 if b["e"] <= now]
    if len(H1c) < 30 or len(M15c) < 30: return [], []
    a1 = E.atr_h1[len(H1c) - 1] or 0
    if not a1: return [], []
    q = meta["quote"]; px = (q["bid"] + q["ask"]) / 2; dg = meta["spec"]["digits"]; fx = lambda x: f"{x:.{dg}f}"
    day0 = E.prevday(now)
    if not day0: return [], []
    ds = day0["e"]                                                             # today's session start (UTC day)
    # levels: (kind, side, price, scan-from time, opposite level, origin text)
    lv = []
    for k, per in (("PM", "MN"), ("PW", "W1"), ("PD", None)):
        x = E.prevday(now) if k == "PD" else E.prevper(now, per)
        if x: lv += [(k, 1, x["h"], ds, day0["l"], ""), (k, -1, x["l"], ds, day0["h"], "")]
    book = SS.Book(M15c, now); sess = []
    for k, side, L, S in book.levels(now):                                     # latest completed Asia / London / NY AM / NY PM (<= 20 h old)
        lv.append((k, side, L, S["end"], S["l"] if side == 1 else S["h"], f"{SS.NAME[k]} {'high' if side == 1 else 'low'} set {wat(S['ht'] if side == 1 else S['lt'], '%a %H:%M')} WAT"))
        if side == 1: sess.append(S)
    # merge levels that sit together (e.g. PDH = PWH = Asian high) so one raid gives one message naming every level
    groups = []
    for k, side, L, t0, opp, org in sorted(lv, key=lambda z: (z[1], z[2])):
        nm = RAID_KINDS[k][1 if side == 1 else 2] if k in RAID_KINDS else SS.LEVEL[k][0 if side == 1 else 1]
        g = next((g for g in groups if g["side"] == side and abs(g["L"] - L) <= 0.1 * a1), None)
        if g:
            g["names"].append(nm); g["kinds"].append(k); g["L"] = max(g["L"], L) if side == 1 else min(g["L"], L); g["t0"] = max(g["t0"], t0)
            if org: g["org"].append(org)
            if k in RAID_KINDS and not any(x in RAID_KINDS for x in g["kinds"][:-1]): g["opp"] = opp     # a PD / PW / PM member sets the target
        else: groups.append(dict(side=side, L=L, names=[nm], kinds=[k], t0=t0, opp=opp, org=[org] if org else []))
    for g in groups:                                                           # a PD / PW / PM member: scan from the day start as before
        if any(k in RAID_KINDS for k in g["kinds"]): g["t0"] = ds
    T = E.sp_pts * meta["spec"]["point"]                                      # typical spread: a raid must trade past the level by at least this
    arrs = htf_arrays(E, now)
    tr = {tf: (eng.structure([x for x in E.comp[tf] if x["e"] <= now])[0] or [None])[-1] for tf in ("W1", "D1", "H4")}
    d1 = [x for x in E.comp["D1"] if x["e"] <= now][-120:]
    piv = [(i, t_, p) for i, t_, p in ((i, "H", d1[i]["h"]) if eng.is_sh(d1, i) else (i, "L", d1[i]["l"]) if eng.is_sl(d1, i) else (None, None, None) for i in range(2, len(d1) - 2)) if i is not None]
    rhi = max([p for _, t_, p in piv if t_ == "H"][-1:] or [max(x["h"] for x in d1)]); rlo = min([p for _, t_, p in piv if t_ == "L"][-1:] or [min(x["l"] for x in d1)])
    rhi, rlo = max(rhi, max(x["h"] for x in M15c[-96:])), min(rlo, min(x["l"] for x in M15c[-96:]))
    out = []
    for g in groups:
        side, L = g["side"], g["L"]; name = " = ".join(g["names"]); sess_only = not any(k in RAID_KINDS for k in g["kinds"])
        tm = [b for b in M15c if b["t"] >= g["t0"]]
        if not tm: continue
        hit = next((b for b in tm if (b["h"] > L + T if side == 1 else b["l"] < L - T)), None)
        if not hit: continue
        if (hit["o"] > L if side == 1 else hit["o"] < L) and hit is tm[0]: continue     # opened beyond it (gap): not a raid
        after = [b for b in tm if b["t"] >= hit["t"]]
        ext = max(b["h"] for b in after) if side == 1 else min(b["l"] for b in after)
        h1 = [b for b in H1c if b["e"] > hit["t"]]
        close = h1[0] if h1 else None
        status = "RAID" if not close else ("SWEPT" if (close["c"] < L if side == 1 else close["c"] > L) else "ACCEPTED")
        t_status = close["e"] if close else hit["e"]; retest = None
        if close and status == "ACCEPTED":
            back = next((b for b in h1[1:] if (b["c"] < L if side == 1 else b["c"] > L)), None)
            # breakout retest: an M15 bar comes back to within 0.1 x H1 ATR of the level, then an M15 close beyond the extreme made since acceptance
            peak, touched = None, False
            for b in [b for b in M15c if b["t"] >= close["e"] and (not back or b["t"] < back["t"])]:
                if not touched:
                    peak = b["h"] if peak is None or (side == 1 and b["h"] > peak) else (b["l"] if side == -1 and b["l"] < peak else peak)
                    if (b["l"] <= L + 0.1 * a1 if side == 1 else b["h"] >= L - 0.1 * a1): touched = True
                elif (b["c"] > peak if side == 1 else b["c"] < peak): retest = b; break
            if back: status = "FAILED ACCEPTANCE"; t_status = back["e"]               # reclaim: accepted, then back inside on a later H1 close
            elif retest: status = "RETEST HELD"; t_status = retest["e"]
        rev = -side                                                            # the reversal direction
        inside = [x for x in arrs if x["lo"] <= ext and x["hi"] >= L] if side == 1 else [x for x in arrs if x["hi"] >= ext and x["lo"] <= L]
        opp = [x for x in inside if x["dir"] == ("bear" if side == 1 else "bull")]
        near = [x for x in arrs if x not in inside and abs(((x["lo"] + x["hi"]) / 2) - L) <= 2 * a1]
        ev = [e for e in E.m15_ev if e["e"] > hit["t"] and e["e"] <= now and e["type"] == "CHoCH" and e["dir"] == ("bear" if side == 1 else "bull")]
        mss = ev[0] if ev else None
        disp = None
        for b in after:
            if (b["c"] - b["o"]) * rev >= 0.6 * a1: disp = b; break
        move = (ext - px) * side                                               # distance price has come back from the raid extreme
        pos = (L - rlo) / (rhi - rlo) * 100 if rhi > rlo else 50
        prem = pos >= 50 if side == 1 else pos <= 50
        htf_rev = [tf for tf in ("W1", "D1") if tr[tf] == ("bear" if side == 1 else "bull")]
        htf_cont = [tf for tf in ("W1", "D1") if tr[tf] == ("bull" if side == 1 else "bear")]
        acc = status in ("ACCEPTED", "RETEST HELD")
        rs = 2 * (status in ("SWEPT", "FAILED ACCEPTANCE")) + 2 * bool(opp) + int(prem) + len(htf_rev) + int(bool(mss)) + int(bool(disp))
        cs = 2 * acc + len(htf_cont) + int(not opp) + int((tr["H4"] or "") == ("bull" if side == 1 else "bear"))
        if status == "RAID": verdict = "watch the H1 close: back %s %s = sweep (reversal case), close beyond = acceptance (continuation case)" % ("below" if side == 1 else "above", fx(L))
        elif status == "RETEST HELD": verdict = "BREAKOUT CONFIRMED — retest held (continuation %d/6)" % cs
        elif rs >= 6 and rs > cs: verdict = "REVERSAL candidate (%d/9)" % rs
        elif cs >= 4 and cs > rs: verdict = "CONTINUATION candidate (%d/6)" % cs
        else: verdict = "UNCLEAR: reversal %d/9 vs continuation %d/6" % (rs, cs)
        out.append(dict(sym=sym, side=side, L=L, name=name, status=status, ext=ext, hit=hit["t"], ds=g["t0"] if sess_only else ds, opp=opp, inside=inside, near=near,
                        mss=mss, disp=disp, prem=prem, pos=round(pos), tr=tr, htf_rev=htf_rev, rs=rs, cs=cs, verdict=verdict, px=px, fx=fx, a1=a1,
                        move=move, close=close, t_status=t_status, opp_lvl=g["opp"], sess_only=sess_only, kinds=g["kinds"], org=g["org"],
                        win=SS.session(hit["t"]), qtr=SS.quarter(hit["t"]), retest=retest))
    return out, [dict(sym=sym, key=S["key"], h=S["h"], l=S["l"], ht=S["ht"], lt=S["lt"], end=S["end"], fx=fx) for S in sess]


# Backtest of the read (28 FX + gold, ~17 months, 14,444 raid stages, each scored only with data known at the time):
# share of raids where price reached the opposite previous-day level before the raid extreme, by reversal score.
RAID_REACH = {0: 5, 1: 2, 2: 4, 3: 7, 4: 8, 5: 13, 6: 14, 7: 19, 8: 30, 9: 37}


# Session-level raids (Asia / London / NY AM / NY PM highs-lows, 28 FX + gold, oil, Nasdaq, ~17 months, 97,576 verdicts):
# share that reached the opposite side of that session's range before the raid extreme, by reversal score (swept or reclaimed)
SESS_REACH = {0: 36, 1: 36, 2: 36, 3: 36, 4: 44, 5: 51, 6: 47, 7: 54, 8: 67, 9: 71}


def raid_evidence(r):
    if r["status"] == "RAID": return "Backtest: judge after the H1 close."
    if r.get("sess_only"):
        if r["status"] in ("ACCEPTED", "RETEST HELD"):
            return ("Backtest (session levels): " + ("after a held retest price extended one session range beyond the level 57% of the time (opposite side 8%)"
                    if r["status"] == "RETEST HELD" else "after acceptance price extended one session range beyond 40% of the time (opposite side 12%)") +
                    ". As 2R trades from the close: retest-held continuation PF 1.10, everything else below 1. Context only.")
        return (f"Backtest (session levels): at reversal score {r['rs']}/9 price reached the other side of that session's range before the raid extreme "
                f"{SESS_REACH.get(r['rs'], 36)}% of the time{' (reclaims 57% overall)' if r['status'] == 'FAILED ACCEPTANCE' else ''}. As a 2R trade from the close: no edge. Context only.")
    return (f"Backtest: at reversal score {r['rs']}/9, price reached the opposite previous-day level before the raid extreme "
            f"{RAID_REACH.get(r['rs'], 0)}% of the time. As a trade from the H1 close (2R, spread in) neither read had an edge: context only.")


def plan_lines(c):
    le = "≤" if c["sg"] == 1 else "≥"
    return [f"Setup A plan ({'BUY' if c['sg'] == 1 else 'SELL'}): trigger M15 close {'above' if c['sg'] == 1 else 'below'} {f(c, c['trigger']) if c.get('trigger') else 'the next M15 swing'} · enter only if price {le} {f(c, c['limit'])} · "
            f"SL {f(c, c['stop'])} · TP1 {f(c, c['T'][0])}" + (f" · TP2 {f(c, c['T'][1])}" if len(c["T"]) > 1 else "") + f" · confluences {c['score']}/9"]


def raid_card(r, stage):
    s, fx = r["side"], r["fx"]; arrow = "⬆️" if s == 1 else "⬇️"; nm = lambda x: f"{x['tf']} {x['dir']} {x['kind']} {fx(x['lo'])} – {fx(x['hi'])}"
    L = [f"📍 CONTEXT — {r['sym']} {arrow} RAID of {r['name']} {fx(r['L'])} · {stage} · not a trade",
         f"Session: {r['win']}" + (f" · {'; '.join(r['org'])}" if r.get("org") else ""),
         *r.get("amdx", []),
         f"Raided at {wat(r['hit'], '%H:%M')} WAT · extreme {fx(r['ext'])} · price now {fx(r['px'])}" + (f" · H1 closed {fx(r['close']['c'])}" if r["close"] else " · H1 not closed yet"),
         "HTF array at the raid: " + ("; ".join(nm(x) for x in r["inside"]) if r["inside"] else "none") + (f" · near: {'; '.join(nm(x) for x in r['near'][:2])}" if r["near"] else ""),
         f"Bias: W1 {r['tr']['W1']} · D1 {r['tr']['D1']} · H4 {r['tr']['H4']} · level at {r['pos']}% of the D1 range ({'premium' if r['pos'] >= 50 else 'discount'})",
         f"Order flow after the raid: M15 MSS {'✓ ' + wat(r['mss']['e'], '%H:%M') if r['mss'] else '✗'} · displacement {'✓ ' + wat(r['disp']['e'], '%H:%M') if r['disp'] else '✗'}",
         f"Read: {r['verdict']}" + ("" if r["status"] == "RAID" else (" → favours " + (("SELL" if s == 1 else "BUY") if r["verdict"].startswith("REVERSAL") else ("BUY" if s == 1 else "SELL") if r["verdict"].startswith(("CONTINUATION", "BREAKOUT")) else "no side yet")) + " (context, not an order)"),
         f"Reversal invalid beyond {fx(r['ext'])}." if r["status"] not in ("ACCEPTED", "RETEST HELD") else f"Continuation fails on an H1 close back {'below' if s == 1 else 'above'} {fx(r['L'])}.",
         *(plan_lines(r["plan"]) if r.get("plan") else []),
         raid_evidence(r),
         "Context alert, not a trade on its own. Setup A / SIGNAL alerts follow if the entry rules fire. Not advice."]
    return "\n".join(L)


def armed_card(c, quotes):
    side = "BUY" if c["sg"] == 1 else "SELL"; tr = c["trends"]; st = c["st"]; le = "≤" if c["sg"] == 1 else "≥"
    if c["setup"] == "A":
        head = f"⏳ WATCH ONLY — possible {side} {c['sym']} · NO ORDER YET (Liquidity Map ARMED, Setup A · {c['evidence']})"
        L = [head, BAR, f"Sweep confirmed: H1 closed back {'above' if c['sg'] == 1 else 'below'} the {NAME[c['kind']]} {'low' if c['sg'] == 1 else 'high'} {f(c, c['level'])} at {wat(c['raid_end'], '%H:%M')} WAT · price now {f(c, c['px'])}",
             (f"Trigger (live rule): M15 close {'above' if c['sg'] == 1 else 'below'} {f(c, c['trigger']) if c.get('trigger') else 'the next M15 swing'} = CHoCH; enter only if price is {le} {f(c, c['limit'])} (TP1 ≥ 1.5R)"
              if c["sym"] in OTHERS or c["sym"] in CRYPTO else
              f"Trigger (live rule): M15 close {'above' if c['sg'] == 1 else 'below'} {f(c, c['trigger']) if c.get('trigger') else 'the next M15 swing'} = CHoCH, then a {'BUY' if c['sg'] == 1 else 'SELL'} LIMIT at 50% of the move from the sweep {'low' if c['sg'] == 1 else 'high'} to the CHoCH; "
              f"it only qualifies if that limit is {le} {f(c, c['limit'])} (TP1 ≥ 1.5R). The SIGNAL alert gives the exact limit."),
             f"SL ≈ {f(c, c['stop'])} (beyond the sweep) · TP1 {f(c, c['T'][0])}" + (f" · TP2 {f(c, c['T'][1])}" if len(c['T']) > 1 else "") + (f" · TP3 {f(c, c['T'][2])}" if len(c['T']) > 2 else ""),
             f"Watch window: until {t12(c['raid_end'] + 40 * 900)} WAT (40 M15 bars after the sweep)"]
    else:
        L = [f"⏳ WATCH ONLY — possible {side} {c['sym']} · NO ORDER YET (Liquidity Map ARMED, Setup C Money Candle stage 2 · {c['evidence']})", BAR,
             f"C1 + C2 done at a mapped level ({NAME[c['kind']]} {f(c, c['level'])}); C3 is forming and closes {wat(c['c3_close'], '%H:%M')} WAT",
             f"Signal if C3 closes {'above' if c['sg'] == 1 else 'below'} C2 · SL ≈ {f(c, c['stop'])} · target 2R"]
    L.append(f"Top-down: W1 {tr['W1']} {TICK(st['W1'])} · D1 {tr['D1']} {TICK(st['D1'])} · H4 {tr['H4']} {TICK(st['H4'])} · H1 {tr['H1']} {TICK(st['H1'])} · zone {c['pos']}% {TICK(st['zone'])} · array {TICK(st['array'])}")
    L.append("Early warning, not a trade on its own: the SIGNAL alert follows if the trigger prints. Paper only. Not advice.")
    return "\n".join(L)

CAL_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"   # Forex Factory weekly calendar (times converted to WAT here)
CAL_CACHE = os.path.join(HERE, "state", "calendar.json")
AFFECTS = {"USD": "all USD pairs, XAUUSD, XAGUSD, USTEC, BTCUSD", "EUR": "EUR pairs", "GBP": "GBP pairs", "JPY": "JPY pairs", "AUD": "AUD pairs",
           "NZD": "NZD pairs", "CAD": "CAD pairs, USOIL", "CHF": "CHF pairs", "CNY": "AUD, NZD, XAUUSD"}


def econ_calendar(now):
    """High-impact (and US medium-impact) events this week: [(unix, ccy, impact, title, forecast, previous)]. Cached 1 h; [] if unreachable."""
    c = json.load(open(CAL_CACHE)) if os.path.exists(CAL_CACHE) else {}
    if c.get("t", 0) > now - 3600 and "ev" in c: return c["ev"]
    try:
        req = urllib.request.Request(CAL_URL, headers={"User-Agent": "Mozilla/5.0"})
        ev = []
        for e in json.load(urllib.request.urlopen(req, timeout=20)):
            imp = e.get("impact"); cur = (e.get("country") or "").upper()
            if imp != "High" and not (imp == "Medium" and cur == "USD"): continue
            try: t = int(dt.datetime.fromisoformat(e["date"]).timestamp())
            except Exception: continue
            ev.append((t, cur, imp, e.get("title", ""), e.get("forecast") or "", e.get("previous") or ""))
        json.dump({"t": now, "ev": ev}, open(CAL_CACHE, "w")); return ev
    except Exception as e:
        print("calendar unavailable:", type(e).__name__); return c.get("ev", [])


def calendar_block(now, week=False):
    """Event calendar for the watchlists, in WAT (DST handled by the feed's own UTC offsets): the next 24 h, or the whole week."""
    ev = sorted(econ_calendar(now))
    if not ev: return "\n\n📅 Event calendar: not available this run, check Forex Factory yourself."
    a, b = (now - 3600, now + 7 * 86400) if week else (now - 3600, now + 24 * 3600)
    rows = [e for e in ev if a <= e[0] <= b]
    head = "\n\n📅 THIS WEEK — high-impact events (WAT)" if week else "\n\n📅 NEXT 24 H — high-impact events (WAT)"
    if not rows: return head + ":\nnone scheduled."
    out, day = [], None
    for t, cur, imp, title, fc, pv in rows:
        d = wat(t, "%a %d %b")
        if week and d != day: out.append(f"— {d}"); day = d
        out.append(f"{'🔴' if imp == 'High' else '🟠'} {wat(t, '%H:%M')} {cur} {title}" + (f" · f {fc}" if fc else "") + (f" · p {pv}" if pv else ""))
    hit = sorted({cur for _, cur, imp, *_ in rows if imp == "High"})
    tail = "\nMoves: " + " · ".join(f"{c} → {AFFECTS.get(c, c + ' pairs')}" for c in hit) if hit else ""
    return head + ":\n" + "\n".join(out[:40]) + tail + "\nAvoid new entries 15 min before / 30 min after a 🔴 event on that currency (f = forecast, p = previous)."


def digest(cands, quotes, now):
    live = [c for c in cands if not c["blocked"] and c["evidence"] != "NOT SUPPORTED" and c["spread_ok"] and c["outcome"] is None and c["expires"] > now
            and (c.get("stage2") or (c["setup"] == "A" and c["fired"] is None and c.get("limit")) or (c["fired"] and now - c["fired"] <= 3600))]
    live.sort(key=lambda c: (-c["score"], -(c["rr"] or 0)))
    top = live[:5]
    L = [f"PcJ LIQUIDITY MAP · TOP {len(top)} WATCHLIST · {wat(now)} WAT", ("28 FX pairs + gold, silver, oil, Nasdaq (+ BTC) scanned" if market_open(now) else "Weekend: BTCUSD only") + " · paper only · ranked by confluences (not a probability)"]
    for i, c in enumerate(top, 1):
        side = "BUY" if c["sg"] == 1 else "SELL"; miss = ", ".join(k for k, v in c["st"].items() if not v) or "none"
        if c.get("stage2"): what = f"Money Candle stage 2 — C3 closes {wat(c['c3_close'], '%H:%M')} WAT; SL ≈ {f(c, c['stop'])}"
        elif c["setup"] == "A" and c["fired"] is None:
            what = f"raided {NAME[c['kind']]} {f(c, c['level'])} — waiting for M15 CHoCH; valid entry {'≤' if c['sg'] == 1 else '≥'} {f(c, c['limit'])}, SL ≈ {f(c, c['stop'])}, TP1 {f(c, c['T'][0])}"
        else: what = f"fired {wat(c['fired'], '%H:%M')} — entry {f(c, c['entry'])}, SL {f(c, c['stop'])}"
        what += f"\n   Expires {t12(c['expires'])} WAT"
        L.append(f"{i}. {c['sym']} {side} · Setup {c['setup']} · {c['score']}/9 · missing: {miss}\n   {what}")
    if not top: L.append("Nothing passes the filters right now. Stand aside.")
    return "\n".join(L)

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
    live = [c for c in cands if not c["blocked"] and c["evidence"] != "NOT SUPPORTED" and c["spread_ok"] and c["outcome"] is None and c["expires"] > now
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


# PcJ's own chat (TG_*) gets the focus list only: the 9 instruments that held up per instrument in the 07 Dec 2026
# backtest plus USOIL, EURUSD, USTEC and BTCUSD (PcJ's choice). The second chat (LM_TG_*) keeps every instrument.
FOCUS = {"GBPAUD", "AUDCHF", "EURAUD", "GBPUSD", "AUDNZD", "EURCHF", "XAUUSD", "CADCHF", "EURGBP", "USOIL", "EURUSD", "USTEC", "BTCUSD"}


def destinations(sym=None, only=None):
    """Telegram chats for one message: ('second', ...) = LM bot chat, all instruments; ('pcj', ...) = PcJ, focus list only."""
    out = []
    for who, tok, chat in (("second", "LM_TG_TOKEN", "LM_TG_CHAT_ID"), ("pcj", "TG_BOT_TOKEN", "TG_CHAT_ID")):
        if only and who != only: continue
        if who == "pcj" and sym and sym not in FOCUS: continue
        t, c = os.environ.get(tok), os.environ.get(chat)
        if t and c and (t, c) not in [x[1:] for x in out]: out.append((who, t, c))
    return [x[1:] for x in out]

LABEL = "🟩 [LIQUIDITY MAP v2.1]"
# Switches in config.json "liquidity_map": context_cards (📍 raid cards) and watch_cards (⏳ WATCH ONLY). When off, PcJ's chat (TG_*) no
# longer gets them; the second chat (LM_TG_*) still gets everything. SIGNALs, watchlists and briefs go to both as before.
try: LMC = json.load(open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config.json"))).get("liquidity_map", {})
except Exception: LMC = {}

def telegram(text, dry, sym=None, only=None, label=None):
    text = (LABEL + "\n" if label is None else label) + text
    dest = destinations(sym, only)
    if dry or not dest: print(f"----- (not sent · {only or 'both chats'}{' · ' + sym if sym else ''})\n" + text); return True
    ok = 0; parts = [""]
    for ln in text.split("\n"):                                               # Telegram limit 4096 characters: split on line breaks
        if len(parts[-1]) + len(ln) + 1 > 3900: parts.append("")
        parts[-1] += ("\n" if parts[-1] else "") + ln
    for i, (tok, chat) in enumerate(dest, 1):
        good = True
        for p in parts:
            data = urllib.parse.urlencode(dict(chat_id=chat, text=p, disable_web_page_preview="true")).encode()
            try:
                with urllib.request.urlopen(f"https://api.telegram.org/bot{tok}/sendMessage", data, timeout=30) as r: good &= r.status == 200
            except Exception as e: print(f"telegram error (chat {i} of {len(dest)}):", type(e).__name__); good = False
        ok += good
    print(f"telegram: delivered to {ok} of {len(dest)} chats")
    return ok > 0



# ------------------------------------------------------------------ paper-trade log (prompt v1.9, Step 8 source)
LOGF = os.path.join(HERE, "state", "alerts.json")
DUR = {"M15": 900}

def log_alert(log, c, key, now):
    w = [0.40, 0.35, 0.25][:len(c["T"])] if c["setup"] == "A" else [1.0]
    if c["setup"] == "A": w[-1] += 1 - sum(w)
    log.append(dict(id=key, sym=c["sym"], setup=c["setup"], side="BUY" if c["sg"] == 1 else "SELL", sg=c["sg"], fired=c["fired"], alerted=now,
                    fired_wat=t12(c["fired"]), entry=c["entry"], stop=c["stop"], risk=c["risk"], targets=c["T"], weights=w,
                    px_at_alert=c["px"], spread=c["spread"], score=c["score"], missing=[k for k, v in c["st"].items() if not v],
                    evidence=c["evidence"], expires=c["expires"], status="pending" if c.get("limit_entry") else "open", result_r=None, exit=None, exit_wat=None, reason=None,
                    fill_by=c.get("fill_by")))

def resolve(log, data, now):
    """Score open paper trades on M15 bars, same rules as the backtest: stop first in a bar, BE after TP1 (Setup A),
    one spread deducted, FX closed at the last bar before the Friday close."""
    done = 0
    for r in log:
        if r["status"] == "pending" and r["sym"] in data:                    # retrace limit: fill before TP1 and before fill_by, else cancelled
            sg = r["sg"]
            for b in data[r["sym"]][0]["M15"]:
                if b["t"] < r["fired"] or b["t"] + 900 > now: continue
                if b["t"] >= r["fill_by"] or ((b["h"] >= r["targets"][0]) if sg == 1 else (b["l"] <= r["targets"][0])): r["status"] = "cancelled"; r["reason"] = "not filled"; break
                if (b["l"] <= r["entry"]) if sg == 1 else (b["h"] >= r["entry"]): r["status"] = "open"; r["fired"] = b["t"]; break
        if r["status"] != "open" or r["sym"] not in data: continue
        M15 = data[r["sym"]][0]["M15"]; sg = r["sg"]; stop = r["stop"]; left = 1.0; R = 0.0; tg = list(zip(r["targets"], r["weights"]))
        cap = None
        if r["sym"] not in CRYPTO:
            fc = dt.datetime.fromtimestamp(r["fired"], UTC); fc = fc + dt.timedelta(days=(4 - fc.weekday()) % 7)
            cap = int(fc.replace(hour=21, minute=0, second=0, microsecond=0).timestamp())
        last = None
        for b in M15:
            if b["t"] < r["fired"] or b["t"] + 900 > now: continue
            if cap and b["t"] + 900 > cap: break
            last = b
            if (sg == 1 and b["l"] <= stop) or (sg == -1 and b["h"] >= stop):
                R += left * (stop - r["entry"]) * sg / r["risk"]; left = 0; r["exit"] = b["t"]; r["reason"] = "stop" if R < 0.01 else "breakeven/stop after TP1"; break
            while tg and ((sg == 1 and b["h"] >= tg[0][0]) or (sg == -1 and b["l"] <= tg[0][0])):
                L, w = tg.pop(0); R += w * (L - r["entry"]) * sg / r["risk"]; left -= w
                if r["setup"] == "A": stop = r["entry"]
            if left <= 1e-9: r["exit"] = b["t"]; r["reason"] = "targets hit"; break
        if left > 1e-9 and cap and now >= cap + 900 and last:
            R += left * (last["c"] - r["entry"]) * sg / r["risk"]; left = 0; r["exit"] = last["t"]; r["reason"] = "closed at Friday close"
        if left <= 1e-9:
            r["result_r"] = round(R - r["spread"] / r["risk"], 2); r["status"] = "closed"; r["exit_wat"] = t12(r["exit"]); done += 1
    return done

RLOG = os.path.join(HERE, "state", "cards.json")


def log_raid(rl, r, key, now):
    rev = r["status"] not in ("ACCEPTED", "RETEST HELD"); sg = -r["side"] if rev else r["side"]
    stop = (r["ext"] - sg * 0.15 * r["a1"]) if rev else (r["L"] - sg * 0.5 * r["a1"])
    rl.append(dict(kind="raid", id=key, sym=r["sym"], sg=sg, sess=bool(r.get("sess_only")), win=r.get("win"), read="reversal" if rev else "continuation", verdict=r["verdict"].split(" (")[0].split(":")[0],
                   rs=r["rs"], cs=r["cs"], entry=r["px"], stop=stop, ext=r["ext"], opp=r["opp_lvl"], t=now, status="open", R=None, reach=None))


def log_armed(rl, c, key, now):
    if c["setup"] != "A": return
    rl.append(dict(kind="armed", id=key, sym=c["sym"], sg=c["sg"], entry=c["level"], stop=c["stop"], tp1=c["T"][0], t=now, status="pending", R=None))


def resolve_cards(rl, data, now):
    """Raid cards: a 2R test trade from the price at the card (stop beyond the raid extreme for a reversal read, half an
    ATR back through the level for a continuation read) and whether price reached the opposite previous-day level
    before the raid extreme. ARMED cards: a limit back at the swept level, stop / TP1 as on the card. 24 h max."""
    for r in rl:
        if r["status"] not in ("open", "pending") or r["sym"] not in data: continue
        M = [b for b in data[r["sym"]][0]["M15"] if b["t"] >= r["t"] and b["t"] + 900 <= now]
        sg, e, st = r["sg"], r["entry"], r["stop"]; risk = (e - st) * sg
        if risk <= 0: r["status"] = "void"; continue
        if r["kind"] == "armed" and r["status"] == "pending":
            i = next((i for i, b in enumerate(M) if (b["l"] <= e if sg == 1 else b["h"] >= e)), None)
            if i is None:
                if now - r["t"] > 10 * 3600: r["status"] = "unfilled"
                continue
            r["status"] = "open"; M = M[i:]
        tgt = r.get("tp1") or e + sg * 2 * risk; out = None
        for b in M:
            if r["kind"] == "raid" and r["reach"] is None:
                if (b["h"] > r["ext"]) if r["sg"] == -1 else (b["l"] < r["ext"]): r["reach"] = False
                elif (b["l"] <= r["opp"]) if r["sg"] == -1 else (b["h"] >= r["opp"]): r["reach"] = True
            if (sg == 1 and b["l"] <= st) or (sg == -1 and b["h"] >= st): out = -1.0; break
            if (sg == 1 and b["h"] >= tgt) or (sg == -1 and b["l"] <= tgt): out = (tgt - e) * sg / risk; break
        if out is None and now - r["t"] > 24 * 3600 and M: out = (M[-1]["c"] - e) * sg / risk
        if out is not None: r["status"] = "closed"; r["R"] = round(out, 2)


def cards_week(rl, now):
    wk = [r for r in rl if r["t"] >= now - 7 * 86400]
    if not wk: return []
    L = ["Context cards this week (paper test trades from the card, 24 h max):"]
    for lab, f_ in (("Raid · reversal read", lambda r: r["kind"] == "raid" and r["read"] == "reversal"), ("Raid · continuation read", lambda r: r["kind"] == "raid" and r["read"] == "continuation"),
                    ("  of which session highs / lows", lambda r: r["kind"] == "raid" and r.get("sess")),
                    ("ARMED · limit at the swept level", lambda r: r["kind"] == "armed")):
        g = [r for r in wk if f_(r)]; c = [r["R"] for r in g if r["status"] == "closed"]
        if not g: continue
        reach = [r["reach"] for r in g if r.get("reach") is not None]
        L.append(f"  {lab}: {len(g)} cards · {len(c)} closed · {sum(x > 0 for x in c)} wins · {sum(c):+.2f}R" + (f" · reached the opposite PD level first {100 * sum(reach) // len(reach)}%" if reach else ""))
    return L


def weekly_card(log, now, rl=()):
    """Saturday scorecard: the week's paper trades and the running totals toward the clearing rule (30 trades)."""
    d = dt.datetime.fromtimestamp(now, UTC)
    mon = d.replace(hour=0, minute=0, second=0, microsecond=0) - dt.timedelta(days=d.weekday())
    wk = [r for r in log if r["fired"] >= mon.timestamp()]
    def line(rs):
        c = [r for r in rs if r["status"] == "closed"]; R = [r["result_r"] for r in c]
        if not c: return f"{len(rs)} alerted, 0 closed"
        pos = sum(x for x in R if x > 0); neg = -sum(x for x in R if x < 0)
        return f"{len(rs)} alerted · {len(c)} closed · {sum(x > 0 for x in R)} wins · {sum(R):+.2f}R · avg {sum(R) / len(c):+.2f}R · PF {pos / neg:.2f}" if neg else f"{len(rs)} alerted · {len(c)} closed · {sum(R):+.2f}R · no losses"
    L = [f"PcJ LIQUIDITY MAP · WEEKLY PAPER SCORECARD · week of {mon.strftime('%d %b %Y')}", "This week: " + line(wk)]
    for st in ("A", "C"):
        rs = [r for r in wk if r["setup"] == st]
        if rs: L.append(f"  Setup {st}: " + line(rs))
    L.append("Running totals toward clearing (30 closed paper trades, avg R > 0, PF ≥ 1.3):")
    for st in ("A", "C"):
        c = [r for r in log if r["setup"] == st and r["status"] == "closed"]
        L.append(f"  Setup {st}: {len(c)}/30 closed" + (f" · avg {sum(r['result_r'] for r in c) / len(c):+.2f}R" if c else ""))
    for r in [r for r in wk if r["status"] == "closed"][-8:]:
        L.append(f"  {r['sym']} {r['setup']} {r['side']} {r['fired_wat']} → {r['result_r']:+.2f}R ({r['reason']})")
    L += cards_week(list(rl), now)
    L.append("Full log: liquidity-map/state/alerts.json, cards.json · run `review` for the full weekly review. Not advice.")
    return "\n".join(L)

# ------------------------------------------------------------------ main
def market_open(now):
    u = dt.datetime.fromtimestamp(now, UTC)
    return not (u.weekday() == 5 or (u.weekday() == 6 and u.hour < 22) or (u.weekday() == 4 and u.hour >= 21))

SLOG = os.path.join(HERE, "state", "sessions.json")
STAT = {"SWEPT": "swept", "ACCEPTED": "broken", "RETEST HELD": "broken + retest held", "FAILED ACCEPTANCE": "broken then reclaimed", "RAID": "being raided"}


def session_digest(sbook, now, cap=18):
    """Session levels for the watchlists: every Asia / London / NY AM / NY PM high-low raided since it formed, with the window it was
    taken in (London lunch / NY lunch raids called out), the stage and the read."""
    rows = []
    for s, v in sbook.items():
        for r in v["raids"]:
            if not r["sess_only"]: continue                                     # merged with PDH / PWH etc.: listed in the PD / PW / PM section
            lunch = "lunch" in r["win"]
            rows.append((-(lunch), -max(r["rs"], r["cs"]), f"{'🍽' if lunch else '·'} {s} {r['name']} {r['fx'](r['L'])} {STAT.get(r['status'], r['status'].lower())} in {r['win']} → {r['verdict'].split(' (')[0].split(':')[0]}"))
    if not rows: return "\n\nSession highs / lows: none raided yet."
    rows.sort()
    return ("\n\nSession highs / lows raided (Asia 20-00, London 02-05, NY AM 09:30-12, NY PM 13:30-16 New York time; 🍽 = taken in a London / NY lunch raid window):\n"
            + "\n".join(x[2] for x in rows[:cap]) + (f"\n… and {len(rows) - cap} more" if len(rows) > cap else ""))


def save_sessions(sbook, now, a):
    """Session record: the latest Asia / London / NY AM / NY PM range per instrument and what has happened to each high / low."""
    if a.dry_run or a.from_dir: return
    old = json.load(open(SLOG)) if os.path.exists(SLOG) else {}
    for s, v in sbook.items():
        rec = old.setdefault(s, {})
        for S in v["levels"]:
            k = f"{S['key']}|{dt.datetime.fromtimestamp(S['end'], NY).date()}"
            x = rec.setdefault(k, dict(session=SS.NAME[S["key"]], high=S["h"], low=S["l"], high_at=wat(S["ht"]), low_at=wat(S["lt"]), raids={}))
            for r in v["raids"]:
                for side, lvl in ((1, "high"), (-1, "low")):
                    if r["side"] == side and abs(r["L"] - x[lvl]) <= 0.1 * r["a1"] and r["hit"] >= S["end"]:
                        x["raids"][lvl] = dict(stage=r["status"], window=r["win"], quarter=r["qtr"], raided_at=wat(r["hit"]), read=r["verdict"].split(" (")[0])
        for k in sorted(rec)[:-12]: rec.pop(k)                                   # keep about the last three days per instrument
    json.dump(old, open(SLOG, "w"), indent=0, sort_keys=True)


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
    log = json.load(open(LOGF)) if os.path.exists(LOGF) else []
    closed = resolve(log, data, now)
    nyn = dt.datetime.fromtimestamp(now, NY); late_fri = nyn.weekday() == 4 and nyn.hour >= 12; sent = 0
    for c in sorted(cands, key=lambda c: -c["score"]):
        if not c["fired"] or c.get("stage2"): continue
        key = f"{c['sym']}|{c['setup']}|{c['sg']}|{c['fired']}"
        fresh = now - c["fired"] <= 45 * 60
        ok = (fresh and now < c["expires"] and c["outcome"] is None and not c["blocked"] and c["evidence"] != "NOT SUPPORTED" and c["spread_ok"] and c["rr"] >= 1.5
              and c["score"] >= MIN_SCORE and not (late_fri and c["sym"] not in CRYPTO) and key not in state)
        if ok and LMC.get("paused"): state[key] = now; continue                # alerts paused (config liquidity_map.paused)
        if ok:
            good, why = validate(c, data, now)
            if not good: print("REJECTED", key, "-", why); state[key] = now; continue          # fewer, better-validated alerts
            c["amdx"] = amdx_lines(c["sym"], data, now)
        to = None if LMC.get("signals_pcj", True) else "second"            # signals_pcj false = PcJ's chat gets no SIGNALs; the second chat still does
        if ok and telegram(card(c, quotes), a.dry_run, c["sym"], only=to): state[key] = now; sent += 1; log_alert(log, c, key, now)
    allr = []; rlog = json.load(open(RLOG)) if os.path.exists(RLOG) else []; sbook = {}
    pend = [c for c in cands if c["setup"] == "A" and c["fired"] is None and c.get("limit") and c["T"]]
    for s, (C, m) in data.items():                                            # RAID monitor: every PD / PW / PM high-low raid, every instrument
        try: rs, sl = raid_scan(s, C, m, now)
        except Exception as e: print(s, "raid scan failed:", type(e).__name__, e); continue
        sbook[s] = dict(levels=sl, raids=[r for r in rs if r["sess_only"] or any(k in SS.RANGES for k in r["kinds"])])
        for r in rs:
            if late_fri and s not in CRYPTO: continue
            base = f"raid|{s}|{r['side']}|{round(r['L'], 6)}|{r['ds']}"
            # significant = the raid traded into a D1 / W1 FVG or OB, or took a weekly / monthly level: sent live, every stage.
            # Other previous-day raids are listed in the pre-London / pre-NY watchlists instead (RAID_LIVE_ALL=1 sends them too).
            if r["sess_only"]:
                # session-only levels (Asia / London / NY AM / NY PM): live only on the two strongest-tested confirmations —
                # sweep or reclaim with reversal score >= 8 (reached the other side 67-71%) and breakout retest held with
                # continuation >= 5 (extended one range 57%). Every other session raid goes to the session log and watchlists.
                sig = (r["status"] in ("SWEPT", "FAILED ACCEPTANCE") and r["rs"] >= 8) or (r["status"] == "RETEST HELD" and r["cs"] >= 5)
            else: sig = bool(r["inside"]) or any(k in ("PW", "PM") for k in r["kinds"])
            r["sig"] = sig; allr.append(r)
            if not (sig or os.environ.get("RAID_LIVE_ALL") == "1"): continue
            r["plan"] = next((c for c in pend if c["sym"] == s and c["sg"] == -r["side"] and abs(c["level"] - r["L"]) <= 0.2 * r["a1"]), None)
            stages = [] if r["sess_only"] and r["status"] == "RAID" else [("RAID IN PROGRESS", base + "|raid")] if r["status"] == "RAID" else [(r["status"], base + "|" + r["status"])]
            if sig and r["mss"] and r["status"] in ("SWEPT", "FAILED ACCEPTANCE"): stages.append(("MSS CONFIRMED", base + "|mss"))
            EARLIER = {"SWEPT": ["raid"], "ACCEPTED": ["raid"], "RETEST HELD": ["raid", "ACCEPTED"], "FAILED ACCEPTANCE": ["raid", "ACCEPTED", "RETEST HELD"], "MSS CONFIRMED": ["raid"]}
            for stage, key in stages:
                if key in state: continue
                t_ev = r["hit"] if stage == "RAID IN PROGRESS" else r["mss"]["e"] if stage == "MSS CONFIRMED" else r["t_status"]
                if now - t_ev > 2 * 3600: state[key] = now; continue                 # stale stage (e.g. first run): record, do not send
                quiet = not LMC.get("context_cards", True)                 # off = PcJ's chat skips it; the second chat still gets it
                r["amdx"] = amdx_lines(s, data, now)
                if LMC.get("paused"): state[key] = now; continue
                if (LMC.get("drop_weak_raid_reads", True) and stage != "RAID IN PROGRESS"
                        and r["verdict"].startswith(("UNCLEAR", "CONTINUATION"))):     # 17 Dec 2026 (PcJ): live 7-17 Dec UNCLEAR 25% wins -21R,
                    state[key] = now; print("weak read not sent:", key, r["verdict"][:40]); continue   # CONTINUATION 32% -5.6R
                if telegram(raid_card(r, stage), a.dry_run, s, only="second" if quiet else None):
                    state[key] = now; sent += 1
                    if r.get("plan"): state[f"armed|{s}|A|{r['plan']['sg']}|{r['plan']['raid_end']}"] = now   # no separate ARMED card for this sweep
                    if stage in ("SWEPT", "ACCEPTED", "RETEST HELD", "FAILED ACCEPTANCE"): log_raid(rlog, r, key, now)
                    if stage in ("SWEPT", "ACCEPTED", "RETEST HELD", "FAILED ACCEPTANCE") and rlog and rlog[-1]["id"] == key:
                        try: DC.copy(sys.modules[__name__], raid_card(r, stage), rlog[-1], data, a.dry_run)   # copy to PcJ (27 Dec 2026)
                        except Exception as e: print("dayo copy failed:", type(e).__name__, e)
                for k2 in EARLIER.get(stage, []): state.setdefault(base + "|" + k2, now)  # never send an earlier stage after a later one
    for c in sorted(cands, key=lambda c: -c["score"]):                         # ARMED: early warning, sent once per sweep / money candle
        pend_a = c["setup"] == "A" and c["fired"] is None and c.get("limit") and c["T"] and now - c["raid_end"] <= 30 * 60
        pend_c = c.get("stage2") and not c["blocked"]
        if not (pend_a or pend_c): continue
        key = f"armed|{c['sym']}|{c['setup']}|{c['sg']}|{c.get('raid_end') or c.get('c3_close')}"
        if (key in state or c["blocked"] or c["evidence"] == "NOT SUPPORTED" or not c["spread_ok"] or c["score"] < MIN_SCORE - 1
                or (late_fri and c["sym"] not in CRYPTO)): continue
        if LMC.get("paused"): state[key] = now; continue
        quiet = not LMC.get("watch_cards", True)                          # off = PcJ's chat skips it; the second chat still gets it
        if telegram(armed_card(c, quotes), a.dry_run, c["sym"], only="second" if quiet else None): state[key] = now; sent += 1; log_armed(rlog, c, key, now)
        if rlog and rlog[-1]["id"] == key and rlog[-1]["kind"] == "armed":
            try: DC.copy(sys.modules[__name__], armed_card(c, quotes), rlog[-1], data, a.dry_run)   # copy to PcJ (27 Dec 2026)
            except Exception as e: print("dayo copy failed:", type(e).__name__, e)
    resolve_cards(rlog, data, now)
    try: DC.resolve(sys.modules[__name__], data, now, a.dry_run)
    except Exception as e: print("dayo copy resolve failed:", type(e).__name__, e)
    try:                                                                       # PDH / PDL watch (Dayo's request, 17 Dec 2026): Dayo's chat only
        import pd_watch as PW
        n_ = PW.run(sys.modules[__name__], data, now, allr, state, lambda t_: telegram(t_, a.dry_run, only="second", label=PW.TAG + "\n"))
        print("pd watch messages:", n_)
    except Exception as e: print("pd watch failed:", type(e).__name__, e)
    save_sessions(sbook, now, a)
    if not (a.dry_run or a.from_dir):
        try: json.dump(live_snapshot(cands, sbook, now, data, {x["id"] for x in log}), open(os.path.join(HERE, "state", "live.json"), "w"), separators=(",", ":"))
        except Exception as e: print("live snapshot failed:", type(e).__name__, e)
    # Asian Session Intelligence v1.4 (config.json liquidity_map.asian): the Asia report when the PcJ Asian window closes
    # (00:00 New York = 6:00 AM WAT in winter) and REFERENCE B1 / B2 cards in the London window. Both chats, all 13 Asia instruments.
    if LMC.get("asian", True):
        try:
            import asian as AS
            nyx = dt.datetime.fromtimestamp(now, NY); k = f"asia|report|{nyx.date()}"
            if nyx.weekday() < 5 and nyx.hour == 0 and k not in state:
                txt = AS.report(data, now)
                if txt and telegram(txt, a.dry_run, label=""): state[k] = now
            for key, txt in AS.cards(data, now, state):
                if telegram(txt, a.dry_run, label=""): state[key] = now; sent += 1
        except Exception as e: print("asian module failed:", type(e).__name__, e)
    # Confluence-zone heads-up (information only): PcJ's chat, focus list, one per zone per day (config liquidity_map.zone_alerts)
    if LMC.get("zone_alerts", True):
        import zones as ZN
        today = wat(now, "%Y-%m-%d")
        for s in sorted(FOCUS):
            if s not in data or (late_fri and s not in CRYPTO): continue
            try: C, m = data[s]; z = ZN.find(eng.Engine(C, now, s), m, now, SS)
            except Exception as e: print(s, "zone check failed:", type(e).__name__, e); continue
            if not z: continue
            near = [x for x in state if x.startswith(f"zone|{s}|{z['sg']}|") and x.endswith(today) and abs(float(x.split("|")[3]) - z["zlo"]) <= z["a"]]
            if near: continue
            if telegram(ZN.text(s, z, m["spec"]["digits"], wat), a.dry_run, s, only="pcj"): state[f"zone|{s}|{z['sg']}|{z['zlo']:.6f}|{today}"] = now
    # Macro briefs (Step 9): the scheduled brief tasks save each brief as liquidity-map/briefs/YYYY-MM-DD_HHMM_<kind>.txt;
    # every brief from the last two days that has not gone out yet is sent to BOTH Telegram chats.
    bdir = os.path.join(HERE, "briefs")
    for fn in sorted(os.listdir(bdir)) if os.path.isdir(bdir) else []:
        if not fn.endswith(".txt") or f"brief|{fn}" in state: continue
        try: day = dt.date.fromisoformat(fn[:10])
        except ValueError: continue
        if day < dt.datetime.fromtimestamp(now, SS.WAT).date() - dt.timedelta(days=1): continue
        txt = open(os.path.join(bdir, fn), encoding="utf-8").read().strip()
        if txt and telegram(txt, a.dry_run): state[f"brief|{fn}"] = now; sent += 1
    slot = None
    if nyn.hour == 1 and nyn.minute < 15: slot = "pre-London"                  # 07:00 WAT in winter: an hour before London opens
    if nyn.hour == 6 and 30 <= nyn.minute < 45: slot = "pre-NY"                # 12:30 WAT in winter: before the 07:00 NY killzone
    # One-off watchlist on request: change the text in liquidity-map/digest_request.txt and the running shift sends it on its next pass.
    rq = os.path.join(HERE, "digest_request.txt")
    req = open(rq).read().strip() if os.path.exists(rq) else ""
    forced = bool(req) and f"digest_request|{req}" not in state and not a.dry_run
    if forced: state[f"digest_request|{req}"] = now
    if a.digest or slot or forced:
        k = f"digest|{nyn.date()}|{slot or 'manual'}"
        if a.digest or forced or k not in state:
            sent_any = False
            for who, keep in (("second", lambda x: True), ("pcj", lambda x: x in FOCUS)):     # PcJ's watchlist: focus instruments only
                txt = digest([c for c in cands if keep(c["sym"])], quotes, now)
                if who == "pcj": txt = txt.replace("28 FX pairs + gold, silver, oil, Nasdaq (+ BTC) scanned", "Focus list (13 instruments) scanned")
                rr = sorted([r for r in allr if r["status"] != "RAID" and not r["sess_only"] and keep(r["sym"])], key=lambda r: (-r["sig"], -max(r["rs"], r["cs"])))
                if rr:
                    txt += "\n\nRaids of PDH / PDL / PWH / PWL / PMH / PML today (★ = at a D1 / W1 array or weekly / monthly level):\n" + "\n".join(
                        f"{'★' if r['sig'] else '·'} {r['sym']} {r['name']} {r['fx'](r['L'])} {r['status'].lower()} → {r['verdict'].split(':')[0]}" for r in rr[:15])
                txt += session_digest({k: v for k, v in sbook.items() if keep(k)}, now)
                txt += calendar_block(now, week=(slot == "pre-London" and nyn.weekday() == 0))   # Monday pre-London: whole week
                sent_any |= telegram(txt, a.dry_run, only=who)
            try:
                al_ = align_block(data, cands, now); sent_any |= telegram(al_, a.dry_run)     # three-system alignment, both chats
                if not (a.dry_run or a.from_dir):                                   # 11 Dec 2026: copy for PcJ's chat, sent by lm_gold_pcj.py (Dayo's send unchanged)
                    json.dump(dict(t=now, text=al_), open(os.path.join(HERE, "state", "alignment_last.json"), "w"))
            except Exception as e: print("alignment failed:", type(e).__name__, e)
            if sent_any: state[k] = now
    nyd = dt.datetime.fromtimestamp(now, NY)
    if nyd.weekday() == 5 and nyd.hour >= 1:                                  # Saturday from about 7 AM WAT
        k = f"weekly|{nyd.date()}"
        if k not in state and telegram(weekly_card(log, now, rlog), a.dry_run): state[k] = now
    cut = now - 7 * 86400; state = {k: v for k, v in state.items() if v >= cut}
    if not a.dry_run and not a.from_dir:
        os.makedirs(os.path.dirname(STATE), exist_ok=True); json.dump(state, open(STATE, "w"), indent=0, sort_keys=True)
        json.dump(log[-3000:], open(LOGF, "w"), indent=1); json.dump(rlog[-3000:], open(RLOG, "w"), indent=0)
    print("candidates", len(cands), "| alerts sent", sent, "| paper trades resolved", closed, "| open", sum(r["status"] == "open" for r in log))

if __name__ == "__main__":
    main()
