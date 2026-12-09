"""PcJ bias table (FXStreet-style), sent as an image before the Asia, London and New York sessions.

Two "desks" side by side, like the two analysts in the FXStreet Premium table:
  ICT desk   BIAS ST = ICT engine bias (1-2 days) · BIAS LT = W1 trend (2-4 weeks)
             R1 / R2 = nearest buy-side liquidity above (PDH, PWH, PMH, Asia high) · S1 / S2 = nearest sell-side below
  v3.11 desk BIAS ST = H4 trend (1-2 days)         · BIAS LT = D1 trend (2-4 weeks)
             R1 / R2 = nearest Strong / Medium zones above (lower edge) · S1 / S2 = nearest zones below (upper edge)
  LM desk    BIAS ST = H1 market structure (engine) · BIAS LT = D1 market structure (engine)
             R1 / R2 · S1 / S2 = nearest session highs / lows (Asia, London, NY AM, NY PM — New York windows) and PDH / PDL
Built inside v311_scan from the bars it already pulls; called by its main loop at the session slots."""
import os, json, subprocess, sys, urllib.request, uuid

ORDER = ["EURUSD", "GBPUSD", "USDJPY", "AUDUSD", "GBPJPY", "USDCAD", "USDCHF", "XAUUSD", "USOIL", "USTEC", "NZDUSD", "EURAUD", "EURGBP", "BTCUSD"]
NAME = {"EURUSD": "EUR/USD", "GBPUSD": "GBP/USD", "USDJPY": "USD/JPY", "AUDUSD": "AUD/USD", "GBPJPY": "GBP/JPY", "USDCAD": "USD/CAD", "USDCHF": "USD/CHF",
        "XAUUSD": "Gold", "USOIL": "US Oil", "USTEC": "Nasdaq (USTEC)", "NZDUSD": "NZD/USD", "EURAUD": "EUR/AUD", "EURGBP": "EUR/GBP", "BTCUSD": "Bitcoin"}
SLOTS = (("pre-Asia", 19 * 60 + 45), ("pre-London", 1 * 60 + 45), ("pre-NY", 9 * 60))   # New York time: 15 min before Asia, London; 30 min before NY AM


def due(nyd):
    """Slot name if a bias table is due at New York time nyd (45-minute window), else None."""
    mm = nyd.hour * 60 + nyd.minute; wd = nyd.weekday()
    for slot, m0 in SLOTS:
        if not (m0 <= mm < m0 + 45): continue
        if slot == "pre-Asia" and wd in (4, 5): continue                       # no Asia session Friday / Saturday evening
        if slot != "pre-Asia" and wd >= 5: continue
        return slot
    return None


def session_levels(m15, now):
    """Latest Asia / London / NY AM / NY PM highs and lows (sessions.py, DST-correct) from raw M15 bars."""
    sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))          # sessions.py (moved from liquidity-map/, 09 Dec 2026)
    import sessions as SS
    bars = [dict(b, e=b["t"] + 900) for b in m15 if b["t"] + 900 <= now]
    return [(k, side, L) for k, side, L, S in SS.Book(bars, now).levels(now)]


def word(t):
    return {"bull": "BULLISH", "bullish": "BULLISH", "bear": "BEARISH", "bearish": "BEARISH"}.get(t, "NEUTRAL")


def nearest(vals, price, above, n=2):
    v = sorted({round(x, 10) for x in vals if x is not None and ((x > price) if above else (x < price))}, key=lambda x: abs(x - price))
    return (v + [None, None])[:n]


def rows(Rs, px):
    out = []
    for sym in ORDER:
        R = Rs.get(sym)
        if not R or "ict" not in R: continue
        p = R["price"]; ict = R["ict"]
        bsl = [L for k, side, L in ict["lv"] if side == "BSL"]; ssl = [L for k, side, L in ict["lv"] if side == "SSL"]
        zr = [z["lo"] for z in R["Z"] if z["rank"] in ("Strong", "Medium")]; zs = [z["hi"] for z in R["Z"] if z["rank"] in ("Strong", "Medium")]
        r1, r2 = nearest(bsl, p, True); s1, s2 = nearest(ssl, p, False); vr1, vr2 = nearest(zr, p, True); vs1, vs2 = nearest(zs, p, False)
        if vr2 is None: vr1, vr2 = nearest([z["lo"] for z in R["Z"]], p, True)        # thin side: fall back to any zone
        if vs2 is None: vs1, vs2 = nearest([z["hi"] for z in R["Z"]], p, False)
        f = lambda v: px(v) if v is not None else "–"
        lm = R.get("lm") or {}; lv = [L for k, side, L in lm.get("sess", [])] + list(lm.get("pd") or [])
        lr1, lr2 = nearest(lv, p, True); ls1, ls2 = nearest(lv, p, False)
        out.append([NAME.get(sym, sym), word(ict["bias"]["dir"]), word(ict["bias"]["w1"]), f(r1), f(r2), f(s1), f(s2),
                    word(R["tH4"]), word(R["tD"]), f(vr1), f(vr2), f(vs1), f(vs2),
                    word(lm.get("st")), word(lm.get("lt")), f(lr1), f(lr2), f(ls1), f(ls2)])
    return out


def _mpl():
    try:
        import matplotlib; return True
    except ImportError:
        r = subprocess.run([sys.executable, "-m", "pip", "install", "--quiet", "--user", "matplotlib"], capture_output=True)
        if r.returncode: return False
        import site, importlib; importlib.reload(site)
        try:
            import matplotlib; return True
        except ImportError: return False


def render(data, title, path):
    if not _mpl(): return False
    import matplotlib; matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    from matplotlib.patches import Rectangle
    hdr = [""] + ["BIAS ST", "BIAS LT", "R1", "R2", "S1", "S2"] * 3
    n = len(data) + 1; rh = 0.36; fig_h = 1.35 + rh * (n + 1) + 0.55
    fig = plt.figure(figsize=(21.5, fig_h), dpi=105); fig.patch.set_facecolor("white")
    ax = fig.add_axes([0.01, 0.55 / fig_h, 0.98, (rh * (n + 1)) / fig_h]); ax.axis("off")
    fig.text(0.5, 1 - 0.38 / fig_h, "PcJ TRADING INTELLIGENCE", ha="center", va="center", fontsize=20, fontweight="bold", color="#1f2a44")
    fig.text(0.5, 1 - 0.80 / fig_h, title, ha="center", va="center", fontsize=12, color="#c0570a")
    frac = n / (n + 1)                                                          # table uses the lower part of the axes; desk band on top
    tb = ax.table(cellText=[hdr] + data, cellLoc="center", bbox=[0, 0, 1, frac])
    tb.auto_set_font_size(False); tb.set_fontsize(10.5)
    w0, wc = 0.10, 0.05
    for (r, c), cell in tb.get_celld().items():
        cell.set_width(w0 if c == 0 else wc); cell.set_edgecolor("#d9c2a3")
        t = cell.get_text().get_text()
        if r == 0: cell.set_facecolor("#f6d9b8"); cell.get_text().set_fontweight("bold"); continue
        if c == 0: cell.set_facecolor("#fdf2e6"); cell.get_text().set_fontweight("bold")
        elif t in ("BULLISH", "BEARISH", "NEUTRAL"):
            bg, fg = {"BULLISH": ("#cfeccb", "#1b7a1b"), "BEARISH": ("#f6cccc", "#c01818"), "NEUTRAL": ("#ececec", "#555555")}[t]
            cell.set_facecolor(bg); cell.get_text().set_color(fg); cell.get_text().set_text(t + (" ▲" if t == "BULLISH" else " ▼" if t == "BEARISH" else " ▸"))
        else: cell.set_facecolor("white")
    for x0, label in ((w0, "ICT DESK"), (w0 + 6 * wc, "v3.11 DESK"), (w0 + 12 * wc, "LIQUIDITY MAP DESK")):
        ax.add_patch(Rectangle((x0, frac), 6 * wc, 1 - frac, facecolor="#f6d9b8", edgecolor="#d9c2a3", transform=ax.transAxes, clip_on=False))
        ax.text(x0 + 3 * wc, frac + (1 - frac) / 2, label, transform=ax.transAxes, ha="center", va="center", fontsize=12, fontweight="bold", color="#1f2a44")
    fig.text(0.01, 0.30 / fig_h, "ST = short-term outlook, 1–2 days · LT = long-term outlook, 2–4 weeks · ICT: ST = engine bias, LT = W1 trend, R/S = liquidity (PDH/PWH/PMH/Asia) · "
             "v3.11: ST = H4 trend, LT = D1 trend, R/S = zones · Liquidity Map: ST = H1 structure, LT = D1 structure, R/S = session highs/lows + PDH/PDL", fontsize=8.5, color="#555")
    fig.text(0.01, 0.10 / fig_h, "Rule-based, from the PcJ scanners on closed bars. Context only, not a trade signal. Not financial advice.", fontsize=8.5, color="#555")
    fig.savefig(path, dpi=105, facecolor="white"); plt.close(fig)
    return True


def send_photo(path, caption):
    tok, chat = os.environ.get("TG_BOT_TOKEN", "").strip(), os.environ.get("TG_CHAT_ID", "").strip()
    if not (tok and chat): print("--- dry run: bias table image at", path); return True
    b = "----pcj" + uuid.uuid4().hex
    body = b"".join([("--%s\r\nContent-Disposition: form-data; name=\"chat_id\"\r\n\r\n%s\r\n" % (b, chat)).encode(),
                     ("--%s\r\nContent-Disposition: form-data; name=\"caption\"\r\n\r\n%s\r\n" % (b, caption)).encode(),
                     ("--%s\r\nContent-Disposition: form-data; name=\"photo\"; filename=\"bias.png\"\r\nContent-Type: image/png\r\n\r\n" % b).encode(),
                     open(path, "rb").read(), ("\r\n--%s--\r\n" % b).encode()])
    req = urllib.request.Request("https://api.telegram.org/bot%s/sendPhoto" % tok, data=body, headers={"Content-Type": "multipart/form-data; boundary=" + b})
    try: return json.load(urllib.request.urlopen(req, timeout=60)).get("ok", False)
    except Exception as e: print("bias table send failed:", type(e).__name__); return False


def aligned_text(data, title):
    """Shortlist: instruments where all three desks agree on BIAS ST; LT agreement shown alongside."""
    a = lambda w: {"BULLISH": "▲", "BEARISH": "▼"}.get(w, "▸")
    rows = []
    for r in data:
        st = {r[1], r[7], r[13]}
        if len(st) != 1 or "NEUTRAL" in st: continue
        side = st.pop(); lt = [r[2], r[8], r[14]]
        full = all(x == side for x in lt); against = any(x not in (side, "NEUTRAL") for x in lt)
        rows.append((0 if full else 2 if against else 1, "%s %s %s · LT %s%s%s%s" % ("\U0001F7E2 BUY " if side == "BULLISH" else "\U0001F534 SELL", r[0], "⭐" if full else "",
                                                                       a(lt[0]), a(lt[1]), a(lt[2]), " (LT mixed: short-term only)" if against else "")))
    L = ["\U0001F3AF ST ALIGNED — all three systems agree (ICT · v3.11 · Liquidity Map)", title]
    L += [t for _, t in sorted(rows)] or ["none — no pair has all three short-term biases in agreement"]
    return "\n".join(L + ["⭐ = long-term agrees too. Bias context, not an entry — wait for a 🟢/🔴 order alert. Not financial advice."])


def text_fallback(data, title):
    L = ["📊 BIAS TABLE — " + title, "ICT ST/LT · v3.11 ST/LT · LM ST/LT"]
    a = lambda w: {"BULLISH": "▲", "BEARISH": "▼"}.get(w, "▸")
    for r in data:
        L.append("%s · ICT %s%s · v3.11 %s%s · LM %s%s · R1 %s S1 %s" % (r[0], a(r[1]), a(r[2]), a(r[7]), a(r[8]), a(r[13]), a(r[14]), r[3], r[5]))
    return "\n".join(L + ["Context only. Not financial advice."])
