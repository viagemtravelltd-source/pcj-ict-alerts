"""Gate Break retest playbook (procedure v3.13, section 6 "Gate Break levels" + section 8B).

D1 sweep bias -> M15 close beyond the gate in play -> displacement >= 0.5 x ATR15 -> retest of the
box midpoint -> short / long, whole position out at TP1 (today's extreme at entry).
Uses the Engine's Sunday-merged D1 set and completed M15 bars. Read-only, no credentials.
"""
import bisect, datetime as dt

UTC = dt.timezone.utc


def belong_day(E, t):
    """UTC trading day a bar belongs to (Sunday reopen bars belong to Monday, except crypto)."""
    u = dt.datetime.fromtimestamp(t, UTC); d = u.date()
    if E.stubs and u.weekday() == 6: d += dt.timedelta(days=1)
    return int(dt.datetime(d.year, d.month, d.day, tzinfo=UTC).timestamp())


def evaluate(E, ds, upto, spread, atr15, m15t):
    """State of the Gate Break plan for trading day ds, using completed M15 bars that end by `upto`."""
    i = bisect.bisect_left(E.d1_t, ds)
    if i < 2: return None
    D0, Dm = E.D1_ALL[i - 1], E.D1_ALL[i - 2]
    if D0["e"] > upto: return None
    bear = D0["h"] > Dm["h"] and D0["c"] < Dm["h"]; bull = D0["l"] < Dm["l"] and D0["c"] > Dm["l"]
    bias = "NONE" if bear == bull else "BEAR" if bear else "BULL"
    d1 = [b for b in E.D1_ALL[:i] if b["e"] <= upto][-15:]
    trs = [max(b["h"] - b["l"], abs(b["h"] - p["c"]), abs(b["l"] - p["c"])) for p, b in zip(d1, d1[1:])]
    d1atr = sum(trs[-14:]) / len(trs[-14:]) if trs else None
    out = dict(ds=ds, bias=bias, D0=D0, Dm=Dm, thin=bool(d1atr and D0["h"] - D0["l"] < 0.5 * d1atr), state="not broken",
               conf_t=None, X=None, valid_t=None, box=None, fill=None)
    if bias == "NONE": return out
    M = E.comp["M15"]; lo = bisect.bisect_left(m15t, ds - 4 * 3600)
    ks = [k for k in range(lo, len(M)) if M[k]["e"] <= upto and belong_day(E, M[k]["t"]) == ds and atr15[k]]
    if not ks: return out
    sg = -1 if bias == "BEAR" else 1                     # -1 short, +1 long
    G = D0["l"] if sg == -1 else D0["h"]                 # gate in play
    OPP = D0["h"] if sg == -1 else D0["l"]               # opposite gate (invalidation)
    beyond = lambda c: c < G if sg == -1 else c > G
    reclaim = lambda c, a: c > G + 0.5 * a if sg == -1 else c < G - 0.5 * a
    ext_of = lambda b: b["l"] if sg == -1 else b["h"]
    st = "not broken"; conf = ext = valid = A = None; dayx = None; tr = None
    for k in ks:
        b = M[k]; a = atr15[k]
        dayx = ext_of(b) if dayx is None else (min(dayx, b["l"]) if sg == -1 else max(dayx, b["h"]))   # today's extreme so far
        if tr is None:
            if st in ("not broken", "reclaimed"):
                if beyond(b["c"]):
                    st = "broken"; conf = k; ext = ext_of(b); valid = None
                    if (G - ext) * -sg / a >= 0.5: valid = k; A = a
                continue
            if reclaim(b["c"], a):
                st = "reclaimed"; conf = valid = None; continue
            ext = min(ext, b["l"]) if sg == -1 else max(ext, b["h"])
            if valid is None:
                if (G - ext) * -sg / a >= 0.5: valid = k; A = a
                continue
            mid = G + sg * -0.25 * A
            if (b["h"] >= mid) if sg == -1 else (b["l"] <= mid):            # retest of the box midpoint = fill
                entry = mid if sg == -1 else mid + spread
                stop = OPP + sg * -(spread + 0.5 * A)
                tp = dayx + spread if sg == -1 else dayx
                risk = abs(entry - stop)
                tr = dict(k=k, t=b["t"], e=b["e"], entry=entry, stop=stop, tp=tp, risk=risk, tpR=abs(tp - entry) / risk, status="open", R=None, exit_t=None)
            continue
        # trade open: stop first, TP never on the entry bar, invalidation on an M15 close beyond the opposite gate
        if (b["h"] + spread >= tr["stop"]) if sg == -1 else (b["l"] <= tr["stop"]):
            tr.update(status="stopped out", R=-1.0, exit_t=b["e"]); break
        if (b["l"] + spread <= tr["tp"]) if sg == -1 else (b["h"] >= tr["tp"]):
            tr.update(status="TP1 hit", R=tr["tpR"], exit_t=b["e"]); break
        if (b["c"] > OPP) if sg == -1 else (b["c"] < OPP):
            px = b["c"] + (spread if sg == -1 else 0)
            tr.update(status="invalidated", R=(px - tr["entry"]) * sg / tr["risk"], exit_t=b["e"]); break
    if tr and tr["status"] == "open" and upto >= ds + 86400:           # day end: expiry at the next day open
        b = M[ks[-1]]; px = b["c"] + (spread if sg == -1 else 0)
        tr.update(status="expired at day open", R=(px - tr["entry"]) * sg / tr["risk"], exit_t=b["e"])
    out.update(state=st if tr is None else "filled", sg=sg, gate=G, opp=OPP, dayx=dayx, fill=tr,
               conf_t=M[conf]["e"] if conf is not None else (out["conf_t"]),
               X=((G - ext) * -sg / atr15[ks[-1]]) if ext is not None and st == "broken" else None,
               valid_t=M[valid]["e"] if valid is not None else None,
               box=(G, G + sg * -0.5 * A, G + sg * -0.25 * A) if valid is not None else None, A=A, atr15=atr15[ks[-1]])
    if tr: out["box"] = out["box"] or (G, G + sg * -0.5 * A, G + sg * -0.25 * A)
    return out


def evaluate_confirm(E, ds, upto, spread, atr15, m15t, rmult=3.0):
    """Confirmed-retest Gate Break (07 Dec 2026). Same sweep bias, gate and valid break as evaluate(); then
    1) RETEST: price trades back to the gate, 2) CONFIRM: an M15 close back through the retest pullback's high (low
    for shorts). Entry at that close, stop beyond the retest extreme + 0.5 x ATR15 (skipped if risk > 3 x ATR15),
    target rmult x R, out on an M15 close beyond the opposite gate or at the next day open.
    Backtest gold ~17 months: 25 trades, PF 2.80 at 3R (current playbook PF 1.87 with a ~5x wider stop); FX negative."""
    base = evaluate(E, ds, upto, spread, atr15, m15t)
    if not base or base["bias"] == "NONE" or not base.get("valid_t"): return base and dict(base, cstate=None, ctrade=None)
    M = E.comp["M15"]; sg = base["sg"]; G = base["gate"]; OPP = base["opp"]; A = base["A"]
    kv = bisect.bisect_left(m15t, base["valid_t"] - 900)
    ks = [k for k in range(kv + 1, len(M)) if M[k]["e"] <= upto and belong_day(E, M[k]["t"]) == ds]
    cstate = "waiting for retest"; touch = pull = ext = tr = None
    for k in ks:
        b = M[k]; a = atr15[k] or A
        if tr is None:
            if (b["c"] < G - 0.5 * a) if sg == 1 else (b["c"] > G + 0.5 * a): cstate = "reclaimed (plan dead)"; break
            if (sg == 1 and b["l"] <= OPP) or (sg == -1 and b["h"] >= OPP): cstate = "opposite gate hit (plan dead)"; break
            if touch is None:
                if (b["l"] <= G) if sg == 1 else (b["h"] >= G):
                    touch = k; pull = b["h"] if sg == 1 else b["l"]; ext = b["l"] if sg == 1 else b["h"]; cstate = "retest: waiting for M15 confirmation"
                continue
            if (sg == 1 and b["c"] > pull) or (sg == -1 and b["c"] < pull):
                entry = b["c"] + (spread if sg == 1 else 0); stop = ext - sg * 0.5 * a; risk = (entry - stop) * sg
                if risk <= 0 or risk > 3 * a: cstate = "confirmation too far from the retest low (skipped)"; break
                tr = dict(k=k, t=b["t"], e=b["e"], entry=entry, stop=stop, tp=entry + sg * rmult * risk, risk=risk, tpR=rmult,
                          status="open", R=None, exit_t=None, retest_t=M[touch]["e"], pull=pull, ext=ext)
                cstate = "confirmed"; continue
            ext = min(ext, b["l"]) if sg == 1 else max(ext, b["h"]); pull = max(pull, b["h"]) if sg == 1 else min(pull, b["l"])
            continue
        if (b["h"] + spread >= tr["stop"]) if sg == -1 else (b["l"] <= tr["stop"]):
            tr.update(status="stopped out", R=-1.0, exit_t=b["e"]); break
        if (b["l"] + spread <= tr["tp"]) if sg == -1 else (b["h"] >= tr["tp"]):
            tr.update(status="target hit", R=tr["tpR"], exit_t=b["e"]); break
        if (b["c"] > OPP) if sg == -1 else (b["c"] < OPP):
            p = b["c"] + (spread if sg == -1 else 0); tr.update(status="invalidated", R=(p - tr["entry"]) * sg / tr["risk"], exit_t=b["e"]); break
    if tr and tr["status"] == "open" and upto >= ds + 86400 and ks:
        b = M[ks[-1]]; p = b["c"] + (spread if sg == -1 else 0)
        tr.update(status="expired at day open", R=(p - tr["entry"]) * sg / tr["risk"], exit_t=b["e"])
    return dict(base, cstate=cstate, ctrade=tr)
