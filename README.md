# PcJ Trading Intelligence — ICT alert scanner (engine v2.4)

Runs the plan setup from ICT_Dashboard_Prompt_v2.4 on every symbol in `symbols.txt` every
15 minutes and sends a Telegram message at two stages:

- **GET READY** — an H1 bar raided PMH/PML, PWH/PWL, PDH/PDL, the Asia range or an H1 swing,
  traded into a D1 / H4 FVG or order block, and closed back. With the bias, W1 agrees.
- **FIRED** — the 15m CHoCH closed after that raid. Entry, stop and 2R target are in the message.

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
