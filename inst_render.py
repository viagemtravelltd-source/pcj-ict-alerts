#!/usr/bin/env python3
"""PcJ Institutional Analyst — dark HTML dashboard renderer (16 Dec 2026).
Usage: python3 inst_render.py inst/briefs/latest.json inst/data OUT_DIR
Writes OUT_DIR/index.html (all instruments, one tab each) and OUT_DIR/<INSTRUMENT>-<SESSION>-<TAPE_MODE>-<YYYYMMDD>.html per
instrument (the prompt's file naming). Self-contained: no scripts or fonts from the web. No credentials are read or written."""
import datetime as dt, html, json, os, sys

UTC = dt.timezone.utc
E = lambda s: html.escape("" if s is None else str(s))


def fmt(v):
    if v is None: return "–"
    if isinstance(v, str): return v
    a = abs(v); return "%.2f" % v if a >= 500 else "%.3f" % v if a >= 20 else "%.5f" % v


def pct(v): return "–" if v is None else ("%+.2f%%" % v)


CSS = """
:root{--bg:#0b0f14;--pn:#121821;--pn2:#18202b;--ln:#243041;--tx:#e6edf3;--mu:#8b98a9;--up:#2ecc71;--dn:#ff5c5c;--ac:#d4af37;--bl:#4aa3ff}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--tx);font:14px/1.45 -apple-system,Segoe UI,Roboto,Helvetica,Arial,sans-serif}
header{padding:16px 18px;border-bottom:1px solid var(--ln);display:flex;flex-wrap:wrap;gap:8px;align-items:baseline;justify-content:space-between}
h1{font-size:18px;margin:0;letter-spacing:.3px}h1 b{color:var(--ac)}.sub{color:var(--mu);font-size:12px}
nav{display:flex;gap:6px;overflow-x:auto;padding:10px 14px;border-bottom:1px solid var(--ln);position:sticky;top:0;background:var(--bg);z-index:3}
nav button{background:var(--pn);color:var(--tx);border:1px solid var(--ln);border-radius:8px;padding:7px 12px;font-weight:600;white-space:nowrap;cursor:pointer}
nav button.on{border-color:var(--ac);color:var(--ac)}nav button i{font-style:normal;margin-left:6px;font-size:11px}
main{padding:14px;max-width:1150px;margin:auto}.tab{display:none}.tab.on{display:block}
.card{background:var(--pn);border:1px solid var(--ln);border-radius:12px;padding:14px;margin-bottom:12px}
.card h2{font-size:13px;text-transform:uppercase;letter-spacing:.8px;color:var(--mu);margin:0 0 10px}
.exec{display:flex;gap:12px;align-items:center;flex-wrap:wrap}.badge{padding:4px 10px;border-radius:999px;font-weight:700;font-size:13px}
.Bullish{background:rgba(46,204,113,.15);color:var(--up)}.Bearish{background:rgba(255,92,92,.15);color:var(--dn)}.Neutral{background:rgba(139,152,169,.15);color:var(--mu)}
.big{font-size:16px;font-weight:600}.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px}
.k{background:var(--pn2);border-radius:8px;padding:8px 10px}.k span{display:block;color:var(--mu);font-size:11px}.k b{font-size:15px}
.u{color:var(--up)}.d{color:var(--dn)}table{width:100%;border-collapse:collapse;font-size:13px}th,td{text-align:left;padding:6px 8px;border-bottom:1px solid var(--ln)}
th{color:var(--mu);font-weight:600;font-size:11px;text-transform:uppercase}.R{color:var(--dn);font-weight:700}.S{color:var(--up);font-weight:700}
.two{display:grid;grid-template-columns:1fr 1fr;gap:12px}@media(max-width:760px){.two{grid-template-columns:1fr}}
.sc{border-left:4px solid var(--ln);background:var(--pn2);border-radius:8px;padding:10px 12px;margin-bottom:8px}
.sc.BUY{border-left-color:var(--up)}.sc.SELL{border-left-color:var(--dn)}.sc h3{margin:0 0 4px;font-size:14px}.sc p{margin:3px 0}
.mu{color:var(--mu)}p{margin:6px 0}ul{margin:4px 0;padding-left:18px}canvas{width:100%;height:360px;display:block;background:var(--pn2);border-radius:8px}
.tf{display:flex;gap:6px;margin-bottom:8px}.tf button{background:var(--pn2);border:1px solid var(--ln);color:var(--tx);border-radius:6px;padding:4px 10px;cursor:pointer}
.tf button.on{border-color:var(--bl);color:var(--bl)}.lg{display:flex;flex-wrap:wrap;gap:10px;font-size:11px;color:var(--mu);margin-top:6px}
.lg i{display:inline-block;width:10px;height:3px;margin-right:4px;vertical-align:middle}footer{color:var(--mu);font-size:11px;padding:16px;text-align:center}
"""

JS = r"""
function show(i){document.querySelectorAll('.tab').forEach((t,k)=>t.classList.toggle('on',k==i));document.querySelectorAll('nav button').forEach((b,k)=>b.classList.toggle('on',k==i));draw(i);}
function draw(i){const c=document.getElementById('cv'+i);if(!c)return;const D=DATA[i];const tf=c.dataset.tf||'H4';const B=(D.bars||{})[tf]||[];if(!B.length)return;
 const r=window.devicePixelRatio||1,W=c.clientWidth,H=c.clientHeight;c.width=W*r;c.height=H*r;const g=c.getContext('2d');g.scale(r,r);g.clearRect(0,0,W,H);
 const lv=D.lines||[];let lo=Math.min(...B.map(b=>b[3])),hi=Math.max(...B.map(b=>b[2]));
 lv.forEach(l=>{if(l.v>lo-(hi-lo)*.25&&l.v<hi+(hi-lo)*.25){lo=Math.min(lo,l.v);hi=Math.max(hi,l.v);}});
 const pad=(hi-lo)*.04;lo-=pad;hi+=pad;const R=70,w=(W-R-8)/B.length,y=v=>8+(H-24)*(1-(v-lo)/(hi-lo));
 g.strokeStyle='#243041';g.fillStyle='#8b98a9';g.font='10px sans-serif';for(let k=0;k<=5;k++){const v=lo+(hi-lo)*k/5;g.beginPath();g.moveTo(0,y(v));g.lineTo(W-R,y(v));g.stroke();g.fillText(fmt(v),W-R+4,y(v)+3);}
 (D.zones||[]).forEach(z=>{if(z.tf&&z.tf!==tf&&tf==='H4'&&z.tf==='H1')return;g.fillStyle=z.side==='bull'?'rgba(46,204,113,.10)':'rgba(255,92,92,.10)';const a=y(z.hi),b=y(z.lo);g.fillRect(0,a,W-R,Math.max(1,b-a));});
 B.forEach((b,k)=>{const x=k*w+w/2,up=b[4]>=b[1];g.strokeStyle=g.fillStyle=up?'#2ecc71':'#ff5c5c';g.beginPath();g.moveTo(x,y(b[2]));g.lineTo(x,y(b[3]));g.stroke();
  const t=y(Math.max(b[1],b[4])),bt=y(Math.min(b[1],b[4]));g.fillRect(x-Math.max(1,w*.35),t,Math.max(2,w*.7),Math.max(1,bt-t));});
 let last=-99;lv.filter(l=>l.v>=lo&&l.v<=hi).sort((a,b)=>b.v-a.v).forEach(l=>{g.strokeStyle=l.c;g.setLineDash(l.dash?[5,4]:[]);g.lineWidth=l.w||1;g.beginPath();g.moveTo(0,y(l.v));g.lineTo(W-R,y(l.v));g.stroke();g.setLineDash([]);g.lineWidth=1;
  let ty=Math.max(y(l.v)-3,last+11);last=ty;const tx=l.t+' '+fmt(l.v),tw=g.measureText(tx).width;g.fillStyle='rgba(18,24,33,.85)';g.fillRect(2,ty-9,tw+4,11);g.fillStyle=l.c;g.fillText(tx,4,ty);});
 const p=D.price;if(p){g.fillStyle='#d4af37';g.fillRect(W-R,y(p)-7,R,14);g.fillStyle='#0b0f14';g.fillText(fmt(p),W-R+4,y(p)+3);}
}
function fmt(v){const a=Math.abs(v);return a>=500?v.toFixed(2):a>=20?v.toFixed(3):v.toFixed(5);}
function tf(i,t,el){const c=document.getElementById('cv'+i);c.dataset.tf=t;el.parentNode.querySelectorAll('button').forEach(b=>b.classList.toggle('on',b===el));draw(i);}
window.addEventListener('resize',()=>{document.querySelectorAll('.tab').forEach((t,k)=>{if(t.classList.contains('on'))draw(k);});});
show(0);
"""


def lines_for(it, D):
    L = []
    for lv in it.get("levels", []):
        try: v = float(str(lv.get("level")).replace(",", ""))
        except Exception: continue
        L.append(dict(v=v, t=lv.get("type", ""), c="#ff8a8a" if str(lv.get("type", "")).upper().startswith("R") else "#7ee2a8", dash=True))
    for s in it.get("scenarios", [])[:1]:                                   # scenario A on the chart
        for k, c, w in (("entry", "#4aa3ff", 2), ("stop", "#ff5c5c", 2), ("t1", "#2ecc71", 2), ("t2", "#2ecc71", 1)):
            try: L.append(dict(v=float(str(s.get(k)).replace(",", "")), t="A " + k.upper(), c=c, w=w))
            except Exception: pass
    return L


def tab(i, it, D, B):
    lv = D.get("levels", {}); t = D.get("today", {}); pf = D.get("perf", {}); at = D.get("atr", {}); sm = D.get("sma", {}); rs = D.get("rsi", {})
    cls = lambda v: "u" if (v or 0) > 0 else "d" if (v or 0) < 0 else ""
    ctx = it.get("context", {})
    rows = "".join("<tr><td class='%s'>%s</td><td><b>%s</b></td><td>%s</td><td>%s</td></tr>" % (
        "R" if str(x.get("type", "")).upper().startswith("R") else "S", E(x.get("type")), E(fmt(x.get("level"))), E(x.get("confluence")), E(x.get("strength")))
        for x in it.get("levels", []))
    scs = "".join("""<div class='sc %s'><h3>%s · %s (%s%%) — %s</h3>
<p><b>Entry trigger:</b> %s</p><p><b>Entry</b> %s · <b>Stop</b> %s · <b>T1</b> %s · <b>T2</b> %s · <b>RR</b> %s</p>
<p class='mu'><b>Invalidation:</b> %s</p>%s</div>""" % (E(s.get("side")), E(s.get("name")), E(s.get("label", "")), E(s.get("prob")), E(s.get("side")),
        E(s.get("trigger_text")), E(s.get("entry")), E(s.get("stop")), E(s.get("t1")), E(s.get("t2")), E(s.get("rr")), E(s.get("invalidation")),
        ("<p>%s</p>" % E(s.get("note"))) if s.get("note") else "") for s in it.get("scenarios", []))
    li = lambda xs: "<ul>%s</ul>" % "".join("<li>%s</li>" % E(x) for x in (xs if isinstance(xs, list) else [xs]) if x)
    mtf = it.get("mtf", {}); liq = it.get("liquidity", {}); fu = it.get("fundamentals", {}); ex = it.get("execution", {})
    return f"""<section class='tab' id='t{i}'>
<div class='card'><h2>1 · Executive summary</h2><div class='exec'><span class='badge {E(it.get("bias", "Neutral"))}'>{E(it.get("bias"))}</span>
<span class='big'>{E(it.get("summary"))}</span></div><p class='mu'>Key level {E(it.get("key_level"))} · {E(it.get("file", ""))}</p></div>
<div class='card'><h2>2 · Market context</h2><div class='grid'>
<div class='k'><span>Price ({E(D.get("feed", "feed"))})</span><b>{fmt(D.get("price"))}</b></div>
<div class='k'><span>Open / High / Low</span><b>{fmt(t.get("open"))} / {fmt(t.get("high"))} / {fmt(t.get("low"))}</b></div>
<div class='k'><span>Prev close</span><b>{fmt(t.get("prev_close"))}</b></div>
<div class='k'><span>5D</span><b class='{cls(pf.get("d5"))}'>{pct(pf.get("d5"))}</b></div><div class='k'><span>1M</span><b class='{cls(pf.get("m1"))}'>{pct(pf.get("m1"))}</b></div>
<div class='k'><span>YTD</span><b class='{cls(pf.get("ytd"))}'>{pct(pf.get("ytd"))}</b></div><div class='k'><span>1Y</span><b class='{cls(pf.get("y1"))}'>{pct(pf.get("y1"))}</b></div>
<div class='k'><span>ATR D1 / ATR%</span><b>{('%.4g' % at['d1']) if at.get('d1') else '–'} / {E(at.get("d1_pct"))}%</b></div></div><p>{E(ctx.get("volatility", ""))}</p></div>
<div class='card'><h2>3 · Multi-timeframe technicals</h2><div class='tf'><button class='on' onclick="tf({i},'H4',this)">H4</button><button onclick="tf({i},'H1',this)">H1</button><button onclick="tf({i},'D1',this)">D1</button></div>
<canvas id='cv{i}' data-tf='H4'></canvas><div class='lg'><span><i style='background:#ff8a8a'></i>resistance</span><span><i style='background:#7ee2a8'></i>support</span>
<span><i style='background:#4aa3ff'></i>scenario A entry</span><span><i style='background:#ff5c5c'></i>stop</span><span><i style='background:#2ecc71'></i>targets</span><span>shaded: FVG / order blocks</span></div>
<div class='two' style='margin-top:10px'><div><p><b>Monthly / Weekly:</b> {E(mtf.get("monthly_weekly"))}</p><p><b>Daily:</b> {E(mtf.get("daily"))}</p></div>
<div><p><b>H4 / H1:</b> {E(mtf.get("h4_h1"))}</p><p class='mu'>SMA 50/100/200: {fmt(sm.get("d50"))} / {fmt(sm.get("d100"))} / {fmt(sm.get("d200"))} · RSI D1 {E(round(rs.get("d1") or 0, 1))} · H4 {E(round(rs.get("h4") or 0, 1))}</p></div></div></div>
<div class='card'><h2>4 · Key levels matrix</h2><table><tr><th>Type</th><th>Level</th><th>Confluence</th><th>Strength</th></tr>{rows}</table></div>
<div class='two'><div class='card'><h2>5 · Liquidity &amp; flow</h2><p><b>Stops:</b></p>{li(liq.get("stops"))}<p><b>COT / sentiment:</b> {E(liq.get("sentiment"))}</p></div>
<div class='card'><h2>6 · Fundamental drivers</h2><p><b>Central banks:</b> {E(fu.get("central_banks"))}</p><p><b>Commodities:</b> {E(fu.get("commodities"))}</p><p><b>Risk:</b> {E(fu.get("risk"))}</p></div></div>
<div class='card'><h2>7 · Three scenarios with invalidation</h2>{scs}</div>
<div class='card'><h2>8 · Execution notes</h2><p><b>Best session:</b> {E(ex.get("session"))}</p><p><b>What NOT to do:</b></p>{li(ex.get("avoid"))}</div>
<div class='card mu'><h2>9 · Risk disclaimer</h2>Not financial advice. Feed: {E(D.get("feed"))} · last closed H1 {E(D.get("last_h1_closed"))} · data {E(D.get("updated_utc"))}.</div>
</section>"""


def page(title, sub, items, datas, B):
    nav = "".join("<button onclick='show(%d)'>%s<i class='%s'>%s</i></button>" % (i, E(it["sym"]), {"Bullish": "u", "Bearish": "d"}.get(it.get("bias"), "mu"),
                  {"Bullish": "▲", "Bearish": "▼"}.get(it.get("bias"), "■")) for i, it in enumerate(items))
    tabs = "".join(tab(i, it, datas[i], B) for i, it in enumerate(items))
    js_data = [dict(bars=d.get("bars", {}), price=d.get("price"), lines=lines_for(it, d),
                    zones=[dict(tf=z["tf"], side=z["side"], lo=z["lo"], hi=z["hi"]) for z in d.get("fvg", []) + d.get("order_blocks", [])])
               for it, d in zip(items, datas)]
    return f"""<!DOCTYPE html><html lang='en'><head><meta charset='utf-8'><meta name='viewport' content='width=device-width,initial-scale=1'>
<title>{E(title)}</title><meta name='claude:search' content='A dark institutional trading desk dashboard with one tab per instrument: bias, market context, candlestick chart with key levels, levels matrix, liquidity, fundamentals, three scenarios with triggers and invalidation, and execution notes. Similar to a bank FX morning note.'><style>{CSS}</style></head><body><header><h1><b>PcJ</b> Institutional Desk — {E(title)}</h1><div class='sub'>{E(sub)}</div></header>
<nav>{nav}</nav><main>{tabs}</main><footer>Senior institutional FX analyst view · closed candles only · not financial advice</footer>
<script>const DATA={json.dumps(js_data, separators=(",", ":"))};{JS}</script></body></html>"""


def main():
    bp, dd, out = sys.argv[1], sys.argv[2], sys.argv[3]
    B = json.load(open(bp)); os.makedirs(out, exist_ok=True)
    items = B.get("items", []); datas = []
    for it in items:
        try: datas.append(json.load(open(os.path.join(dd, it["sym"] + ".json"))))
        except Exception: datas.append({})
    gen = dt.datetime.fromtimestamp(B.get("generated", 0) + 3600, UTC).strftime("%a %d %b %Y %H:%M WAT")
    title = B.get("title", "Institutional brief"); sub = "Generated %s · %s" % (gen, B.get("kind", ""))
    open(os.path.join(out, "index.html"), "w").write(page(title, sub, items, datas, B))
    for it, d in zip(items, datas):
        if it.get("file"): open(os.path.join(out, it["file"]), "w").write(page(title + " — " + it["sym"], sub, [it], [d], B))
    print("rendered", len(items), "->", out)


if __name__ == "__main__":
    main()
