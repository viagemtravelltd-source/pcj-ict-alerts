# PcJ Institutional Desk: brief runbook (for the scheduled Claude runs)

Keyless by design. This file holds no credentials, and a run never needs any. Prices come from `inst/data/<SYM>.json`, which the
GitHub Actions scanner (`inst_scan.py`) writes from the MetaTrader feed every 15 minutes on weekdays. Never ask for, look for,
print or store an API key, token, login or account number.

Instruments: XAUUSD, USTEC, GBPJPY, EURUSD, USOIL. The list is in config.json `institutional.symbols`.
Editions (`kind`):
- `london`: Mon–Fri around 07:00 WAT.
- `ny`: Mon–Fri around 12:30 WAT.
- `weekly`: Sunday evening. Uses Friday's closing data and scenarios for the week ahead.

## The analyst brief (per instrument)

You are a senior institutional FX analyst at a Tier-1 bank. Analyse each instrument at its current price from `inst/data`. Use
closed candles only. Never estimate prices from memory: every price, level and percentage comes from the data file.
Use web search (several searches; never from memory) for the context in sections 5–6: central banks, data calendar, commodity
drivers and risk sentiment. Use TradingView, FXStreet, UOB and DailyForex for context and bank views only, never for prices.
Prefer official sources (Fed, ECB, BoE, BoJ, BLS, ONS, EIA), then wires and established desks.

1. EXECUTIVE SUMMARY: one-sentence bias (Bullish / Bearish / Neutral) and the key level.
2. MARKET CONTEXT: price vs open / high / low / previous close; performance 5D, 1M, YTD, 1Y; volatility state (ATR, ATR%).
3. MULTI-TIMEFRAME TECHNICALS:
   - Monthly / Weekly: major trend and key S/R.
   - Daily: structure, 50/100/200 SMA, Fibonacci levels, RSI.
   - H4 / H1: intraday structure, liquidity sweeps, order blocks, FVGs.
4. KEY LEVELS MATRIX: 3 resistance and 3 support levels, each with type, level, confluence and strength.
5. LIQUIDITY & FLOW: where the stops are (above swing highs and equal highs, below swing lows and equal lows, at round numbers),
   with the actual levels. COT or risk-sentiment proxy (say plainly when COT was not checked).
6. FUNDAMENTAL DRIVERS:
   - The two central banks behind the pair: stance, next meeting, rate path.
   - The commodities that drive it (say "none material" if none).
   - Risk: DXY, plus the data and risk drivers specific to the instrument.
7. THREE SCENARIOS WITH INVALIDATION:
   - A: main (60%)
   - B: alternative (30%)
   - C: black swan (10%)
   Each has an entry trigger, entry, stop, T1, T2, RR and invalidation.
8. EXECUTION NOTES: the best session in WAT, and what NOT to do at this level.
9. Not financial advice.

## Scenario triggers (they become live Telegram alerts)

`inst_scan.py` checks every trigger on closed candles after the brief and fires once per scenario, on a CROSS. So:
- `trigger` = `{"tf": "H1" | "M15" | "H4", "cond": "close_above" | "close_below" | "touch_above" | "touch_below", "level": number}`.
- The level must be on the far side of the current price: above the price for `*_above`, below for `*_below`. A trigger that
  is already true when the brief is written never fires.
- Use `touch_*` for "sell / buy the retest of a zone" (the card says: wait for an M15 rejection). Use `close_*` for breakouts.
- `entry`, `stop`, `t1`, `t2` and `invalidation_level` are numbers. `rr` is text such as "T1 2.1R · T2 3.3R", computed as
  |target − entry| / |entry − stop|. A setup whose T1 is below 1R needs a reason in `note`.
- Scenarios stay live until the next brief replaces `latest.json`.

## latest.json schema (`inst/briefs/latest.json`)

```
{"id": "inst-<YYYYMMDD>-<kind>", "kind": "london|ny|weekly", "title": "London brief | New York brief | Weekly brief",
 "generated": <unix seconds now>, "link": "https://claude.ai/artifact/91t3c8e7MF2v5uDbBu6oSj",
 "items": [{"sym": "XAUUSD", "bias": "Bullish|Bearish|Neutral", "key_level": "text", "summary": "one sentence",
   "file": "<INSTRUMENT>-<SESSION>-<TAPE_MODE>-<YYYYMMDD>.html",
   "context": {"volatility": "text"},
   "mtf": {"monthly_weekly": "text", "daily": "text", "h4_h1": "text"},
   "levels": [{"type": "R1|R2|R3|S1|S2|S3", "level": number, "confluence": "text", "strength": "Strong|Medium|Weak"}],
   "liquidity": {"stops": ["text", ...], "sentiment": "text"},
   "fundamentals": {"central_banks": "text", "commodities": "text", "risk": "text"},
   "scenarios": [{"name": "A", "label": "short", "prob": 60, "side": "BUY|SELL", "trigger_text": "text",
                  "trigger": {...}, "entry": n, "stop": n, "t1": n, "t2": n, "rr": "text",
                  "invalidation": "text", "invalidation_level": n, "note": "optional"}, B (30), C (10)],
   "execution": {"session": "text", "avoid": ["text", ...]}}]}
```

File name fields:
- `SESSION` = the session open at the last closed H1 candle (UTC): ASIA 00–07, LONDON 07–12, NY 12–21, OFF otherwise.
- `TAPE_MODE` = TREND (D1 and H4 structure aligned), RANGE (price rotating between key levels) or BREAKOUT (a closed candle
  beyond a key level with ATR expanding).
- `YYYYMMDD` = the UTC date of the last closed candle.

## Steps for a run

1. Repository: call add_repo with owner `viagemtravelltd-source`, repo `pcj-ict-alerts`, access `push`, and clone as its answer
   says. Work in that clone.
2. Fresh data (london / ny only):
   - Write the UTC time to `inst/now_request.txt`, commit only that file ("inst: data refresh"), then pull --rebase and push.
   - Poll `git pull` every 20 s for up to 4 min, until every `inst/data/<SYM>.json` has `updated` within the last 10 minutes.
   - If the data is still stale, go on with what is there and say so in the summary.
   - Weekly: use the data as it is (Friday close).
3. Read the five data files. Leave out the "bars" arrays when you print them, because they are long. Run the web research.
4. Write `inst/briefs/latest.json` (schema above). Check that it parses, and that each trigger sits on the right side of the price.
5. Render the dashboard:
   - Run `python3 inst_render.py inst/briefs/latest.json inst/data /tmp/inst_out`.
   - Pre-delivery check: `grep -E "mt5api_|eyJhbGci|apikey|login [0-9]{6,}"` on the output must find nothing.
   - Publish `/tmp/inst_out/index.html` to the artifact with slug `40e8911b-fe35-4af5-ac91-bcbb9176af14`: get_artifact for its
     live version, then publish_files with slug, base_version, mode "patch" and files `[{"as": "index.html", "path": ...}]`.
   - On a version conflict, call get_artifact again and retry once. Never change its title or create a new artifact.
6. Deliver:
   - Write the UTC time to `inst/now_request.txt` again. This makes the scanner send the brief to PcJ's Telegram within about 1
     minute; the 15-minute loop also sends it.
   - Commit only `inst/briefs/latest.json` and `inst/now_request.txt` ("inst: <kind> brief <date>"), then pull --rebase and push
     (up to 3 tries).
   - Never commit anything else, never send Telegram messages yourself, never touch other files.
7. Reply in at most 8 lines: each instrument's bias and scenario A trigger, and anything that went wrong.

Rules: scenarios are conditional, never predictions; the brief never places a trade. Not financial advice.
