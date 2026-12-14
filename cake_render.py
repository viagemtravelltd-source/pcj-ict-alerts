#!/usr/bin/env python3
"""TTA Cake Setup - universal report renderer. Turns a card JSON (schema in prompt section 13A) plus candles.json
(from cake_fetch.py) into ONE self-contained HTML page: no external files, fonts or scripts. No credentials are read.
  python3 -I cake_render.py --card card.json [--candles candles.json] --out report.html
Several cards: pass --card more than once (one page, one section per instrument)."""
import argparse, html, json, datetime as dt

E = lambda x: html.escape("" if x is None else str(x))
def fnum(v, d=5):
    if v is None or v == "": return "-"
    if isinstance(v, (int, float)): return f"{v:,.{d}f}".rstrip("0").rstrip(".") if d else f"{v:,.0f}"
    return E(v)

CSS = """
:root{--bg:#0f1218;--panel:#171b23;--line:#2a303c;--ink:#e7eaf0;--mute:#9aa3b2;--buy:#2fbf71;--sell:#ef5350;--wait:#f2b134;--no:#8a93a3;--acc:#5b9cf5;--zone:rgba(91,156,245,.12)}
@media (prefers-color-scheme: light){:root{--bg:#f6f7f9;--panel:#fff;--line:#e1e4ea;--ink:#141821;--mute:#5d6676;--zone:rgba(91,156,245,.14)}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.5 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif}
main{max-width:980px;margin:0 auto;padding:16px}h1{font-size:20px;margin:4px 0 2px}h2{font-size:15px;margin:0 0 8px;color:var(--mute);text-transform:uppercase;letter-spacing:.04em}
.sub{color:var(--mute);font-size:13px}.card{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:14px;margin:12px 0}
.hero{display:flex;flex-wrap:wrap;gap:12px;align-items:center;justify-content:space-between}
.badge{display:inline-block;padding:4px 10px;border-radius:999px;font-weight:700;font-size:13px;letter-spacing:.03em}
.BUY{background:var(--buy);color:#fff}.SELL{background:var(--sell);color:#fff}.WAIT{background:var(--wait);color:#1b1b1b}.NO{background:var(--no);color:#fff}
.paper{border:1px dashed var(--wait);color:var(--wait);padding:3px 8px;border-radius:6px;font-size:12px;font-weight:700}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px}.kv{background:var(--bg);border:1px solid var(--line);border-radius:8px;padding:8px}
.kv b{display:block;font-size:12px;color:var(--mute);font-weight:600}.kv span{font-size:16px;font-weight:600;font-variant-numeric:tabular-nums}
table{width:100%;border-collapse:collapse;font-size:14px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--line);vertical-align:top}th{color:var(--mute);font-weight:600;font-size:12px}
td.n{font-variant-numeric:tabular-nums;white-space:nowrap}.ok{color:var(--buy);font-weight:700}.x{color:var(--sell);font-weight:700}.q{color:var(--mute)}
ul{margin:4px 0 0 18px;padding:0}li{margin:2px 0}.bull{color:var(--buy)}.bear{color:var(--sell)}.side{color:var(--wait)}
.wrap{overflow-x:auto}svg{display:block;width:100%;height:auto}.chartbox{overflow-x:auto;-webkit-overflow-scrolling:touch;direction:rtl}.chartbox svg{min-width:780px;direction:ltr}footer{color:var(--mute);font-size:12px;margin:18px 0 8px}
"""

# ---------------- auto annotations: the same rules as the tested setups (fractals 2 bars each side,
# structure on closes, gentle trendlines through two fractals, M/W/H&S with neckline, engulfing at a level)
def _atr(b, n=14):
    out, tr = [], []
    for i, x in enumerate(b):
        tr.append(x["h"] - x["l"] if i == 0 else max(x["h"], b[i-1]["c"]) - min(x["l"], b[i-1]["c"]))
        out.append(sum(tr[-n:]) / n if len(tr) >= n else None)
    return out

def annotate(bars, levels=()):
    n = len(bars); A = _atr(bars); D = []
    if n < 30: return D
    sh = [i for i in range(2, n - 2) if bars[i]["h"] > max(bars[i-2]["h"], bars[i-1]["h"], bars[i+1]["h"], bars[i+2]["h"])]
    sl = [i for i in range(2, n - 2) if bars[i]["l"] < min(bars[i-2]["l"], bars[i-1]["l"], bars[i+1]["l"], bars[i+2]["l"])]
    for i in sh[-8:]: D.append(dict(type="frac", i=i, price=bars[i]["h"], side=-1))
    for i in sl[-8:]: D.append(dict(type="frac", i=i, price=bars[i]["l"], side=1))
    # structure: a close beyond the latest confirmed swing = BMS (CHoCH if it reverses the trend)
    trend = None; lh = ll = None; hi = lo = 0
    for k in range(n):
        while hi < len(sh) and sh[hi] + 2 <= k: lh = sh[hi]; hi += 1
        while lo < len(sl) and sl[lo] + 2 <= k: ll = sl[lo]; lo += 1
        c = bars[k]["c"]
        if lh is not None and c > bars[lh]["h"]:
            D.append(dict(type="bms", i=k, j=lh, price=bars[lh]["h"], side=1, label="CHoCH" if trend == "bear" else "BMS")); trend = "bull"; lh = None
        elif ll is not None and c < bars[ll]["l"]:
            D.append(dict(type="bms", i=k, j=ll, price=bars[ll]["l"], side=-1, label="CHoCH" if trend == "bull" else "BMS")); trend = "bear"; ll = None
    keep = [d for d in D if d["type"] == "bms"][-3:]; D = [d for d in D if d["type"] != "bms"] + keep
    # trendlines: latest up line through two swing lows and latest down line through two swing highs, gentle, unbroken by closes
    for piv, sd in ((sl, 1), (sh, -1)):
        val = (lambda i: bars[i]["l"]) if sd == 1 else (lambda i: bars[i]["h"])
        done = False
        for q in range(len(piv) - 1, 0, -1):
            j = piv[q]
            for p in range(q - 1, max(-1, q - 6), -1):
                i = piv[p]; a = A[j]
                if not a or j - i < 6 or (val(j) - val(i)) * sd <= 0: continue
                sl_ = (val(j) - val(i)) / (j - i)
                if abs(sl_) > 0.35 * a: continue
                if any((bars[k]["c"] - (val(i) + sl_ * (k - i))) * sd < 0 for k in range(i, n)): continue
                D.append(dict(type="tline", i1=i, p1=val(i), i2=n - 1, p2=val(i) + sl_ * (n - 1 - i), side=sd, label="up trendline" if sd == 1 else "down trendline", steep=abs(sl_) > 0.1 * a)); done = True; break
            if done: break
    # double/triple top-bottom (M/W) and (inverse) head and shoulders with neckline, latest of each side
    for sd, piv in ((1, sl), (-1, sh)):
        ext = (lambda i: bars[i]["l"]) if sd == 1 else (lambda i: bars[i]["h"])
        for k2 in range(len(piv) - 1, 1, -1):
            p2, p1, p0 = piv[k2], piv[k2 - 1], piv[k2 - 2]; a = A[p2]
            if not a: continue
            seg = lambda x, y: (max(bars[q]["h"] for q in range(x, y + 1)) if sd == 1 else min(bars[q]["l"] for q in range(x, y + 1)))
            if p2 < n - 60: break
            def endmove(first):
                c0 = bars[max(0, first - 30)]["c"]; return (c0 - ext(first)) * sd >= 3 * a
            hs = abs(ext(p0) - ext(p2)) <= 1.5 * a and (ext(p1) - ext(p0)) * sd < -0.3 * a and (ext(p1) - ext(p2)) * sd < -0.3 * a and p2 - p0 <= 90 and endmove(p0)
            if hs:
                N = seg(p0, p2); D.append(dict(type="pattern", pts=[p0, p1, p2], neck=N, i_end=min(n - 1, p2 + 12), label=("inverse H&S" if sd == 1 else "H&S"), side=sd)); break
            if 4 <= p2 - p1 <= 70 and abs(ext(p2) - ext(p1)) <= 0.8 * a and endmove(p1):
                N = seg(p1, p2); D.append(dict(type="pattern", pts=[p1, p2], neck=N, i_end=min(n - 1, p2 + 12), label=("W (double bottom)" if sd == 1 else "M (double top)"), side=sd)); break
    # neckline break status
    for d in D:
        if d["type"] == "pattern":
            p2 = d["pts"][-1]; br = next((k for k in range(p2 + 1, n) if (bars[k]["c"] - d["neck"]) * d["side"] > 0), None)
            d["broken"] = br; d["label"] += " · neck broken" if br is not None else " · neck not broken"
    # engulfing candles in either direction; flagged when at a supplied level
    for k in range(max(1, n - 60), n):
        x, p = bars[k], bars[k-1]; a = A[k]
        if not a: continue
        for sd in (1, -1):
            if (p["c"] - p["o"]) * sd < 0 and (x["c"] - x["o"]) * sd > 0 and (x["c"] - p["o"]) * sd >= 0 and (x["o"] - p["c"]) * sd <= 0 and abs(x["c"] - x["o"]) > 0.3 * a:
                e = min(x["l"], p["l"]) if sd == 1 else max(x["h"], p["h"])
                at = any(abs(e - L) <= 0.25 * a and (x["c"] - L) * sd >= 0 for L in levels)
                if at or k >= n - 12: D.append(dict(type="engulf", i=k, price=e, side=sd, at=at))
    return D

def chart(c, card, tf="H4", n=120, auto=True):
    bars = (c or {}).get(tf) or []
    if not bars: return ""
    bars = bars[-n:]; W, H, L, R, T, B = 900, 420, 8, 76, 10, 24
    levs = [x.get("price") for x in card.get("levels", []) if isinstance(x.get("price"), (int, float))]
    ann = annotate(bars, levs) if auto else []
    for d in card.get("drawings", []) or []:
        if d.get("tf", tf) == tf: ann.append(dict(d, user=True))
    lv = [x.get("price") for x in card.get("levels", []) if isinstance(x.get("price"), (int, float))]
    s = card.get("setup") or {}; extra = [v for v in [s.get("entry"), s.get("stop")] + list(s.get("tp") or []) if isinstance(v, (int, float))]
    w = card.get("wpsr") or {}; zh, zl = w.get("zone_high"), w.get("zone_low")
    lo = min(b["l"] for b in bars); hi = max(b["h"] for b in bars); span = hi - lo
    near = [v for v in lv + extra + [x for x in (zh, zl) if isinstance(x, (int, float))] if lo - span * .35 <= v <= hi + span * .35]
    lo = min([lo] + near); hi = max([hi] + near); pad = (hi - lo) * .04 or 1; lo -= pad; hi += pad
    y = lambda p: T + (hi - p) / (hi - lo) * (H - T - B); cw = (W - L - R) / len(bars); o = []
    o.append(f'<svg viewBox="0 0 {W} {H}" role="img" aria-label="{E(tf)} chart with levels"><rect x="0" y="0" width="{W}" height="{H}" fill="none"/>')
    if isinstance(zh, (int, float)) and isinstance(zl, (int, float)):
        o.append(f'<rect x="{L}" y="{y(zh):.1f}" width="{W-L-R}" height="{max(1,y(zl)-y(zh)):.1f}" fill="var(--zone)"/><text x="{L+4}" y="{y(zh)+12:.1f}" font-size="15" fill="var(--acc)">WPSR zone</text>')
    for x in card.get("levels", []):
        p = x.get("price")
        if isinstance(p, (int, float)) and lo <= p <= hi:
            o.append(f'<line x1="{L}" x2="{W-R}" y1="{y(p):.1f}" y2="{y(p):.1f}" stroke="var(--mute)" stroke-dasharray="4 4" stroke-width="1"/><text x="{W-R+4}" y="{y(p)+4:.1f}" font-size="15" fill="var(--mute)">{fnum(p)}</text>')
    for i, b in enumerate(bars):
        cx = L + (i + .5) * cw; up = b["c"] >= b["o"]; col = "var(--buy)" if up else "var(--sell)"
        y1, y2 = sorted((y(b["o"]), y(b["c"])))
        o.append(f'<line x1="{cx:.1f}" x2="{cx:.1f}" y1="{y(b["h"]):.1f}" y2="{y(b["l"]):.1f}" stroke="{col}" stroke-width="1"/><rect x="{cx-cw*.35:.1f}" y="{y1:.1f}" width="{cw*.7:.1f}" height="{max(1,y2-y1):.1f}" fill="{col}"/>')
    be_ = isinstance(s.get("entry"), (int, float)) and s.get("entry") == s.get("stop")
    for v, lab, col in [(s.get("entry"), "BE stop" if be_ else "Entry", "var(--acc)")] + ([] if be_ else [(s.get("stop"), "Stop", "var(--sell)")]) + [(t, f"TP{k+1}", "var(--buy)") for k, t in enumerate(s.get("tp") or [])]:
        if isinstance(v, (int, float)) and lo <= v <= hi:
            o.append(f'<line x1="{L}" x2="{W-R}" y1="{y(v):.1f}" y2="{y(v):.1f}" stroke="{col}" stroke-width="1.5"/><text x="{W-R+4}" y="{y(v)-3:.1f}" font-size="15" font-weight="700" fill="{col}">{lab}</text>')
    tix = [b["t"] for b in bars]; placed = []
    def TX(x, yy, s_, col, size=13, anchor="start", bold=True):
        w = len(s_) * size * .56; x0 = x - (w if anchor == "end" else w / 2 if anchor == "middle" else 0)
        x0 = min(max(x0, L), W - R - w); 
        for _ in range(8):
            if not any(not (x0 + w < a or x0 > b or yy < c - size or yy - size > d) for a, b, c, d in placed): break
            yy += size + 2 if yy < H / 2 else -(size + 2)
        placed.append((x0, x0 + w, yy, yy)); 
        return f'<text x="{x0:.1f}" y="{yy:.1f}" font-size="{size}" font-weight="{700 if bold else 400}" fill="{col}">{E(s_)}</text>' 
    def xi(d, k="i"):
        if k in d: return L + (d[k] + .5) * cw
        t = d.get("t" if k == "i" else k.replace("i", "t"))
        if t is None: return None
        import bisect as _b; j = min(len(tix) - 1, max(0, _b.bisect_left(tix, t))); return L + (j + .5) * cw
    inr = lambda p: isinstance(p, (int, float)) and lo <= p <= hi
    leg = set()
    for d in ann:
        ty = d.get("type")
        if ty == "frac" and inr(d["price"]):
            x0 = xi(d); s_ = 4
            if d["side"] == 1: y0 = y(d["price"]) + 10; pts = f"{x0-s_:.1f},{y0+s_:.1f} {x0+s_:.1f},{y0+s_:.1f} {x0:.1f},{y0-s_:.1f}"
            else: y0 = y(d["price"]) - 10; pts = f"{x0-s_:.1f},{y0-s_:.1f} {x0+s_:.1f},{y0-s_:.1f} {x0:.1f},{y0+s_:.1f}"
            o.append(f'<polygon points="{pts}" fill="var(--wait)" opacity=".8"/>'); leg.add("frac")
        elif ty == "bms" and inr(d["price"]):
            x1 = L + (d["j"] + .5) * cw; x2 = xi(d); col = "var(--buy)" if d["side"] == 1 else "var(--sell)"
            o.append(f'<line x1="{x1:.1f}" x2="{x2:.1f}" y1="{y(d["price"]):.1f}" y2="{y(d["price"]):.1f}" stroke="{col}" stroke-width="1.5" stroke-dasharray="2 3"/>' + TX(x2 + 3, y(d["price"]) + (14 if d["side"] == -1 else -4), d["label"], col)); leg.add("bms")
        elif ty == "tline" or (ty == "line"):
            x1 = xi(d, "i1") if "i1" in d else xi(dict(t=d.get("t1"))); x2 = xi(d, "i2") if "i2" in d else xi(dict(t=d.get("t2")))
            if x1 is None or x2 is None: continue
            col = d.get("color") or ("var(--buy)" if d.get("side") == 1 else "var(--sell)" if d.get("side") == -1 else "var(--acc)")
            o.append(f'<line x1="{x1:.1f}" x2="{x2:.1f}" y1="{y(d["p1"]):.1f}" y2="{y(d["p2"]):.1f}" stroke="{col}" stroke-width="2"/>' + TX(x2 - 4, y(d["p2"]) + (16 if d.get("side") == 1 else -6), d.get("label", "") + (" (steep)" if d.get("steep") else ""), col, anchor="end", bold=False)); leg.add("tline")
        elif ty == "pattern":
            ps = d["pts"]; col = "var(--buy)" if d["side"] == 1 else "var(--sell)"; ext = (lambda i: bars[i]["l"]) if d["side"] == 1 else (lambda i: bars[i]["h"])
            for q, i in enumerate(ps):
                o.append(f'<circle cx="{L+(i+.5)*cw:.1f}" cy="{y(ext(i)):.1f}" r="7" fill="none" stroke="{col}" stroke-width="2"/>')
            if inr(d["neck"]):
                xa = L + (ps[0] + .5) * cw; xb = L + (d["i_end"] + .5) * cw
                o.append(f'<line x1="{xa:.1f}" x2="{xb:.1f}" y1="{y(d["neck"]):.1f}" y2="{y(d["neck"]):.1f}" stroke="{col}" stroke-width="2" stroke-dasharray="7 4"/>' + TX(xa, y(d["neck"]) + (-6 if d["side"] == 1 else 16), d["label"], col))
            leg.add("pattern")
        elif ty == "engulf" and inr(d["price"]):
            x0 = xi(d); col = "var(--buy)" if d["side"] == 1 else "var(--sell)"; yy = y(d["price"]) + (16 if d["side"] == 1 else -10)
            o.append(TX(x0, yy, "E★" if d["at"] else "E", col, 14 if d["at"] else 11, "middle")); leg.add("engulf")
        elif ty == "marker":
            x0 = xi(d); p = d.get("price")
            if x0 is None or not inr(p): continue
            o.append(f'<text x="{x0:.1f}" y="{y(p)-8:.1f}" font-size="13" font-weight="700" text-anchor="middle" fill="var(--acc)">{E(d.get("label","▼"))}</text>')
        elif ty == "box":
            x1 = xi(dict(t=d.get("t1"))); x2 = xi(dict(t=d.get("t2")))
            if x1 is None or x2 is None: continue
            o.append(f'<rect x="{min(x1,x2):.1f}" y="{y(max(d["p1"],d["p2"])):.1f}" width="{abs(x2-x1):.1f}" height="{abs(y(d["p1"])-y(d["p2"])):.1f}" fill="var(--zone)" stroke="var(--acc)"/><text x="{min(x1,x2)+3:.1f}" y="{y(max(d["p1"],d["p2"]))+14:.1f}" font-size="12" fill="var(--acc)">{E(d.get("label",""))}</text>')
    o.append(f'<g data-legend="{",".join(sorted(leg))}"></g>')
    tz_ = dt.timezone(dt.timedelta(hours=float(card.get("tz_offset_hours", 1)))); tl_ = card.get("tz_label", "WAT")
    t0 = dt.datetime.fromtimestamp(bars[0]["t"], tz_).strftime("%d %b"); t1 = dt.datetime.fromtimestamp(bars[-1]["t"], tz_).strftime("%d %b %I:%M %p ") + tl_
    o.append(f'<text x="{L}" y="{H-6}" font-size="15" fill="var(--mute)">{E(t0)}</text><text x="{W-R}" y="{H-6}" font-size="15" text-anchor="end" fill="var(--mute)">{E(t1)} · last {len(bars)} closed {E(tf)} bars</text></svg>')
    return '<div class="chartbox">' + "".join(o) + '</div>'

def table(rows, cols):
    if not rows: return ""
    h = "".join(f"<th>{E(lab)}</th>" for _, lab in cols)
    b = "".join("<tr>" + "".join(f'<td class="{"n" if isinstance(r.get(k),(int,float)) else ""}">{fnum(r.get(k)) if isinstance(r.get(k),(int,float)) else E(r.get(k))}</td>' for k, _ in cols) + "</tr>" for r in rows)
    return f'<div class="wrap"><table><thead><tr>{h}</tr></thead><tbody>{b}</tbody></table></div>'

def ul(xs): return "<ul>" + "".join(f"<li>{E(x)}</li>" for x in xs) + "</ul>" if xs else ""
def sec(title, body): return f'<section class="card"><h2>{E(title)}</h2>{body}</section>' if body else ""

def render_card(card, candles):
    v = (card.get("verdict") or "NO TRADE").upper(); cls = "BUY" if v.startswith("BUY") else "SELL" if v.startswith("SELL") else "WAIT" if v.startswith("WAIT") else "NO"
    s = card.get("setup") or {}; w = card.get("wpsr") or {}; st = card.get("structure") or {}; cx = card.get("context") or {}
    hero = (f'<section class="card"><div class="hero"><div><h1>{E(card.get("instrument"))} · {E(card.get("command","cake"))}</h1>'
            f'<div class="sub">Generated {E(card.get("generated_wat"))} · Feed: {E(card.get("feed"))} · Last closed candle {E(card.get("last_closed_wat"))}</div></div>'
            f'<div><span class="badge {cls}">{E(v)}</span> <span class="badge NO">Grade {E(card.get("grade","-"))}</span> <span class="paper">PAPER</span></div></div>'
            f'<p>{E(card.get("summary"))}</p></section>')
    o = [hero]
    if s:
        kv = [("Setup", s.get("name")), ("Side", s.get("side")), ("Entry", s.get("entry")), ("Stop", s.get("stop"))] + [(f"TP{k+1}", t) for k, t in enumerate(s.get("tp") or [])] + [("Reward:risk", s.get("rr")), ("Lots", s.get("lots")), ("Expiry (" + card.get("tz_label", "WAT") + ")", s.get("expiry_wat") or s.get("expiry"))]
        g = '<div class="grid">' + "".join(f'<div class="kv"><b>{E(k)}</b><span>{fnum(x) if isinstance(x,(int,float)) else E(x if x not in (None,"") else "-")}</span></div>' for k, x in kv) + "</div>"
        g += (f'<p class="sub"><b>Status:</b> {E(s.get("status"))}</p>' if s.get("status") else "") + (f'<p><b>Trigger:</b> {E(s.get("trigger"))}</p>' if s.get("trigger") else "") + (f'<p class="sub">ATR check: {E(s.get("atr_check"))}</p>' if s.get("atr_check") else "") + (("<b>Management</b>" + ul(s.get("management"))) if s.get("management") else "") + (("<b>Cancelled before trigger if</b>" + ul(s.get("cancel_before"))) if s.get("cancel_before") else "")
        o.append(sec("Setup card", g))
    o.append(sec("Chart H4 (last 120 closed candles)", chart(candles, card, "H4", 120) + '<p class="sub">Drawn automatically by the tested rules: ▲▼ fractals (2 bars each side) · BMS / CHoCH = close beyond the last swing · green/red solid = up/down trendline (gentle, unbroken by closes) · circles + dashed line = M / W / H&amp;S and its neckline · E = engulfing candle, E★ = engulfing at a level · dashed grey = levels · band = WPSR zone · Entry / Stop / TP lines.</p>'))
    o.append(sec("Chart H1 (last 150 closed candles)", chart(candles, card, "H1", 150)))
    sc = card.get("scenarios") or []
    if sc: o.append(sec("Scenarios for the period (conditions, not predictions)", table(sc, [("name", "Scenario"), ("condition", "Confirms when"), ("path", "Levels in the way"), ("invalid", "Invalidated by")])))
    if card.get("notes"): o.append(sec("Notes", ul(card.get("notes"))))
    o.append(sec("Top-down sentiment", table([dict(r, bias_cls=r.get("bias")) for r in card.get("topdown", [])], [("tf", "TF"), ("bias", "Bias"), ("read", "Read")])))
    if st: o.append(sec("Structure", table([{"k": k.replace("_", " ").title(), "v": st[k]} for k in st], [("k", "Item"), ("v", "Read")])))
    o.append(sec("Levels (two above, two below, zones)", table(card.get("levels", []), [("price", "Price"), ("kind", "Kind"), ("strength", "Strength"), ("note", "Note")])))
    if w: o.append(sec("WPSR zone", '<div class="grid">' + "".join(f'<div class="kv"><b>{E(lab)}</b><span>{fnum(w.get(k)) if isinstance(w.get(k),(int,float)) else E(w.get(k) or "-")}</span></div>' for k, lab in [("fri_high","Friday high"),("fri_low","Friday low"),("fri_close","Friday close"),("zone_high","Zone high"),("zone_low","Zone low"),("type","Behaviour in play"),("direction","Range direction (context)")]) + "</div>" + (f'<p class="sub">{E(w.get("day_note"))}</p>' if w.get("day_note") else "")))
    tl = card.get("tz_label", "WAT")
    o.append(sec("Sessions (measured, " + tl + ")", table([dict(r_, window_wat=r_.get("window_wat") or r_.get("window")) for r_ in card.get("sessions", [])], [("session", "Session"), ("window_wat", "Window (" + tl + ")"), ("median", "Median range"), ("moves", "Moves?")])))
    cf = card.get("confluence", [])
    if cf:
        rows = "".join(f'<tr><td class="{"ok" if c.get("ok") is True else "x" if c.get("ok") is False else "q"}">{"✓" if c.get("ok") is True else "✗" if c.get("ok") is False else "?"}</td><td>{E(c.get("item"))}</td><td>{E(c.get("note"))}</td></tr>' for c in cf)
        n = sum(1 for c in cf if c.get("ok") is True)
        o.append(sec(f"Confluence checklist: {n} of {len(cf)}", f'<div class="wrap"><table><tbody>{rows}</tbody></table></div>'))
    tr = card.get("traps") or []; cy = st.get("cycle") if st else None
    o.append(sec("Context (reported, never scored)", (f'<p><b>Dollar index:</b> {E(cx.get("dxy"))}</p>' if cx.get("dxy") else "") + (f'<p><b>Sentiment:</b> {E(cx.get("sentiment"))}</p>' if cx.get("sentiment") else "") + (("<b>News</b>" + ul(cx.get("news"))) if cx.get("news") else "") + (("<b>Traps / inducement ignored</b>" + ul(tr)) if tr else "")))
    o.append(sec("What cancels this idea", ul(card.get("cancel"))))
    rv = card.get("review")
    if rv: o.append(sec("Weekly review", table(rv, [("card", "Card"), ("result", "Result"), ("right", "Went right"), ("wrong", "Went wrong"), ("fix", "Correction")])))
    if card.get("backtest_note"): o.append(sec("Backtest status", f'<p>{E(card["backtest_note"])}</p>'))
    return "".join(o)

def main():
    ap = argparse.ArgumentParser(); ap.add_argument("--card", action="append", required=True); ap.add_argument("--candles", action="append"); ap.add_argument("--out", required=True); a = ap.parse_args()
    cards = [json.load(open(p, encoding="utf-8")) for p in a.card]; cs = [json.load(open(p)) for p in (a.candles or [])]
    title = "TTA Cake · " + " · ".join(c.get("instrument", "") for c in cards)
    body = "".join(render_card(c, cs[i] if i < len(cs) else None) for i, c in enumerate(cards))
    page = (f'<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>{E(title)}</title><style>{CSS}</style></head>'
            f'<body><main>{body}<footer>{E(cards[0].get("brand") or "TTA Cake Setup")} · Every card is PAPER: analysis only, not a trade instruction. Prices from the feed named on each card; times in {E(cards[0].get("tz_label", "WAT"))}.</footer></main></body></html>')
    open(a.out, "w", encoding="utf-8").write(page); print("wrote", a.out, len(page), "bytes,", len(cards), "card(s)")
if __name__ == "__main__": main()
