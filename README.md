# PcJ Trading Intelligence — ICT alert scanner (engine v2.4)

Runs the plan setup from ICT_Dashboard_Prompt_v2.4 on every symbol in `symbols.txt` every
15 minutes and sends a Telegram message at two stages:

- **GET READY** — an H1 bar raided PMH/PML, PWH/PWL, PDH/PDL, the Asia range or an H1 swing,
  traded into a D1 / H4 FVG or order block, and closed back. With the bias, W1 agrees.
- **FIRED** — the 15m CHoCH closed after that raid. Entry, stop and 2R target are in the message.

Also runs the **Gate Break retest plan** (procedure v3.13, section 8B) on every symbol:

- **GATE BREAK — GET READY** — the D1 sweep bias is BEAR / BULL, an M15 close has broken the gate in
  play (PDL / PDH) and displacement reached 0.5 x ATR15. The message carries the limit at the box
  midpoint, stop beyond the swept D0 extreme + (spread + 0.5 x ATR15), TP1 = today's extreme, and TP1 in R.
- **GATE BREAK — FILLED** — the retest reached the box midpoint (the backtested entry).
- One trade per day; invalid on an M15 close beyond the opposite gate; expires 01:00 WAT.
- Zone / range-middle flags and the main bias of v3.13 are not computed here (they need the full
  analysis run). Backtest on XAUUSD: 75 trades, 64% wins, -0.7R — no validated edge.

Also runs the **TTA Cake Setup** scanner (`cake_scan.py`, Universal v3.0 section 10A), first line `🍰 [TTA CAKE]`:

| Setup | Instruments | GET READY | FIRED |
|---|---|---|---|
| S6G gold engulfing at a level, 2R | XAUUSD | an H1 candle ran into the WPSR zone edge, Friday high/low or previous-day high/low against the H4 trend (Mon-Thu, London/NY) | the H1 engulfing closed back on the right side: enter at that close |
| S1 Cake swing, 2R, BE at +1R | XAUUSD, XAGUSD, EURUSD | confirmed 3-candle H4 fractal against the trend, H4 and D1 trends agree | the 2nd or 3rd H4 candle closed beyond the candle after the fractal |
| S5 trendline bounce, 2R | XAGUSD, EURUSD | — | SETUP: first touch of a gentle H1 line with the H4 trend, stop order card (3 H1 candles); FILLED when hit |
| S2 WPSR break-and-retest | XAGUSD | an M30 close through the WPSR zone edge / Friday high-low with the H4 trend | retest held and the trigger candle closed |

Every FIRED / FILLED card is logged as a paper trade in `cake_alerts.json`; a ✅ / ➖ / ❌ message follows at target,
breakeven or stop. S6G and S1 use the prompt's `cake_test.py` code unchanged; S5 and S2 follow the run 7 rules in section 12.
Settings in `config.json` → `cake` (`paused`, `get_ready_alerts`, `equity`, `risk_pct`, `setups` → instruments).
Status from the prompt's backtests: S6G and S1 are paper candidates; S5 and S2 are not qualified (positive only on the
instruments listed). Paper only.

It only reads prices. It never places, changes or closes an order.

## Setup (once)

1. **Telegram bot.** In Telegram open `@BotFather`, send `/newbot`, copy the token. Open your new
   bot and press Start. Then open `@userinfobot` and copy your numeric Id.
2. **Secrets.** Repository → Settings → Secrets and variables → Actions → New repository secret:
   - `MT_API_KEY` — MetaTrader API key (use a READ-ONLY key)
   - `MT_ACCOUNT_ID` — the account UUID
   - `TG_BOT_TOKEN` — the BotFather token
   - `TG_CHAT_ID` — your numeric Id
3. **First run.** Actions tab → "PcJ ICT alert scan" → Run workflow. A "scanner is running"
   message should arrive within a minute. After that it runs by itself.

## Settings (`config.json`)

| Setting | Meaning |
|---|---|
| `whatsapp` | also send every alert to WhatsApp (needs the WA_PHONE and WA_APIKEY secrets) |
| `gate_break_alerts` | switch the Gate Break (v3.13 8B) alerts on / off |
| `plan_only` | true = only alerts that pass with-the-bias + W1 + D1/H4 array. false = every setup signal, tagged |
| `killzone_only` | true = only inside the London and New York AM killzones |
| `fired_alerts` / `get_ready_alerts` | switch either stage off |
| `heartbeat_hour_wat` | hour of the daily "scanner is running" message |
| `evidence` | the backtest line printed on each symbol's alerts |

Edit `symbols.txt` to add or remove markets.

## Limits

- GitHub can start scheduled runs late, usually by a few minutes.
- Schedule: every 15 minutes, every day. From Friday 22:00 to Sunday 23:00 WAT only BTCUSD is
  scanned (everything else is closed); the rest of the week all symbols are scanned.
  This repository is public, so the engine code and `state.json` (alert history) are visible;
  the keys are not, they live in encrypted secrets.
- The setup graded A on XAUUSD in-sample only, lost on GBPJPY, and is untested elsewhere.
  Alerts report the rule on closed bars; they are not advice.
- To move to a newer engine, replace `pcj_ict_engine.py` with the one extracted from that prompt.
