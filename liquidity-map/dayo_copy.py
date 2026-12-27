"""Copy of Dayo's ARMED limit cards and BREAKOUT CONFIRMED raid cards to PcJ's chat (27 Dec 2026, PcJ: "let do the armed
and breakout"). Information only: never trades. Each copied card is scored live WITH the spread at the time of the card
(the Liquidity Map's own card log leaves the spread out): ARMED = limit at the swept level, card stop, TP1, must fill
within 10 h; BREAKOUT = 2R test trade from the card price, stop half an ATR back through the level. 24 h max. Each close
sends one result line with the running record. PcJ's chat: PCJ_COPY_TG_TOKEN / _CHAT_ID, else FTMO_TG_TOKEN / _CHAT_ID."""
import json, os, urllib.parse, urllib.request
HERE = os.path.dirname(os.path.abspath(__file__)); STATE = os.path.join(HERE, "state", "dayo_copy.json")
TAG = "🟪 [DAYO COPY · info only]"


def _dest():
    t = os.environ.get("PCJ_COPY_TG_TOKEN") or os.environ.get("FTMO_TG_TOKEN"); c = os.environ.get("PCJ_COPY_TG_CHAT_ID") or os.environ.get("FTMO_TG_CHAT_ID")
    return (t, c) if t and c else None


def send(text, dry=False):
    d = _dest(); text = TAG + "\n" + text
    if dry or not d: print("----- (dayo copy, not sent)\n" + text); return True
    try:
        with urllib.request.urlopen("https://api.telegram.org/bot%s/sendMessage" % d[0], urllib.parse.urlencode(
                dict(chat_id=d[1], text=text[:3900], disable_web_page_preview="true")).encode(), timeout=30) as r: return r.status == 200
    except Exception as e: print("dayo copy telegram error:", type(e).__name__); return False


def _load():
    try: return json.load(open(STATE))
    except Exception: return {"cards": []}


def copy(L, text, rec, data, dry=False):
    """rec = the card record just appended to the Liquidity Map card log."""
    cfg = L.LMC.get("dayo_copy", {})
    if not cfg.get("enabled", True): return
    if rec["kind"] == "raid" and not rec.get("verdict", "").startswith("BREAKOUT"): return
    if rec["kind"] not in ("raid", "armed"): return
    st = _load()
    if any(c["id"] == rec["id"] for c in st["cards"]): return
    q = data.get(rec["sym"], (None, {}))[1].get("quote", {}) if rec["sym"] in data else {}
    spread = (q.get("ask", 0) - q.get("bid", 0)) if q.get("ask") and q.get("bid") else 0.0
    c = dict(rec, spread=max(spread, 0.0), status="pending" if rec["kind"] == "armed" else "open", R=None)
    if rec["kind"] == "raid": c["tp1"] = None
    st["cards"].append(c); json.dump(st, open(STATE, "w"), separators=(",", ":"))
    send(text, dry)


def resolve(L, data, now, dry=False):
    st = _load(); changed = False
    for r in st["cards"]:
        if r["status"] not in ("open", "pending") or r["sym"] not in data: continue
        M = [b for b in data[r["sym"]][0]["M15"] if b["t"] >= r["t"] and b["t"] + 900 <= now]
        sg, e, sp = r["sg"], r["entry"], r["stop"]; risk = (e - sp) * sg
        if risk <= 0: r["status"] = "void"; changed = True; continue
        if r["status"] == "pending":
            i = next((i for i, b in enumerate(M) if (b["l"] <= e if sg == 1 else b["h"] >= e)), None)
            if i is None:
                if now - r["t"] > 10 * 3600: r["status"] = "unfilled"; changed = True
                continue
            r["status"] = "open"; r["filled"] = M[i]["t"]; M = M[i:]; changed = True
        tgt = r.get("tp1") or e + sg * 2 * risk; out = why = None
        for b in M:
            if (sg == 1 and b["l"] <= sp) or (sg == -1 and b["h"] >= sp): out, why = -1.0, "stop"; break
            if (sg == 1 and b["h"] >= tgt) or (sg == -1 and b["l"] <= tgt): out, why = (tgt - e) * sg / risk, "target"; break
        if out is None and now - r["t"] > 24 * 3600 and M: out, why = (M[-1]["c"] - e) * sg / risk, "24 h close"
        if out is None: continue
        out = round(out - r.get("spread", 0) / risk, 2); r.update(status="closed", R=out, why=why, closed=now); changed = True
        done = [x for x in st["cards"] if x["status"] == "closed"]
        def rec(k):
            v = [x["R"] for x in done if x["kind"] == k]
            return "%s %d · %d%% wins · %+.1fR" % ("ARMED" if k == "armed" else "BREAKOUT", len(v), round(100 * sum(a > 0 for a in v) / len(v)) if v else 0, sum(v))
        send("%s %s %s %s — %s, %+.2fR after spread\nLive record: %s | %s" % ("✅" if out > 0 else "❌", "ARMED" if r["kind"] == "armed" else "BREAKOUT",
             "BUY" if sg == 1 else "SELL", r["sym"], why, out, rec("armed"), rec("raid")), dry)
    if changed:
        st["cards"] = [x for x in st["cards"] if x["status"] in ("open", "pending") or x.get("closed", x["t"]) > now - 60 * 86400]
        json.dump(st, open(STATE, "w"), separators=(",", ":"))
