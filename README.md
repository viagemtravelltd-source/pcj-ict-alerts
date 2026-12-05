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


## Procedure v3.11 scanner (`v311_scan.py`)

Runs right after the ICT scan in every 15-minute slot, on the same symbols and to the same Telegram chat and WhatsApp.
Mechanical parts of procedure v3.11: fractal trend per timeframe and conviction, section 6A support / resistance
zones (score and relative rank), PDH / PDL status, D1 range bands, and a candidate limit plan (newest H1 fair value
gap through the section 8 filters: a trigger inside a Strong / Medium zone only when that zone has been acting for
the trade (support for a buy, resistance for a sell), none in the range middle, none within 0.5 H4 ATR of an
opposing Strong zone, minimum 1.5R at TP2).
Counter-trend setups also trigger on a regular RSI(14) divergence between the last two H1 fractal swings
(backtest about breakeven, 114 trades). With-trend setups whose entry is past 50% of the last H1 swing (discount for buys, premium for sells) are
sent as "with-trend pullback" with a full exit at TP1, but only when the W1 trend agrees with D1
(otherwise logged as record only). Counter-trend setups (sweep or divergence) are sent too;
shallow with-trend and range-edge setups are record only (`alert_kinds` in config.json); the others are logged
quietly as record-only paper trades and shown in the Saturday scorecard.

Alerts: SETUP (limit plan), FILLED (paper trade logged in `v311_alerts.json`, scored 40/35/25 with breakeven after
TP1, FX closed at the Friday close), LEVEL (PDH / PDL Swept, Accepted or Failed acceptance), BREAK (H4 close through a
Strong / Medium zone), BIAS (D1 bias or conviction changed), and a Saturday paper scorecard.
Switch any of them off under `"v311"` in `config.json`. Not automated: the news sweep, the event rule and the
intermarket check. Backtests of v3.10–v3.12 on gold found no statistically real edge: paper only.
