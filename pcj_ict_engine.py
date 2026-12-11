#!/usr/bin/env python3
"""PcJ Trading Intelligence — ICT engine v2.4 (reference implementation of prompt v2.4).

Contains NO credentials. The primary-feed key is read from <keydir>/.mtk (one line:
"x-api-key: <key>") and the account id from <keydir>/.uid. Read-only GET calls only.

  python3 -I pcj_ict_engine.py fetch   --symbol XAUUSD --keydir DIR --out DIR
  python3 -I pcj_ict_engine.py compute --out DIR
  python3 -I pcj_ict_engine.py build   --out DIR --template pcj_ict_page.html --html OUT.html
                                       [--calendar cal.json] [--prompt PROMPT.txt]
"""
import argparse, bisect, calendar, collections, datetime as dt, json, math, os, re, statistics, subprocess, sys, time
from urllib.parse import urlencode
from zoneinfo import ZoneInfo

VERSION = "2.4"
NY = ZoneInfo("America/New_York"); WAT = ZoneInfo("Africa/Lagos"); UTC = dt.timezone.utc
BASE = "https://app.metatraderapi.net"
LEN = {"M15": 900, "H1": 3600, "H4": 14400, "D1": 86400}
PAGES = {"M15": 36, "H1": 9, "H4": 3, "D1": 1}
WIN = {"MN": 60, "W1": 104, "D1": 120, "H4": 150, "H1": 150, "M15": 200}
PRI = {"PM": 0, "PW": 1, "PD": 2, "ASIA": 3, "SWING": 4}
LVN = {"PM": "PMH / PML", "PW": "PWH / PWL", "PD": "PDH / PDL", "ASIA": "Asia high / low", "SWING": "H1 swing"}
CRYPTO = ("BTCUSD", "ETHUSD")
KZ = ("London", "NY AM")
CHOCH_BARS = 40                    # M15 bars allowed from the raid's H1 close to the CHoCH (live: 40 = 10 h; backtests may change it)
SES = ["NY AM", "London close", "Asia", "London", "Off-hours"]
utc = lambda t: dt.datetime.fromtimestamp(t, UTC)
wat = lambda t, f="%a %d %b %H:%M": dt.datetime.fromtimestamp(t, WAT).strftime(f)


def refset(sym):
    nm = {"DXY": "US Dollar Index", "EURUSD": "EUR/USD", "USDJPY": "USD/JPY", "GBPUSD": "GBP/USD", "XAUUSD": "Gold", "XAGUSD": "Silver",
          "US500": "S&P 500", "US30": "Dow Jones", "USTEC": "Nasdaq 100", "BTCUSD": "Bitcoin", "ETHUSD": "Ether"}
    if sym in ("XAUUSD", "XAGUSD"):
        o = "XAGUSD" if sym == "XAUUSD" else "XAUUSD"
        r = [("DXY", "inverse"), ("EURUSD", "direct"), ("USDJPY", "inverse"), (o, "direct"), ("US500", "measured")]
    elif sym in CRYPTO:
        r = [("ETHUSD" if sym == "BTCUSD" else "BTCUSD", "direct"), ("USTEC", "measured"), ("DXY", "measured")]
    elif sym in ("US30", "USTEC", "US500"):
        r = [(x, "direct") for x in ("US30", "USTEC", "US500") if x != sym] + [("DXY", "measured")]
    elif len(sym) == 6 and "USD" in sym:
        r = [("DXY", "direct" if sym.startswith("USD") else "inverse")] + [(x, "measured") for x in ("EURUSD", "USDJPY", "GBPUSD") if x != sym][:2] + [("US500", "measured")]
    else:
        r = [("DXY", "measured"), ("US500", "measured")]
    return [(s, nm.get(s, s), rel) for s, rel in r]


# ============================================================ FETCH
def cmd_fetch(a):
    os.makedirs(a.out, exist_ok=True)
    uid = open(os.path.join(a.keydir, ".uid")).read().strip(); hdr = "@" + os.path.join(a.keydir, ".mtk")

    def api(ep, **q):
        q["id"] = uid
        for att in (1, 2):
            r = subprocess.run(["curl", "-sS", "-m", "60", "-A", "curl/8.5.0", "-H", hdr, "-w", "\n%{http_code}", f"{BASE}/{ep}?{urlencode(q)}"], capture_output=True, text=True)
            body, _, code = r.stdout.rpartition("\n")
            if code == "200":
                try: return json.loads(body)
                except Exception: return {"error": "non-json"}
            if att == 1 and code in ("000", "500", "502", "503", "504"): time.sleep(10); continue
            return {"error": "http " + code}
    tu = lambda s: calendar.timegm(dt.datetime.fromisoformat(s.replace("Z", "")).timetuple())

    def candles(sym, tf, pages, ns, now):
        allb = {}; frm = now; served = 0
        for _ in range(pages):
            got = None
            for n in ns:
                d = api("PriceHistoryEx", symbol=sym, timeFrame=tf, numBars=n, **{"from": frm})
                if isinstance(d, list) and d: got = d; break
            if not got: break
            new = 0
            for b in got:
                k = tu(b["time"])
                if k not in allb: allb[k] = b; new += 1
            if not new: break
            served += 1; frm = min(allb)
        return [dict(t=k, o=v["openPrice"], h=v["highPrice"], l=v["lowPrice"], c=v["closePrice"], s=v.get("spread")) for k, v in sorted(allb.items())], served

    assert api("CheckConnect") is True, "CheckConnect is not true"
    assert (api("AccountSummary") or {}).get("synced") is True, "account not synced"   # only this field is read
    names = api("SymbolList"); sym = a.symbol.upper(); bsym = sym + "m"
    assert isinstance(names, list) and bsym in names, f"{bsym} not in SymbolList"
    now = int(time.time()); p = api("SymbolParams", symbol=bsym); q = api("GetQuote", symbol=bsym)
    C = {}; pages = {}
    for tf in ("M15", "H1", "H4", "D1"):
        C[tf], pages[tf] = candles(bsym, tf, PAGES[tf], [2000, 1000, 500] if tf == "D1" else [1001, 401], now)
        assert C[tf], f"no {tf} candles"
    refs = []
    for s, name, rel in refset(sym):
        b = s + "m"
        if b not in names: refs.append(dict(sym=b, name=name, rel=rel, missing=True)); continue
        d = {tf: candles(b, tf, 1, [500] if tf == "D1" else [1001], now)[0] for tf in ("H1", "H4", "D1")}
        refs.append(dict(sym=b, name=name, rel=rel, base=s, **d) if all(d.values()) else dict(sym=b, name=name, rel=rel, missing=True))
    for ys, name, rel in (("%5EVIX", "VIX", "measured"), ("%5ETNX", "US 10-year yield", "inverse" if sym in ("XAUUSD", "XAGUSD") else "measured")):
        try:
            r = subprocess.run(["curl", "-sS", "-m", "30", "-A", "Mozilla/5.0", f"https://query1.finance.yahoo.com/v8/finance/chart/{ys}?interval=1d&range=1y"], capture_output=True, text=True)
            ch = json.loads(r.stdout)["chart"]; assert ch.get("error") is None
            x = ch["result"][0]; qq = x["indicators"]["quote"][0]; m = x["meta"]
            bars = [dict(t=t, o=o, h=h, l=l, c=c) for t, o, h, l, c in zip(x["timestamp"], qq["open"], qq["high"], qq["low"], qq["close"]) if None not in (o, h, l, c)]
            refs.append(dict(sym=m["symbol"], name=name, rel=rel, yahoo=True, D1=bars[:-1], last=m["regularMarketPrice"], qt=m["regularMarketTime"]))
        except Exception:
            refs.append(dict(sym=ys, name=name, rel=rel, yahoo=True, missing=True))
    si, sg = p["symbolInfo"], p["symbolGroup"]
    meta = dict(version=VERSION, symbol=sym, bsym=bsym, pull_unix=now, pages=pages, quote=dict(bid=q["bid"], ask=q["ask"], time=q["time"]),
                spec=dict(digits=si["digits"], point=si["points"], tickSize=si["tickSize"], tickValue=si["tickValue"], contractSize=si["contractSize"],
                          minVolume=sg["minVolume"] / 10000, volumeStep=sg["volumeStep"] / 10000), feed="Exness MT5 (MT5Real30)")
    json.dump(meta, open(os.path.join(a.out, "meta.json"), "w")); json.dump(C, open(os.path.join(a.out, "candles.json"), "w")); json.dump(refs, open(os.path.join(a.out, "refs.json"), "w"))
    print("fetched", bsym, {k: len(v) for k, v in C.items()}, "pages", pages, "| refs", [(r["sym"], "missing" if r.get("missing") else "ok") for r in refs])
    print("newest bars (UTC):", {k: utc(v[-1]["t"]).strftime("%d %b %H:%M") for k, v in C.items()}, "| quote time", q["time"])


# ============================================================ SHARED RULES
def is_sh(b, i): return b[i]["h"] > max(b[i-2]["h"], b[i-1]["h"], b[i+1]["h"], b[i+2]["h"])
def is_sl(b, i): return b[i]["l"] < min(b[i-2]["l"], b[i-1]["l"], b[i+1]["l"], b[i+2]["l"])


def structure(b):
    """Close-based BOS / CHoCH walk. Returns (trend after each bar, events)."""
    n = len(b); trend = None; sh = None; sl = None; tr = [None] * n; ev = []
    for j in range(n):
        c = b[j]["c"]
        if sh is not None and c > sh:
            ev.append(dict(j=j, type="CHoCH" if trend == "bear" else "BOS", dir="bull", level=sh, t=b[j]["t"], e=b[j]["e"])); trend = "bull"; sh = None
        elif sl is not None and c < sl:
            ev.append(dict(j=j, type="CHoCH" if trend == "bull" else "BOS", dir="bear", level=sl, t=b[j]["t"], e=b[j]["e"])); trend = "bear"; sl = None
        i = j - 2
        if i >= 2:
            if is_sh(b, i): sh = b[i]["h"]
            if is_sl(b, i): sl = b[i]["l"]
        tr[j] = trend
    return tr, ev


def atr14(b):
    n = len(b); a = [None] * n; tr = [0.0] * n
    for i in range(n):
        tr[i] = b[i]["h"] - b[i]["l"] if i == 0 else max(b[i]["h"] - b[i]["l"], abs(b[i]["h"] - b[i-1]["c"]), abs(b[i]["l"] - b[i-1]["c"]))
    if n >= 14:
        a[13] = sum(tr[:14]) / 14
        for i in range(14, n): a[i] = (a[i-1] * 13 + tr[i]) / 14
    return a


def merge_d1(src):
    o = []; i = 0; n = 0
    while i < len(src):
        b = src[i]
        if utc(b["t"]).weekday() == 6:
            if i + 1 < len(src) and src[i+1]["t"] - b["t"] == 86400:
                m = src[i+1]; o.append(dict(t=m["t"], e=m["e"], o=b["o"], h=max(b["h"], m["h"]), l=min(b["l"], m["l"]), c=m["c"])); n += 1; i += 2; continue
            i += 1; continue
        o.append(b); i += 1
    return o, n


def merge_h4(src):
    o = []; carry = None; no = nc = 0
    for b in src:
        u = utc(b["t"])
        if u.weekday() == 6: carry = b; continue
        if carry is not None:
            b = dict(b, o=carry["o"], h=max(b["h"], carry["h"]), l=min(b["l"], carry["l"])); carry = None; no += 1
        if u.weekday() == 4 and u.hour == 20 and o and dt.datetime(u.year, u.month, u.day, 17, tzinfo=NY).astimezone(UTC).hour <= 21:
            p = o[-1]; o[-1] = dict(p, h=max(p["h"], b["h"]), l=min(p["l"], b["l"]), c=b["c"], e=b["e"]); nc += 1; continue
        o.append(b)
    return o, no, nc


def roll(d1, kind):
    """Weekly (Monday 00:00 UTC) or calendar-month bars built from the merged D1 bars."""
    o = {}
    for b in d1:
        u = utc(b["t"]).date()
        if kind == "W1":
            k = u - dt.timedelta(days=u.weekday()); st = dt.datetime(k.year, k.month, k.day, tzinfo=UTC); en = st + dt.timedelta(days=7)
        else:
            st = dt.datetime(u.year, u.month, 1, tzinfo=UTC); en = dt.datetime(u.year + u.month // 12, u.month % 12 + 1, 1, tzinfo=UTC)
        t = int(st.timestamp())
        if t not in o: o[t] = dict(t=t, e=int(en.timestamp()), o=b["o"], h=b["h"], l=b["l"], c=b["c"])
        else: x = o[t]; x["h"] = max(x["h"], b["h"]); x["l"] = min(x["l"], b["l"]); x["c"] = b["c"]
    return [o[k] for k in sorted(o)]


def pd_arrays(b, ev, tf, n=60):
    """Unfilled FVGs and unbroken order blocks on a higher timeframe, as of the last bar of b.
    OB = the last opposite-close candle within 10 bars before a BOS / CHoCH bar; broken by a later close beyond its far side."""
    out = []; N = len(b)
    for i in range(max(0, N - n), N - 2):
        a, c3 = b[i], b[i+2]
        if c3["l"] > a["h"] and not any(x["l"] <= a["h"] for x in b[i+3:]): out.append(dict(tf=tf, kind="FVG", dir="bull", lo=a["h"], hi=c3["l"], t=b[i+1]["t"]))
        if c3["h"] < a["l"] and not any(x["h"] >= a["l"] for x in b[i+3:]): out.append(dict(tf=tf, kind="FVG", dir="bear", lo=c3["h"], hi=a["l"], t=b[i+1]["t"]))
    seen = set()
    for e in ev:
        if e["j"] < N - n: continue
        bull = e["dir"] == "bull"
        k = next((i for i in range(e["j"] - 1, max(-1, e["j"] - 11), -1) if (b[i]["c"] < b[i]["o"] if bull else b[i]["c"] > b[i]["o"])), None)
        if k is None or k in seen: continue
        seen.add(k); x = b[k]
        if any((y["c"] < x["l"]) if bull else (y["c"] > x["h"]) for y in b[k+1:]): continue
        out.append(dict(tf=tf, kind="OB", dir=e["dir"], lo=x["l"], hi=x["h"], t=x["t"]))
    return out


def session(t):
    h = dt.datetime.fromtimestamp(t, NY).hour
    return "Asia" if h >= 20 else "London" if 2 <= h < 5 else "NY AM" if 7 <= h < 10 else "London close" if 10 <= h < 12 else "Off-hours"


class Engine:
    def __init__(s, C, now, sym):
        s.now = now; s.sym = sym; s.stubs = sym not in CRYPTO
        allb = {tf: [dict(b, e=b["t"] + LEN[tf]) for b in C[tf]] for tf in LEN}
        if s.stubs:
            s.D1_ALL, s.m_d1 = merge_d1(allb["D1"]); h4, s.m_h4o, s.m_h4c = merge_h4(allb["H4"])
        else:
            s.D1_ALL, s.m_d1 = allb["D1"], 0; h4, s.m_h4o, s.m_h4c = allb["H4"], 0, 0
        s.W1_ALL, s.MN_ALL = roll(s.D1_ALL, "W1"), roll(s.D1_ALL, "MN")
        s.w1_t = [b["t"] for b in s.W1_ALL]; s.mn_t = [b["t"] for b in s.MN_ALL]
        raw = {"M15": allb["M15"], "H1": allb["H1"], "H4": h4, "D1": s.D1_ALL, "W1": s.W1_ALL, "MN": s.MN_ALL}
        s.comp = {k: [b for b in v if b["e"] <= now] for k, v in raw.items()}
        s.dropped = {k: len(raw[k]) - len(s.comp[k]) for k in raw}
        assert all(b["e"] <= now for v in s.comp.values() for b in v)          # completed bars only
        s.ends = {k: [b["e"] for b in v] for k, v in s.comp.items()}
        s.d1_t = [b["t"] for b in s.D1_ALL]
        aw = {}
        for b in s.comp["M15"]:
            lt = dt.datetime.fromtimestamp(b["t"], NY)
            if lt.hour >= 20:
                k = lt.date(); x = aw.setdefault(k, dict(h=b["h"], l=b["l"], n=0)); x["h"] = max(x["h"], b["h"]); x["l"] = min(x["l"], b["l"]); x["n"] += 1
        s.asia = []
        for k, x in sorted(aw.items()):
            st = dt.datetime(k.year, k.month, k.day, 20, tzinfo=NY); en = dt.datetime(k.year, k.month, k.day, tzinfo=NY) + dt.timedelta(days=1)
            if x["n"] >= 12: s.asia.append(dict(x, start=int(st.timestamp()), end=int(en.astimezone(UTC).timestamp())))
        s.asia_e = [x["end"] for x in s.asia]
        s.atr_h1 = atr14(s.comp["H1"])
        _, s.m15_ev = structure(s.comp["M15"])          # one walk of all M15 history: the MSS and the setup entry use the same events
        s.m15_ev_e = [e["e"] for e in s.m15_ev]
        sp = [b["s"] for b in s.comp["H1"][-400:] if b.get("s") is not None]
        s.sp_pts = statistics.median(sp) if sp else 0

    def prevday(s, t):
        u = utc(t); d = u.date()
        if s.stubs and u.weekday() == 6: d += dt.timedelta(days=1)
        ds = int(dt.datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp()); i = bisect.bisect_left(s.d1_t, ds)
        if i == 0: return None
        p = s.D1_ALL[i-1]; return dict(h=p["h"], l=p["l"], t=p["t"], e=p["e"], day=ds)

    def prevper(s, t, kind):
        """Previous completed week (W1) or month (MN) for the UTC day a bar belongs to."""
        u = utc(t); d = u.date()
        if s.stubs and u.weekday() == 6: d += dt.timedelta(days=1)
        if kind == "W1": d -= dt.timedelta(days=d.weekday()); arr, ts = s.W1_ALL, s.w1_t
        else: d = d.replace(day=1); arr, ts = s.MN_ALL, s.mn_t
        ds = int(dt.datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp()); i = bisect.bisect_left(ts, ds)
        if i == 0: return None
        p = arr[i-1]; return dict(h=p["h"], l=p["l"], t=p["t"], e=p["e"], start=ds)

    def asia_at(s, t):
        i = bisect.bisect_right(s.asia_e, t) - 1
        return s.asia[i] if i >= 0 else None

    def levels_for(s, h, k):
        """Sweep levels for H1 bar k of slice h: (kind, side, level)."""
        b = h[k]; lv = []
        lo = next((h[i]["l"] for i in range(min(k - 3, len(h) - 3), 1, -1) if is_sl(h, i)), None)
        hi = next((h[i]["h"] for i in range(min(k - 3, len(h) - 3), 1, -1) if is_sh(h, i)), None)
        p = s.prevday(b["t"]); a = s.asia_at(b["t"]); pw = s.prevper(b["t"], "W1"); pm = s.prevper(b["t"], "MN")
        if pm: lv += [("PM", "SSL", pm["l"]), ("PM", "BSL", pm["h"])]
        if pw: lv += [("PW", "SSL", pw["l"]), ("PW", "BSL", pw["h"])]
        if p: lv += [("PD", "SSL", p["l"]), ("PD", "BSL", p["h"])]
        if a: lv += [("ASIA", "SSL", a["l"]), ("ASIA", "BSL", a["h"])]
        if lo is not None: lv.append(("SWING", "SSL", lo))
        if hi is not None: lv.append(("SWING", "BSL", hi))
        return lv

    # ------------------------------------------------ bias engine (live and historical use the same code)
    def bias(s, t, detail=False):
        w = {tf: s.comp[tf][max(0, bisect.bisect_right(s.ends[tf], t) - 400):bisect.bisect_right(s.ends[tf], t)] for tf in s.comp}
        S = {}
        for tf in ("MN", "W1", "D1", "H4", "H1", "M15"):
            x = w[tf][-WIN[tf]:]; tr, ev = structure(x)
            S[tf] = dict(trend=tr[-1] if tr else None, ev=ev, n=len(x), bos=next((e for e in reversed(ev) if e["type"] == "BOS"), None), choch=next((e for e in reversed(ev) if e["type"] == "CHoCH"), None))
        h4w = w["H4"][-150:]; ch = S["H4"]["choch"]
        if ch is None or len(h4w) - 1 - ch["j"] < 20: rb = w["H4"][-60:]; basis = "last 60 H4 bars"
        else: rb = h4w[ch["j"]:]; basis = "H4 bars since the last H4 CHoCH (" + wat(ch["e"]) + " WAT)"
        RH = max(b["h"] for b in rb); RL = min(b["l"] for b in rb)
        pos = 50.0 if RH == RL else (w["H4"][-1]["c"] - RL) / (RH - RL) * 100
        loc = "premium" if pos > 62 else "discount" if pos < 38 else "equilibrium"
        h = w["H1"]; n = len(h); sw = []
        for k in range(max(5, n - 24), n):
            b = h[k]
            for kind, side, L in s.levels_for(h, k):
                if side == "SSL" and b["l"] < L and b["c"] > L: void = next((x for x in h[k+1:] if x["c"] < L), None)
                elif side == "BSL" and b["h"] > L and b["c"] < L: void = next((x for x in h[k+1:] if x["c"] > L), None)
                else: continue
                sw.append(dict(k=k, kind=kind, side=side, level=L, close_t=b["e"], bl=b["l"], bh=b["h"], valid=void is None, void_t=void["e"] if void else None))
        key = lambda x: (-x["k"], PRI[x["kind"]])
        valid = sorted([x for x in sw if x["valid"]], key=key); voids = sorted([x for x in sw if not x["valid"]], key=key)
        sweep = valid[0] if valid else None
        d = S["D1"]["trend"] or S["H4"]["trend"] or S["W1"]["trend"]; src = "D1" if S["D1"]["trend"] else "H4" if S["H4"]["trend"] else "W1" if S["W1"]["trend"] else None
        price = h[-1]["c"]; fv = []
        for i in range(max(0, n - 40), n - 2):
            a, c3 = h[i], h[i+2]
            if c3["l"] > a["h"] and not any(x["l"] <= a["h"] for x in h[i+3:]): fv.append(dict(dir="bull", lo=a["h"], hi=c3["l"], t=h[i+1]["t"]))
            if c3["h"] < a["l"] and not any(x["h"] >= a["l"] for x in h[i+3:]): fv.append(dict(dir="bear", lo=c3["h"], hi=a["l"], t=h[i+1]["t"]))
        poi = None
        if d == "bull":
            c = [f for f in fv if f["dir"] == "bull" and f["hi"] <= price]; poi = max(c, key=lambda f: f["hi"]) if c else None
        elif d == "bear":
            c = [f for f in fv if f["dir"] == "bear" and f["lo"] >= price]; poi = min(c, key=lambda f: f["lo"]) if c else None
        arr = []
        for tf in ("D1", "H4"): arr += pd_arrays(w[tf][-WIN[tf]:], S[tf]["ev"], tf)
        hpoi = None
        if d == "bull":
            c = [x for x in arr if x["dir"] == "bull" and x["lo"] <= price]; hpoi = max(c, key=lambda x: min(x["hi"], price)) if c else None
        elif d == "bear":
            c = [x for x in arr if x["dir"] == "bear" and x["hi"] >= price]; hpoi = min(c, key=lambda x: max(x["lo"], price)) if c else None
        pdx = s.prevday(t); pwx = s.prevper(t, "W1"); pmx = s.prevper(t, "MN"); ax = s.asia_at(t)
        def draw_list(dd):
            """Liquidity and opposing HTF arrays beyond price in direction dd, nearest first."""
            if dd not in ("bull", "bear"): return []
            up = dd == "bull"; k = 0 if up else 1; c = []
            for nm, x in (("PD", pdx), ("PW", pwx), ("PM", pmx)):
                if x: c.append((nm + ("H" if up else "L"), (x["h"], x["l"])[k]))
            if ax: c.append(("Asia " + ("high" if up else "low"), (ax["h"], ax["l"])[k]))
            c.append(("Range " + ("high" if up else "low"), RH if up else RL))
            for x in arr:
                if x["dir"] != dd: c.append((x["tf"] + " " + ("bearish" if up else "bullish") + " " + x["kind"], x["lo"] if up else x["hi"]))
            c = sorted([v for v in c if (v[1] - price) * (1 if up else -1) > 0], key=lambda v: abs(v[1] - price)); o = []
            for nm, L in c:
                m = next((y for y in o if abs(y["level"] - L) < 1e-9), None)
                if m: m["name"] += " / " + nm
                else: o.append(dict(name=nm, level=L))
            return o[:6]
        draws = draw_list(d)
        cs = {"bull": "SSL", "bear": "BSL"}.get(d); ss = "none" if not sweep else ("correct" if sweep["side"] == cs else "opposite"); mss = None
        hit = None
        if ss == "correct": hit = next((x for x in arr if x["dir"] == d and sweep["bl"] <= x["hi"] and sweep["bh"] >= x["lo"]), None)
        if ss == "correct":
            evm = s.m15_ev[bisect.bisect_right(s.m15_ev_e, max(sweep["close_t"], t - 40 * 900)):bisect.bisect_right(s.m15_ev_e, t)]
            mss = next((e for e in reversed(evm) if e["type"] == "CHoCH" and e["dir"] == d), None)
        lines = []; sc = 50; nmz = {"bull": "bullish", "bear": "bearish", None: "none"}
        def add(p, m, txt):
            nonlocal sc; sc += p; lines.append(dict(pts=p, mark=m, txt=txt))
        caps = []
        if d:
            for tf, a_, g_, n_ in (("W1", 6, -6, 0), ("D1", 18, -15, -10), ("H4", 12, -10, -10), ("H1", 8, -5, -5)):
                tr = S[tf]["trend"]
                if tr is None: add(n_, "~", f"{tf} structure: no trend")
                elif tr == d: add(a_, "+", f"{tf} structure {nmz[tr]} — aligned")
                else: add(g_, "x", f"{tf} structure {nmz[tr]} — against the direction")
            right = "discount" if d == "bull" else "premium"
            if loc == right: add(15, "+", f"Location: {loc} ({pos:.0f}% of range) — correct side")
            elif loc == "equilibrium": add(-5, "~", f"Location: equilibrium ({pos:.0f}% of range)")
            else: add(-15, "x", f"Location: {loc} ({pos:.0f}% of range) — wrong side")
            if ss == "correct": add(10, "+", f"Sweep: {sweep['side']} of {sweep['kind']} level {sweep['level']:.2f}, bar closed {wat(sweep['close_t'])} WAT")
            elif ss == "none": add(-5, "~", "Sweep: no valid sweep in the last 24 H1 bars")
            else: add(-10, "x", f"Sweep: {sweep['side']} of {sweep['kind']} level {sweep['level']:.2f} — opposite side, bar closed {wat(sweep['close_t'])} WAT")
            if mss: add(10, "+", f"15m MSS confirmed at {mss['level']:.2f}, bar closed {wat(mss['e'])} WAT")
            else: add(-3, "x", "15m MSS not confirmed")
            if poi: add(5, "+", f"POI: H1 {nmz[poi['dir']]} FVG {poi['lo']:.2f} – {poi['hi']:.2f}")
            else: add(-5, "~", "POI: no unfilled H1 FVG in the bias direction on the entry side")
            if hit: add(5, "+", f"HTF PD array: the raid bar traded into a {hit['tf']} {nmz[hit['dir']]} {hit['kind']} {hit['lo']:.2f} – {hit['hi']:.2f}")
            elif ss == "correct": add(0, "~", "HTF PD array: the raid was not inside a D1 / H4 array in the bias direction")
            else: add(0, "~", "HTF PD array: no correct-side raid to test")
            if ss != "correct": caps.append((55, "no raid yet"))
            if loc == "equilibrium": caps.append((59, "price at equilibrium"))
            if ss == "correct" and not mss: caps.append((74, "raid seen, 15m MSS missing"))
            if S["H4"]["trend"] and S["H4"]["trend"] != d: caps.append((74, "H4 against"))
            if loc == ("premium" if d == "bull" else "discount"): caps.append((74, "wrong side of range"))
            if S["W1"]["trend"] != d: caps.append((74, "W1 not with the direction"))
            if ss == "correct" and not hit: caps.append((74, "raid not inside a D1 / H4 array"))
        else:
            caps.append((50, "no HTF structure"))
        conf = max(5, min(95, sc)); applied = [c for c in caps if c[0] < conf]; conf = min([conf] + [c[0] for c in caps])
        grade = "A+" if conf >= 85 else "A" if conf >= 75 else "B" if conf >= 60 else "C" if conf >= 45 else "D"
        out = dict(dir=d, conf=conf, grade=grade, loc=loc, h4=S["H4"]["trend"], w1=S["W1"]["trend"], zone_ok=bool(d) and loc == ("discount" if d == "bull" else "premium"),
                   arr=[(x["dir"], x["lo"], x["hi"]) for x in arr], draw_lv=[x["level"] for x in draws])
        if not detail: return out
        verdict = "NEUTRAL — NO HTF STRUCTURE" if not d else "STAND ASIDE" if conf < 45 else ("LONG BIAS" if d == "bull" else "SHORT BIAS")
        caption = "setup complete: raid in a D1 / H4 array + 15m MSS, W1 agrees, right zone, H4 not against" if conf >= 75 else "raid seen or partly aligned — setup not complete" if conf >= 60 else "no setup: wait for a raid and a 15m MSS" if conf >= 45 else "structure not aligned"
        ev2 = lambda e: e and dict(dir=nmz[e["dir"]], level=e["level"], t=wat(e["e"]))
        swf = lambda x: dict(side=x["side"], kind=x["kind"], level=x["level"], t=wat(x["close_t"]), void_t=x["void_t"] and wat(x["void_t"]))
        out.update(direction=nmz[d], dir_src=src, verdict=verdict, caption=caption, raw_score=sc, lines=lines,
                   caps=[dict(cap=c[0], why=c[1]) for c in caps], caps_applied=[dict(cap=c[0], why=c[1]) for c in applied],
                   st={tf: dict(trend=nmz[v["trend"]], n=v["n"], bos=ev2(v["bos"]), choch=ev2(v["choch"])) for tf, v in S.items()},
                   range=dict(hi=RH, lo=RL, pos=pos, loc=loc, basis=basis), price=price,
                   sweep=sweep and dict(swf(sweep), state=ss), all_valid=[swf(x) for x in valid[:6]], voids=[swf(x) for x in voids[:4]],
                   mss=mss and dict(level=mss["level"], t=wat(mss["e"])), poi=poi and dict(dir=nmz[poi["dir"]], lo=poi["lo"], hi=poi["hi"]),
                   fvg_ctx=[dict(dir=nmz[f["dir"]], lo=f["lo"], hi=f["hi"]) for f in fv if f is not poi],
                   htf_arrays=[dict(tf=x["tf"], kind=x["kind"], dir=nmz[x["dir"]], lo=x["lo"], hi=x["hi"], t=wat(x["t"], "%d %b %Y" if x["tf"] == "D1" else "%d %b %H:%M")) for x in arr],
                   htf_poi=hpoi and dict(tf=hpoi["tf"], kind=hpoi["kind"], dir=nmz[hpoi["dir"]], lo=hpoi["lo"], hi=hpoi["hi"], inside=hpoi["lo"] <= price <= hpoi["hi"]),
                   htf_hit=hit and dict(tf=hit["tf"], kind=hit["kind"], lo=hit["lo"], hi=hit["hi"]),
                   draws=draws, draws_other=draw_list({"bull": "bear", "bear": "bull"}.get(d)),
                   pw=pwx and dict(h=pwx["h"], l=pwx["l"], src=wat(pwx["t"], "%d %b %Y")), pm=pmx and dict(h=pmx["h"], l=pmx["l"], src=wat(pmx["t"], "%b %Y")))
        return out

    # ------------------------------------------------ the plan setup: H1 raid + 15m CHoCH, 2R
    def setup_signals(s):
        H1, M15 = s.comp["H1"], s.comp["M15"]; raids = []
        for k in range(30, len(H1)):
            b = H1[k]; best = {}
            for kind, side, L in s.levels_for(H1, k):
                if (side == "SSL" and b["l"] < L and b["c"] > L) or (side == "BSL" and b["h"] > L and b["c"] < L):
                    if side not in best or PRI[kind] < PRI[best[side][0]]: best[side] = (kind, L)
            for side, (kind, L) in best.items(): raids.append(dict(k=k, side=side, kind=kind, level=L, t=b["t"], close_t=b["e"], used=False))
        rt = [r["close_t"] for r in raids]; ev = s.m15_ev; m15t = [b["t"] for b in M15]; sig = {}
        for e in ev:
            if e["type"] != "CHoCH": continue
            side = "SSL" if e["dir"] == "bull" else "BSL"; sg = 1 if e["dir"] == "bull" else -1
            i = bisect.bisect_left(rt, e["e"]) - 1                       # raid bar closed BEFORE the CHoCH bar closed
            while i >= 0 and raids[i]["close_t"] >= e["e"] - CHOCH_BARS * 900:
                r = raids[i]; i -= 1
                if r["side"] != side or r["used"]: continue
                later = H1[r["k"] + 1:bisect.bisect_right(s.ends["H1"], e["e"])]
                if any((x["c"] < r["level"]) if side == "SSL" else (x["c"] > r["level"]) for x in later): continue     # raid void
                a = s.atr_h1[r["k"]]
                if a is None: break
                seg = M15[bisect.bisect_left(m15t, r["t"]):e["j"] + 1]
                ext = min(x["l"] for x in seg) if sg == 1 else max(x["h"] for x in seg)
                entry = M15[e["j"]]["c"]; stop = ext - sg * 0.15 * a; risk = (entry - stop) * sg
                if risk <= 0: break
                r["used"] = True
                rb = H1[r["k"]]
                sig[e["j"]] = dict(side=sg, entry=entry, stop=stop, tgt=entry + sg * 2 * risk, risk=risk, rr=2.0, kind=r["kind"], level=r["level"], rl=rb["l"], rh=rb["h"])
                break
        return sig

    def take(s, b, sig, pred, spread):
        posn = None; out = []
        for j in range(len(b)):
            x = b[j]
            if posn and j > posn["j"]:
                sd = posn["side"]; R = None
                if (sd == 1 and x["l"] <= posn["stop"]) or (sd == -1 and x["h"] >= posn["stop"]): R = -1.0     # both hit = loss
                elif (sd == 1 and x["h"] >= posn["tgt"]) or (sd == -1 and x["l"] <= posn["tgt"]): R = posn["rr"]
                if R is not None: out.append(dict(posn, R=R - spread / posn["risk"], win=R > 0)); posn = None
            if posn is None and j in sig:
                for g in (sig[j] if isinstance(sig[j], list) else [sig[j]]):
                    if pred(g, x): posn = dict(g, j=j, t=x["t"], et=x["e"], ses=session(x["t"])); break
        if posn:
            R = (b[-1]["c"] - posn["entry"]) * posn["side"] / posn["risk"]; out.append(dict(posn, R=R - spread / posn["risk"], win=R > 0, open=True))
        return out

    # ------------------------------------------------ reference models (H1, 2R)
    def ref_signals(s):
        b = s.comp["H1"]; A = s.atr_h1; M = ["Money Candle C3", "PDL / PDH sweep reversal", "Turtle Soup"]; sig = {m: {} for m in M}
        last_sl = last_sh = None; ts_l = ts_s = pd_l = pd_s = None
        def emit(m, j, side, stop):
            if j < 40 or A[j] is None: return
            e = b[j]["c"]; stop = stop - side * 0.15 * A[j]; risk = (e - stop) * side
            if risk > 0: sig[m].setdefault(j, []).append(dict(side=side, entry=e, stop=stop, tgt=e + side * 2 * risk, risk=risk, rr=2.0))
        for j in range(len(b)):
            x = b[j]; o, h, l, c = x["o"], x["h"], x["l"], x["c"]
            if ts_l:
                if c > ts_l["x"] and j <= ts_l["j"] + 36: emit(M[2], j, 1, ts_l["level"]); ts_l = None
                elif c < ts_l["level"] or j >= ts_l["j"] + 36: ts_l = None
                else: ts_l["x"] = max(ts_l["x"], h)
            if ts_s:
                if c < ts_s["x"] and j <= ts_s["j"] + 36: emit(M[2], j, -1, ts_s["level"]); ts_s = None
                elif c > ts_s["level"] or j >= ts_s["j"] + 36: ts_s = None
                else: ts_s["x"] = min(ts_s["x"], l)
            if last_sl is not None and l < last_sl and c > last_sl: ts_l = dict(level=last_sl, j=j, x=h)
            if last_sh is not None and h > last_sh and c < last_sh: ts_s = dict(level=last_sh, j=j, x=l)
            p = s.prevday(x["t"])
            if pd_l:
                if p is None or p["day"] != pd_l["day"]: pd_l = None
                elif c > pd_l["x"] and j <= pd_l["j"] + 24: emit(M[1], j, 1, pd_l["ext"]); pd_l = None
                elif c < pd_l["level"] or j >= pd_l["j"] + 24: pd_l = None
                else: pd_l["x"] = max(pd_l["x"], h)
            if pd_s:
                if p is None or p["day"] != pd_s["day"]: pd_s = None
                elif c < pd_s["x"] and j <= pd_s["j"] + 24: emit(M[1], j, -1, pd_s["ext"]); pd_s = None
                elif c > pd_s["level"] or j >= pd_s["j"] + 24: pd_s = None
                else: pd_s["x"] = min(pd_s["x"], l)
            if p:
                if l < p["l"] and c > p["l"]: pd_l = dict(level=p["l"], ext=l, j=j, x=h, day=p["day"])
                if h > p["h"] and c < p["h"]: pd_s = dict(level=p["h"], ext=h, j=j, x=l, day=p["day"])
            if j >= 7:
                c1, c2 = b[j-2], b[j-1]
                if c1["c"] < c1["o"] and c2["l"] < min(q["l"] for q in b[j-7:j-2]) and c > c2["h"] and c > o: emit(M[0], j, 1, c2["l"])
                if c1["c"] > c1["o"] and c2["h"] > max(q["h"] for q in b[j-7:j-2]) and c < c2["l"] and c < o: emit(M[0], j, -1, c2["h"])
            i = j - 2
            if i >= 2:
                if is_sh(b, i): last_sh = b[i]["h"]
                if is_sl(b, i): last_sl = b[i]["l"]
        return M, sig


def stats(tr, split_t):
    if not tr: return None
    R = [t["R"] for t in tr]; n = len(R); pos = sum(r for r in R if r > 0); neg = -sum(r for r in R if r < 0); cum = pk = dd = 0
    for r in R: cum += r; pk = max(pk, cum); dd = max(dd, pk - cum)
    mu = sum(R) / n; sd = (sum((r - mu) ** 2 for r in R) / (n - 1)) ** .5 if n > 1 else 0
    ho = [t["R"] for t in tr if t["et"] >= split_t]; L = [t["R"] for t in tr if t["side"] == 1]; S = [t["R"] for t in tr if t["side"] == -1]
    rnd = lambda v: round(v, 3)
    return dict(n=n, win=rnd(100 * sum(t["win"] for t in tr) / n), be=rnd(100 / (1 + sum(t["rr"] for t in tr) / n)), avg=rnd(mu), pf=rnd(pos / neg) if neg else None,
                dd=rnd(dd), tot=rnd(sum(R)), t=rnd(mu / (sd / math.sqrt(n))) if sd and n >= 5 else None, ho_n=len(ho), ho_avg=rnd(sum(ho) / len(ho)) if ho else None,
                ln=len(L), lR=rnd(sum(L)), sn=len(S), sR=rnd(sum(S)), first=wat(tr[0]["et"], "%d %b %Y"), last=wat(tr[-1]["et"], "%d %b %Y"))


def model_grade(s):
    if not s or s["n"] < 10: return "—"
    pf = s["pf"] if s["pf"] is not None else 99; ho = s["ho_avg"] if s["ho_avg"] is not None else -1
    if s["n"] >= 30 and pf >= 1.5 and (s["t"] or 0) >= 2 and s["ho_n"] >= 8 and ho > 0: return "A"
    if s["n"] >= 20 and pf >= 1.2 and s["ho_n"] >= 4 and ho > 0: return "B"
    return "C"


# ============================================================ COMPUTE
def cmd_compute(a):
    meta = json.load(open(os.path.join(a.out, "meta.json"))); C = json.load(open(os.path.join(a.out, "candles.json"))); refs = json.load(open(os.path.join(a.out, "refs.json")))
    now = meta["pull_unix"]; sym = meta["symbol"]; E = Engine(C, now, sym); comp = E.comp; H1, M15 = comp["H1"], comp["M15"]
    spread = E.sp_pts * meta["spec"]["point"]
    B = E.bias(now, detail=True)
    q = meta["quote"]; qt = int(dt.datetime.fromisoformat(q["time"].replace("Z", "+00:00")).timestamp())
    sw = B["sweep"]
    B["live_void_risk"] = bool(sw and ((sw["side"] == "SSL" and q["bid"] < sw["level"]) or (sw["side"] == "BSL" and q["ask"] > sw["level"])))
    pd_now = E.prevday(now); la = E.asia[-1] if E.asia else None
    nyn = dt.datetime.fromtimestamp(now, NY); st = nyn.replace(hour=17, minute=0, second=0, microsecond=0)
    if nyn < st: st -= dt.timedelta(days=1)
    nyday = None
    for _ in range(6):
        ps = st - dt.timedelta(days=1); ps = dt.datetime(ps.year, ps.month, ps.day, 17, tzinfo=NY)
        seg = [b for b in H1[-200:] if ps.timestamp() <= b["t"] < st.timestamp()]
        if seg: nyday = dict(h=max(b["h"] for b in seg), l=min(b["l"] for b in seg)); break
        st = ps
    # ---- plan setup backtest (M15 execution)
    sig = E.setup_signals(); cache = {}
    def bi(j):
        if j not in cache: cache[j] = E.bias(M15[j]["e"])
        return cache[j]
    start = M15[0]["e"] + 800 * 900
    ok = lambda g, x: x["e"] >= start
    jt = {M15[j]["t"]: j for j in sig}
    def tg(g, x):
        b = bi(jt[x["t"]]); dn = "bull" if g["side"] == 1 else "bear"
        return dict(al=b["dir"] == dn, w1=b["w1"] == dn, htf=any(a_[0] == dn and g["rl"] <= a_[2] and g["rh"] >= a_[1] for a_ in b["arr"]))
    aligned = lambda g, x: tg(g, x)["al"]
    plan = lambda t: t["al"] and t["w1"] and t["htf"]
    split = M15[int(len(M15) * 2 / 3)]["e"]
    main = E.take(M15, sig, lambda g, x: ok(g, x) and plan(tg(g, x)), spread)
    FIL = [("With the bias, no top-down filter (the v2.3 plan)", lambda t: t["al"]), ("With the bias + W1 agrees", lambda t: t["al"] and t["w1"]),
           ("With the bias + raid in a D1 / H4 array", lambda t: t["al"] and t["htf"]), ("THE PLAN: with the bias + W1 agrees + raid in a D1 / H4 array", plan),
           ("With the bias, neither W1 nor array", lambda t: t["al"] and not t["w1"] and not t["htf"])]
    agst = E.take(M15, sig, lambda g, x: ok(g, x) and not aligned(g, x), spread)
    for t in main:
        x = bi(t["j"]); t.update({k: x[k] for k in ("grade", "loc", "h4", "w1", "zone_ok", "dir")})
        dn = "bull" if t["side"] == 1 else "bear"
        t["htf"] = any(a_[0] == dn and t["rl"] <= a_[2] and t["rh"] >= a_[1] for a_ in x["arr"])
        nx = [L for L in x["draw_lv"] if (L - t["entry"]) * t["side"] > 0]
        t["draw"] = "none" if not nx else "far" if min(abs(L - t["entry"]) for L in nx) >= 2 * t["risk"] else "near"
    S = lambda tr: stats(tr, split)
    grp = lambda f, labs: [[lab, S([t for t in main if f(t) == key])] for key, lab in labs]
    slices = dict(
        session=[[x, S([t for t in main if t["ses"] == x])] for x in SES] + [["Killzones only (London + New York AM)", S([t for t in main if t["ses"] in KZ])]],
        kind=grp(lambda t: t["kind"], [("PM", "Raid of PMH / PML"), ("PW", "Raid of PWH / PWL"), ("PD", "Raid of PDH / PDL"), ("ASIA", "Raid of the Asia high / low"), ("SWING", "Raid of an H1 swing")]),
        draw=grp(lambda t: t["draw"], [("far", "First draw on liquidity at or beyond the 2R target"), ("near", "First draw on liquidity inside the 2R target"), ("none", "No draw found beyond the entry")]),
        zone=grp(lambda t: "ok" if t["zone_ok"] else "eq" if t["loc"] == "equilibrium" else "wrong", [("ok", "Entry in the correct zone (premium short / discount long)"), ("eq", "Entry at equilibrium"), ("wrong", "Entry on the wrong side of the range")]),
        h4=grp(lambda t: "none" if t["h4"] is None else "with" if t["h4"] == t["dir"] else "against", [("with", "H4 trend with the trade"), ("against", "H4 trend against the trade")]),
        grade=grp(lambda t: "A" if t["grade"].startswith("A") else t["grade"], [("A", "Bias grade A / A+ at entry"), ("B", "Bias grade B at entry"), ("C", "Bias grade C at entry"), ("D", "Bias grade D at entry")]),
        side=[["Longs", S([t for t in main if t["side"] == 1])], ["Shorts", S([t for t in main if t["side"] == -1])]])
    live = None                                    # the most recent setup signal, if it fired in the last 24 hours
    if sig:
        j = max(sig); g = sig[j]; b = M15[j]
        if now - b["e"] <= 24 * 3600:
            d = bi(j)["dir"]; st_ = "open"
            for x in M15[j+1:]:
                if (g["side"] == 1 and x["l"] <= g["stop"]) or (g["side"] == -1 and x["h"] >= g["stop"]): st_ = "stopped out"; break
                if (g["side"] == 1 and x["h"] >= g["tgt"]) or (g["side"] == -1 and x["l"] <= g["tgt"]): st_ = "target hit"; break
            lt = tg(g, b); lt["kz"] = session(b["t"]) in KZ
            live = dict(w1=lt["w1"], htf=lt["htf"], plan=plan(lt) and lt["kz"], side="short" if g["side"] == -1 else "long", entry=g["entry"], stop=g["stop"], tgt=g["tgt"], risk=g["risk"], kind=g["kind"], level=g["level"],
                        t=wat(b["e"]), ses=session(b["t"]), aligned=d is not None and ((g["side"] == 1) == (d == "bull")), status=st_, age_min=round((now - b["e"]) / 60))
    ms = S(main); mg = model_grade(ms)
    filters = [[lab, S(E.take(M15, sig, lambda g, x, f=f: ok(g, x) and f(tg(g, x)), spread))] for lab, f in FIL]
    setup = dict(filters=filters, main=ms, grade=mg, qualified=mg in ("A", "B"), against=S(agst), slices=slices, bars=len(M15), first=wat(start, "%d %b %Y"), last=wat(M15[-1]["e"], "%d %b %Y %H:%M"),
                 holdout=wat(split, "%d %b %Y"), signals=len(sig), spread=round(spread, 5))
    # ---- reference models (H1, 2R, H4 filter)
    M, rs = E.ref_signals(); htr, _ = structure(comp["H4"]); he = E.ends["H4"]
    def htf_ok(g, x):
        k = bisect.bisect_right(he, x["t"]) - 1; tr = htr[k] if k >= 0 else None
        return not ((g["side"] == 1 and tr == "bear") or (g["side"] == -1 and tr == "bull"))
    split1 = H1[int(len(H1) * 2 / 3)]["e"]; rows = []
    for m in M:
        on = E.take(H1, rs[m], htf_ok, spread); off = E.take(H1, rs[m], lambda g, x: True, spread); so = stats(on, split1)
        c = [(x, stats([t for t in on if t["ses"] == x], split1)) for x in SES]; c = sorted([x for x in c if x[1] and x[1]["n"] >= 20], key=lambda x: -x[1]["avg"])
        rows.append(dict(model=m, on=so, off=stats(off, split1), grade=model_grade(so), best=c and [c[0][0], c[0][1]["avg"], c[0][1]["n"]], worst=len(c) > 1 and [c[-1][0], c[-1][1]["avg"], c[-1][1]["n"]]))
    rows.sort(key=lambda r: -(r["on"]["tot"] if r["on"] else -1e9))
    ref = dict(rows=rows, bars=len(H1), first=wat(H1[0]["t"], "%d %b %Y"), last=wat(H1[-1]["e"], "%d %b %Y %H:%M"), holdout=wat(split1, "%d %b %Y"))
    # ---- intermarket
    gr = {H1[i]["t"]: math.log(H1[i]["c"] / H1[i-1]["c"]) for i in range(1, len(H1))}
    gd = {}
    for b in E.D1_ALL:
        if b["e"] <= now: gd[utc(b["t"]).date()] = b["c"]
    gk = sorted(gd); grd = {gk[i]: math.log(gd[gk[i]] / gd[gk[i-1]]) for i in range(1, len(gk))}
    def corr(x, y, n, minn):
        k = sorted(set(x) & set(y))[-n:]
        if len(k) < minn: return None
        xs = [x[i] for i in k]; ys = [y[i] for i in k]; mx = sum(xs) / len(xs); my = sum(ys) / len(ys)
        sx = sum((v - mx) ** 2 for v in xs) ** .5; sy = sum((v - my) ** 2 for v in ys) ** .5
        return sum((p - mx) * (q_ - my) for p, q_ in zip(xs, ys)) / (sx * sy) if sx and sy else None
    def last2(b):
        w = b[-60:]; lo = [w[i]["l"] for i in range(2, len(w) - 2) if is_sl(w, i)][-2:]; hi = [w[i]["h"] for i in range(2, len(w) - 2) if is_sh(w, i)][-2:]
        return (None if len(lo) < 2 else "lower low" if lo[1] < lo[0] else "higher low", None if len(hi) < 2 else "higher high" if hi[1] > hi[0] else "lower high")
    tname = lambda b: {"bull": "bullish", "bear": "bearish", None: "none"}[structure(b)[0][-1] if b else None]
    opp = {"bullish": "bearish", "bearish": "bullish"}; glo, ghi = last2(H1); irows = []; gdir = B["direction"]
    for r in refs:
        if r.get("missing"): irows.append(dict(name=r["name"], sym=r["sym"], missing=True)); continue
        if r.get("yahoo"):
            b = [dict(x, e=x["t"] + 86400) for x in r["D1"]]; rr = {utc(b[i]["t"]).date(): math.log(b[i]["c"] / b[i-1]["c"]) for i in range(1, len(b))}
            c = corr(grd, rr, 60, 30); d1 = tname(b[-120:]); row = dict(name=r["name"], sym=r["sym"], src="Yahoo Finance", t=wat(r["qt"], "%d %b %H:%M"), daily=True, last=r["last"], chg=(r["last"] / b[-1]["c"] - 1) * 100, d1=d1, h4="—", h1="—", corr=c, smt=None)
        else:
            stub = r["base"] not in CRYPTO; e = lambda tf: [dict(x, e=x["t"] + LEN[tf]) for x in r[tf] if x["t"] + LEN[tf] <= now]
            D1 = merge_d1(e("D1"))[0] if stub else e("D1"); H4 = merge_h4(e("H4"))[0] if stub else e("H4"); h = e("H1")
            c = corr(gr, {h[i]["t"]: math.log(h[i]["c"] / h[i-1]["c"]) for i in range(1, len(h))}, 480, 100); d1 = tname(D1[-120:])
            row = dict(name=r["name"], sym=r["sym"], last=h[-1]["c"], chg=(h[-1]["c"] / D1[-1]["c"] - 1) * 100, d1=d1, h4=tname(H4[-150:]), h1=tname(h[-150:]), corr=c, sw=last2(h))
        rel = r["rel"] if r["rel"] != "measured" else ("direct" if (c or 0) >= .2 else "inverse" if (c or 0) <= -.2 else "none")
        imp = "none" if rel == "none" or d1 == "none" else (d1 if rel == "direct" else opp[d1])
        row.update(rel=rel, fixed=r["rel"] != "measured", verdict="neutral" if imp == "none" or gdir == "none" else "supports" if imp == gdir else "against")
        if "sw" in row:
            lo, hi = row.pop("sw"); smt = []
            if rel == "direct":
                if glo == "lower low" and lo == "higher low": smt.append("bullish SMT")
                if ghi == "higher high" and hi == "lower high": smt.append("bearish SMT")
            elif rel == "inverse":
                if glo == "lower low" and hi == "lower high": smt.append("bullish SMT")
                if ghi == "higher high" and lo == "higher low": smt.append("bearish SMT")
            row["smt"] = " and ".join(smt) or None
        irows.append(row)
    sup = sum(r.get("verdict") == "supports" for r in irows); ag = sum(r.get("verdict") == "against" for r in irows)
    inter = dict(rows=irows, sup=sup, ag=ag, summary="supports" if sup and not ag else "against" if ag and not sup else "mixed" if sup or ag else "neutral",
                 own=dict(chg=(H1[-1]["c"] / [b for b in E.D1_ALL if b["e"] <= now][-1]["c"] - 1) * 100, lows=glo, highs=ghi))
    # ---- data quality
    dq = {}
    for tf in ("M15", "H1", "H4", "D1"):
        b = comp[tf]; g = []
        for x, y in zip(b[-200:], b[-199:]):
            miss = y["t"] - x["e"]
            if miss <= 0: continue
            u = utc(x["e"]); wk = (u.weekday() in (4, 5, 6) and miss >= 40 * 3600) or (tf == "D1" and miss <= 2 * 86400) or (tf == "H4" and miss <= 4 * 3600 and u.weekday() in (4, 5, 6))
            if not (wk or (miss <= 2 * 3600 and u.hour in (20, 21, 22))): g.append(wat(x["e"]) + " → " + wat(y["t"]))
        dq[tf] = dict(bars=len(b), first=wat(b[0]["t"], "%d %b %Y %H:%M"), last=wat(b[-1]["t"], "%d %b %Y %H:%M"), age_bars=round((now - b[-1]["e"]) / LEN[tf], 2), dropped=E.dropped[tf], gaps=g)
    res = dict(B, version=VERSION, symbol=sym, broker_symbol=meta["bsym"], feed=meta["feed"], pull=wat(now, "%a %d %b %Y %H:%M"), pull_unix=now,
               quote=dict(bid=q["bid"], ask=q["ask"], t=wat(qt, "%d %b %H:%M:%S"), age_min=round((now - qt) / 60, 1)), mid=(q["bid"] + q["ask"]) / 2, atr_h1=E.atr_h1[-1],
               spec=dict(meta["spec"], typSpread=round(spread, 5)), pages=meta["pages"], merges=dict(d1=E.m_d1, h4_open=E.m_h4o, h4_close=E.m_h4c),
               pd=dict(h=pd_now["h"], l=pd_now["l"], src_open=wat(pd_now["t"], "%a %d %b %H:%M"), complete=pd_now["e"] <= now), nyday=nyday,
               asia=la and dict(h=la["h"], l=la["l"], n=la["n"], s=wat(la["start"]), e=wat(la["end"])),
               setup=setup, live_setup=live, ref=ref, inter=inter, dq=dq, htf_bars=dict(W1=len(comp["W1"]), MN=len(comp["MN"])),
               chart={tf: [[b["t"], b["o"], b["h"], b["l"], b["c"]] for b in comp[tf][-90:]] for tf in ("W1", "D1", "H4", "H1", "M15")})
    json.dump(res, open(os.path.join(a.out, "results.json"), "w"))
    f = lambda s_: "n=0" if not s_ else "n=%d win=%.1f avgR=%+.2f pf=%s t=%s tot=%+.1f dd=%.1f ho=%d/%s" % (s_["n"], s_["win"], s_["avg"], s_["pf"], s_["t"], s_["tot"], s_["dd"], s_["ho_n"], s_["ho_avg"])
    print("pull", res["pull"], "WAT | quote age %.1f min | merges" % res["quote"]["age_min"], res["merges"], "| dq", {k: (v["bars"], v["age_bars"], v["gaps"]) for k, v in dq.items()})
    print("BIAS", B["verdict"], B["conf"], B["grade"], "| raw", B["raw_score"], "| caps", B["caps"], "| sweep", B["sweep"], "| mss", B["mss"], "| live void risk", B["live_void_risk"])
    for l in B["lines"]: print("   ", l["mark"], l["pts"], l["txt"])
    print("TOP-DOWN MN", B["st"]["MN"]["trend"], "| W1", B["st"]["W1"]["trend"], "| PW", B["pw"], "| PM", B["pm"], "| HTF POI", B["htf_poi"], "| raid in HTF array", B["htf_hit"], "| arrays", len(B["htf_arrays"]))
    print("DRAWS", [(x["name"], round(x["level"], 2)) for x in B["draws"]], "| other side", [(x["name"], round(x["level"], 2)) for x in B["draws_other"]])
    print("LIVE SETUP", live)
    print("SETUP signals", len(sig), "from", setup["first"], "| PLAN:", f(ms), "grade", mg, "qualified", setup["qualified"]); print("   against bias:", f(setup["against"]))
    for k, v in slices.items():
        for lab, s_ in v: print("    %-8s %-58s %s" % (k, lab, f(s_)))
    for r in rows: print("REF %-26s %s | grade %s | off: %s" % (r["model"], f(r["on"]), r["grade"], f(r["off"])))
    print("INTER", inter["summary"], sup, ag, [(r["name"], r.get("verdict"), r.get("smt")) for r in irows])


# ============================================================ BUILD
def cmd_build(a):
    D = json.load(open(os.path.join(a.out, "results.json")))
    cal = json.load(open(a.calendar)) if a.calendar else dict(events=[], source="No calendar supplied this run.")
    D["cal"] = cal["events"]; D["cal_src"] = cal["source"]; D["notes"] = cal.get("notes", [])
    html = open(a.template, encoding="utf-8").read(); assert html.count("/*__DATA__*/null") == 1
    html = html.replace("/*__DATA__*/null", json.dumps(D, separators=(",", ":")).replace("</", "<\\/"))
    sec = []
    if a.prompt:
        p = open(a.prompt, encoding="utf-8").read()
        for pat, tail in ((r"^API key:\s+(mt5api_\S+)", 16), (r"^Account UUID:\s+(\S+)", 0), (r"^Account ID:\s+(\S+)", 0), (r"^(eyJ\S+)$", 16), (r"^API key:\s+([0-9a-f]{32})", 16)):
            m = re.search(pat, p, re.M)
            if m: sec.append(m.group(1)[-tail:] if tail else m.group(1))
        sec += re.findall(r"login (\d{6,})", p)
    hits = [i for i, x in enumerate(sec) if x in html]; ips = re.findall(r"\b\d{1,3}\.\d{1,3}\.\d{1,3}\.\d{1,3}\b", html)
    words = [w for w in ("balance", "equity", "leverage", "x-api-key", "auth-token", "metatraderapi", "agiliumtrade", "mt5api_") if w in html.lower()]
    ext = re.findall(r"(?:src|href)=[\"'](https?:[^\"']+)", html) + re.findall(r"fetch\(|XMLHttpRequest|WebSocket|@import|url\(http", html)
    print("secret scan: checked", len(sec), "hits", hits, "| ips", ips, "| words", words, "| external", ext, "| bytes", len(html))
    assert not hits and not ips and not words and not ext, "PUBLISH BLOCKED"
    open(a.html, "w", encoding="utf-8").write(html)


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); sp = ap.add_subparsers(dest="cmd", required=True)
    x = sp.add_parser("fetch"); x.add_argument("--symbol", required=True); x.add_argument("--keydir", required=True); x.add_argument("--out", required=True)
    x = sp.add_parser("compute"); x.add_argument("--out", required=True)
    x = sp.add_parser("build"); x.add_argument("--out", required=True); x.add_argument("--template", required=True); x.add_argument("--html", required=True); x.add_argument("--calendar"); x.add_argument("--prompt")
    a = ap.parse_args(); {"fetch": cmd_fetch, "compute": cmd_compute, "build": cmd_build}[a.cmd](a)
