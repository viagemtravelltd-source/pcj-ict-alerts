"""News hold for PcJ's trade signals (10 Dec 2026, PcJ: "hold signal 30 min to news event").
A trade card for an instrument is HELD when a high-impact Forex Factory event on one of its currencies is due within the next
`before_min` minutes (default 30) or happened less than `after_min` minutes ago (default 30). Held cards are kept in the scanner's
own state and released, marked as held, once the window has passed; a card held more than 2 hours is dropped as stale.
Config: config.json "news_hold": {"enabled": true, "before_min": 30, "after_min": 30}. Watchlists, levels and heads-ups are never held."""
import datetime as dt, json, os, urllib.request
CAL_URL = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
CACHE = "/tmp/pcj_news_calendar.json"                      # runner-local cache (not in the repository), refreshed hourly
HERE = os.path.dirname(os.path.abspath(__file__))
CCY = {"XAUUSD": ["USD"], "XAGUSD": ["USD"], "USTEC": ["USD"], "BTCUSD": ["USD"], "USOIL": ["USD", "CAD"]}
WAT = dt.timezone(dt.timedelta(hours=1))


def cfg():
    try: c = json.load(open(os.path.join(HERE, "config.json"))).get("news_hold", {})
    except Exception: c = {}
    return dict(enabled=c.get("enabled", True), before=60 * c.get("before_min", 30), after=60 * c.get("after_min", 30))


def events(now):
    try:
        c = json.load(open(CACHE))
        if c.get("t", 0) > now - 3600: return c["ev"]
    except Exception: c = {}
    try:
        req = urllib.request.Request(CAL_URL, headers={"User-Agent": "Mozilla/5.0"}); ev = []
        for e in json.load(urllib.request.urlopen(req, timeout=20)):
            if e.get("impact") != "High": continue
            try: ev.append([int(dt.datetime.fromisoformat(e["date"]).timestamp()), (e.get("country") or "").upper(), e.get("title", "")])
            except Exception: continue
        json.dump({"t": now, "ev": ev}, open(CACHE, "w")); return ev
    except Exception as e:
        print("news calendar unavailable:", type(e).__name__); return c.get("ev", [])


def ccys(sym): return CCY.get(sym, [sym[:3], sym[3:6]])


def window(sym, now):
    """The high-impact event that puts `sym` inside the hold window now, or None."""
    k = cfg()
    if not k["enabled"]: return None
    for t, cur, title in sorted(events(now)):
        if cur in ccys(sym) and t - k["before"] <= now <= t + k["after"]: return (t, cur, title, t + k["after"])
    return None


def wat(t, f="%I:%M %p"): return dt.datetime.fromtimestamp(t, WAT).strftime(f).lstrip("0")


def gate(state, key, text, sym, sendfn, now):
    """Send now, or hold for news. Returns True when the card is dealt with (sent or held), False if sending failed."""
    ev = window(sym, now)
    if ev:
        state.setdefault("news_hold", []).append(dict(key=key, text=text, sym=sym, held=now, release=ev[3], ev="%s %s at %s WAT" % (ev[1], ev[2], wat(ev[0]))))
        print("HELD for news:", key, ev[1], ev[2]); return True
    return bool(sendfn(text))


def flush(state, sendfn, now):
    """Release held cards whose window has passed (dropped if held more than 2 h)."""
    keep = []
    for h in state.get("news_hold", []):
        if now < h["release"] or window(h["sym"], now): keep.append(h); continue
        if now - h["held"] > 7200: print("dropped stale held card", h["key"]); continue
        msg = "⏸ HELD FOR NEWS (%s) — held %s, released %s WAT. Price may have moved: check before acting.\n" % (h["ev"], wat(h["held"]), wat(now)) + h["text"]
        if not sendfn(msg): keep.append(h)
    state["news_hold"] = keep
