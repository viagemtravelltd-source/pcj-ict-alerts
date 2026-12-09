"""PcJ session framework (Liquidity Map v2.1) — session windows, session highs / lows, AMDX quarter.

All windows are New York local time and converted with the America/New_York time zone, so US daylight-saving
time is handled automatically: WAT = New York + 6 h under EST (November - March), + 5 h under EDT (March - November).
The feed (Exness via metatraderapi.net) stamps bars in UTC — checked on the 08:30 New York data spike
(13:30 UTC in winter, 12:30 UTC in summer).

  Session                  New York       WAT (EST)      WAT (EDT)
  Asia                     20:00-00:00    02:00-06:00    01:00-05:00
  London                   02:00-05:00    08:00-11:00    07:00-10:00
  London lunch raid        05:00-07:00    11:00-13:00    10:00-12:00
  NY AM                    09:30-12:00    15:30-18:00    14:30-17:00
  NY lunch raid            12:00-13:30    18:00-19:30    17:00-18:30
  NY PM                    13:30-16:00    19:30-22:00    18:30-21:00
  Off-hours                everything else

Ranges (high / low recorded): Asia, London, NY AM, NY PM. The two lunch windows are raid windows: what matters
there is which earlier session high / low gets taken.
Daily quarters (ICT Quarterly Theory, New York time, AMDX): Q1 18:00-00:00 Accumulation · Q2 00:00-06:00
Manipulation · Q3 06:00-12:00 Distribution · Q4 12:00-18:00 X (reversal or continuation).
"""
import bisect, datetime as dt
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York"); WAT = ZoneInfo("Africa/Lagos"); UTC = dt.timezone.utc

# key, name, start (h, m), end (h, m) in New York time; end 24:00 = midnight
WINDOWS = [("ASIA", "Asia", (20, 0), (24, 0)), ("LON", "London", (2, 0), (5, 0)), ("LLR", "London lunch raid", (5, 0), (7, 0)),
           ("NYAM", "NY AM", (9, 30), (12, 0)), ("NYL", "NY lunch raid", (12, 0), (13, 30)), ("NYPM", "NY PM", (13, 30), (16, 0))]
RANGES = ("ASIA", "LON", "NYAM", "NYPM")
NAME = {k: n for k, n, _, _ in WINDOWS}
LEVEL = {"ASIA": ("Asian high", "Asian low"), "LON": ("London high", "London low"),
         "NYAM": ("NY AM high", "NY AM low"), "NYPM": ("NY PM high", "NY PM low")}
QUARTERS = [(18 * 60, 24 * 60, "Q1 Accumulation"), (0, 6 * 60, "Q2 Manipulation"), (6 * 60, 12 * 60, "Q3 Distribution"), (12 * 60, 18 * 60, "Q4 X (reversal / continuation)")]


def _mins(t):
    d = dt.datetime.fromtimestamp(t, NY); return d.hour * 60 + d.minute


def window(t):
    """Key of the session window containing time t (a bar's open time), or None for off-hours."""
    m = _mins(t)
    for k, _, (h0, m0), (h1, m1) in WINDOWS:
        if h0 * 60 + m0 <= m < h1 * 60 + m1: return k
    return None


def session(t):
    k = window(t); return NAME[k] if k else "Off-hours"


def quarter(t):
    m = _mins(t)
    return next(q for a, b, q in QUARTERS if a <= m < b)


def bounds(day, key):
    """UTC start / end of session `key` on New York calendar date `day` (DST-correct)."""
    _, _, (h0, m0), (h1, m1) = next(w for w in WINDOWS if w[0] == key)
    s = dt.datetime(day.year, day.month, day.day, h0, m0, tzinfo=NY)
    e = dt.datetime(day.year, day.month, day.day, tzinfo=NY) + dt.timedelta(days=1) if h1 == 24 else dt.datetime(day.year, day.month, day.day, h1, m1, tzinfo=NY)
    return int(s.timestamp()), int(e.timestamp())


def build(M15, now):
    """Completed session ranges from M15 bars: list of dict(key, h, l, ht, lt, start, end, n), sorted by end.
    A session counts only if it is over and at least 60% of its M15 bars exist (holidays / thin feeds skipped)."""
    acc = {}
    for b in M15:
        k = window(b["t"])
        if k not in RANGES: continue
        d = dt.datetime.fromtimestamp(b["t"], NY).date()
        x = acc.get((d, k))
        if not x: x = acc[(d, k)] = dict(key=k, h=b["h"], l=b["l"], ht=b["t"], lt=b["t"], n=0, day=d)
        if b["h"] > x["h"]: x["h"], x["ht"] = b["h"], b["t"]
        if b["l"] < x["l"]: x["l"], x["lt"] = b["l"], b["t"]
        x["n"] += 1
    out = []
    for (d, k), x in acc.items():
        s, e = bounds(d, k)
        if e <= now and x["n"] >= 0.6 * (e - s) / 900: out.append(dict(x, start=s, end=e))
    return sorted(out, key=lambda x: x["end"])


class Book:
    """Fast 'latest completed session of each kind at time t' lookups for live use and backtests."""
    def __init__(s, M15, now):
        s.all = build(M15, now); s.by = {k: [x for x in s.all if x["key"] == k] for k in RANGES}; s.ends = {k: [x["end"] for x in v] for k, v in s.by.items()}

    def last(s, key, t, max_age=20 * 3600):
        i = bisect.bisect_right(s.ends[key], t) - 1
        if i < 0: return None
        x = s.by[key][i]; return x if t - x["end"] <= max_age else None

    def levels(s, t, max_age=20 * 3600):
        """[(key, side, level, session)] for the latest completed Asia / London / NY AM / NY PM before t."""
        out = []
        for k in RANGES:
            x = s.last(k, t, max_age)
            if x: out += [(k, 1, x["h"], x), (k, -1, x["l"], x)]
        return out
