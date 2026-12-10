"""PcJ levels for the MT4 drawing EA (10 Dec 2026). Writes liquidity-map/state/mt4/<SYMBOL>.txt (plain text, one item per line,
fields separated by |) from the scanners' saved state: ICT v2.4 (state.json), v3.11 (v311_state.json), Liquidity Map v2.1
(liquidity-map/state/live.json) and WEIGHTY (liquidity-map/state/gold_pcj_*.json). Run at the end of each WEIGHTY pass (the
Liquidity Map loop commits liquidity-map/state). Read by mt4/PcJ_Levels.mq4. Sends nothing.
Lines:  HDR|v1|SYM|updated_unix|price
        BIAS|<system>|<text>
        LVL|<layer>|<name>|<price>
        ZONE|<layer>|<name>|<lo>|<hi>|<dir 1/-1/0>
        SETUP|<layer>|<label>|<side 1/-1>|<entry>|<stop>|<tp1>|<tp2>|<tp3>|<status>|<unix>
        TEXT|<layer>|<text>
Layers: SES (session highs / lows) · HTF (previous day / week / month, Asia, H1 swing) · ARR (ICT D1 / H4 order blocks and FVGs)
        · V311Z (v3.11 zones) · V311L (v3.11 PDH / PDL) · WEIGHTY · V311 · ICT · LM (setups)"""
import json, os, re, time
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "liquidity-map", "state", "mt4")


def load(p, d=None):
    try: return json.load(open(os.path.join(HERE, p)))
    except Exception: return d


def num(x):
    return "" if x is None else ("%.6g" % x if abs(x) < 100 else "%.2f" % x if abs(x) < 100000 else "%.1f" % x)


def clean(s): return str(s).replace("|", "/").replace("\n", " ")[:160]


def build(now=None):
    now = now or int(time.time())
    cfg = load("config.json", {}); fs = cfg.get("fired_symbols", [])
    ict = (load("state.json", {}) or {}).get("live", {}).get("syms", {})
    v3 = (load("v311_state.json", {}) or {}).get("live", {}).get("syms", {})
    lm = (load("liquidity-map/state/live.json", {}) or {}).get("syms", {})
    wlog = load("liquidity-map/state/gold_pcj_alerts.json", []) or []; wst = load("liquidity-map/state/gold_pcj_sent.json", {}) or {}
    files = {}
    for s in sorted(set(ict) | set(v3) | set(lm)):
        I, V, M = ict.get(s, {}), v3.get(s, {}), lm.get(s, {})
        px = I.get("price") or V.get("price") or M.get("price")
        L = ["HDR|v1|%s|%d|%s" % (s, now, num(px))]
        if I:
            st = I.get("st") or {}
            L.append("BIAS|ICT|%s %s · %s · MN %s W1 %s D1 %s H4 %s H1 %s M15 %s" % (I.get("direction") or "none", I.get("grade") or "", I.get("loc") or "",
                     *(st.get(k) or "-" for k in ("MN", "W1", "D1", "H4", "H1", "M15"))))
            if I.get("caption"): L.append("TEXT|ICT|" + clean(I["caption"]))
        if V: L.append("BIAS|V311|D1 %s · H4 %s · W1 %s · conviction %s" % (V.get("tD"), V.get("tH4"), V.get("tW"), V.get("conv")))
        if M:
            tr = M.get("tr") or {}
            L.append("BIAS|LM|%s %s · W1 %s D1 %s H4 %s H1 %s M15 %s" % (M.get("dir") or "none", M.get("grade") or "", *(tr.get(k) or "-" for k in ("W1", "D1", "H4", "H1", "M15"))))
        # levels
        SN = {"ASIA": "Asia", "LON": "London", "NYAM": "NY AM", "NYPM": "NY PM"}
        for S in M.get("levels") or []:
            n = SN.get(S["key"], S["key"]); L.append("LVL|SES|%s high|%s" % (n, num(S["h"]))); L.append("LVL|SES|%s low|%s" % (n, num(S["l"])))
        for z in I.get("levels") or []:
            k = z.get("kind") or ""; hi = z.get("side") == "BSL"
            if " / " in k and k[:2] in ("PD", "PW", "PM"): nm = k.split(" / ")[0 if hi else 1]
            elif k.startswith("Asia"): nm = "Asia " + ("high" if hi else "low")
            else: nm = "%s %s" % (k, "high" if hi else "low")
            L.append("LVL|HTF|%s|%s" % (clean(nm), num(z.get("level"))))
        lv = V.get("lv") or {}
        for nm in ("PDH", "PDL"):
            if lv.get(nm) is not None: L.append("LVL|V311L|%s (%s)|%s" % (nm, lv.get(nm + "_st") or "", num(lv[nm])))
        # zones
        for a in I.get("arrays") or []:
            L.append("ZONE|ARR|%s %s %s|%s|%s|%d" % (a.get("tf"), a.get("kind"), a.get("dir"), num(a.get("lo")), num(a.get("hi")), 1 if a.get("dir") == "bullish" else -1))
        for z in V.get("zones") or []:
            L.append("ZONE|V311Z|%s %s %s|%s|%s|%d" % (z.get("rank") or "", z.get("role") or "", z.get("score") or "", num(z.get("lo")), num(z.get("hi")),
                                                     1 if z.get("role") == "support" else -1 if z.get("role") == "resistance" else 0))
        # setups: WEIGHTY
        if s == "XAUUSD":
            for r in wlog:
                if r.get("status") == "open" or (r.get("alerted") or r.get("fired") or 0) >= now - 86400:
                    T = (r.get("targets") or [None])[:3] + [None, None]
                    L.append("SETUP|WEIGHTY|WEIGHTY %s|%d|%s|%s|%s|%s|%s|%s|%d" % (r.get("side"), r.get("sg") or 0, num(r.get("entry")), num(r.get("stop")),
                             num(T[0]), num(T[1]), num(T[2]), r.get("status"), r.get("fired") or 0))
            day = wst.get("day|" + time.strftime("%Y-%m-%d", time.gmtime(now + 3600)), {})
            if any(k.startswith("sent|") and k.endswith(time.strftime("%Y-%m-%d", time.gmtime(now + 3600))) for k in wst): L.append("TEXT|WEIGHTY|SIGNAL sent today")
            elif day: L.append("TEXT|WEIGHTY|No SIGNAL today · last near miss: " + clean(sorted(day.values(), key=lambda x: x["t"])[-1]["why"]))
            else: L.append("TEXT|WEIGHTY|Watching — no gold setup yet today")
        # setups: v3.11 (alerted, still pending / waiting / open)
        for x in V.get("setups") or []:
            if x.get("status") not in ("open", "pending") or not (x.get("alerted") or x.get("awaiting")): continue
            T = (x.get("T") or [])[:3] + [None, None, None]
            stt = "waiting M15 confirmation" if x.get("awaiting") else "limit pending" if x["status"] == "pending" else "open"
            L.append("SETUP|V311|v3.11 %s|%d|%s|%s|%s|%s|%s|%s|%d" % (clean(x.get("kind")), x["sg"], num(x.get("entry")), num(x.get("stop")), num(T[0]), num(T[1]), num(T[2]), stt, x.get("created") or 0))
        # setups: ICT (cards that pass the live send filters)
        for a in I.get("alerts") or []:
            b = a.get("body") or ""; stg = a.get("stage")
            if stg == "FIRED" and not (a.get("plan") and a.get("kz") and s in fs): continue
            if stg not in ("FIRED", "REFERENCE"): continue
            m1 = re.search(r"Entry ([\d.]+) · Stop ([\d.]+) · Target ([\d.]+)", b)
            m2 = re.search(r"≈ ([\d.]+).*STOP LOSS: ([\d.]+) · TAKE PROFIT: ([\d.]+)", b)
            m = m1 or m2
            if not m: continue
            e, st_, tp = (float(v) for v in m.groups()); sg = 1 if tp > e else -1
            stat = (re.search(r"Status: ([^|]+)", b) or [None, "open"])[1].strip()
            L.append("SETUP|ICT|ICT %s|%d|%s|%s|%s|||%s|%d" % ("FIRED" if stg == "FIRED" else "gold sweep", sg, num(e), num(st_), num(tp), clean(stat), a.get("t") or 0))
        # setups: Liquidity Map (Dayo's scanner)
        for c in M.get("setups") or []:
            if c.get("outcome"): continue
            T = (c.get("T") or [])[:3] + [None, None, None]
            stt = "SIGNAL sent" if c.get("sent") else "armed limit" if c.get("limit") else "spotted, not sent" + (" (" + c["why"] + ")" if c.get("why") else "")
            L.append("SETUP|LM|LM Setup %s %d/9|%d|%s|%s|%s|%s|%s|%s|%d" % (c.get("setup"), c.get("score") or 0, c["sg"], num(c.get("limit") or c.get("entry")), num(c.get("stop")),
                     num(T[0]), num(T[1]), num(T[2]), clean(stt), c.get("fired") or 0))
        files[s] = "\n".join(L) + "\n"
    return files


def write(now=None):
    os.makedirs(OUT, exist_ok=True); fs = build(now)
    for s, txt in fs.items():
        open(os.path.join(OUT, s + ".txt"), "w").write(txt)
    return len(fs)


if __name__ == "__main__":
    print("mt4 files:", write())
