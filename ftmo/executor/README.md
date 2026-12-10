# PcJ FTMO executor — FTMO 1-Step $100k (reactivated 10 Dec 2026)

Places the **ICT v2.4 FIRED** signals (EURUSD, GBPUSD, AUDUSD, USDCAD, USTEC, BTCUSD; bias + killzone; 2R target; cards held
for news are never published) on your FTMO account through **your own MT5 terminal** on your Windows PC, using the official
MetaTrader5 Python package. Orders leave from your terminal and your own internet connection, as if you clicked them.
Signals: `https://raw.githubusercontent.com/viagemtravelltd-source/pcj-ict-alerts/main/ftmo/ftmo_trades.json` (updated every 15 min).

## One-time setup (Windows)
1. Install **Python 3.11+** from python.org (tick "Add Python to PATH").
2. Command Prompt: `pip install MetaTrader5`
3. Install the **FTMO MT5 terminal**, log in to the FTMO account, press **Algo Trading** (green).
   Tools → Options → Expert Advisors: tick "Allow algorithmic trading".
4. Put `ftmo_executor.py` and `executor.json` in a folder, e.g. `C:\PcJ\executor`.
5. Edit `executor.json`: `account_login` = your FTMO login number (it refuses any other account).
   Check the symbol names in MT5's Market Watch; `symbol_map` already maps USTEC → `US100.cash`.

## Run
`python ftmo_executor.py` in that folder. Keep the window and MT5 open; the PC must stay on and awake in market hours.
- Starts in **DRY RUN** (`"live": false`): it logs what it would send in `executor.log`, nothing is sent. Watch it 1–2 days.
- Then set `"live": true` and restart it.

## How it trades
- Each FIRED signal becomes a **limit order at the card's entry** (the 15-minute CHoCH close), stop and 2R target from the card,
  risk **0.5% = $500** (`rp` 0.5 × `risk_multiplier` 1.0). If price has already gone through the entry, or is more than
  1.5R away, it is skipped. Unfilled orders are deleted after 2 hours or when the card is no longer live.
- Signals older than 40 minutes are ignored.

## Guards (FTMO 1-Step: 3% daily from the midnight Prague balance, 10% max trailing the highest midnight balance)
- Daily: equity ≤ day-start balance − 2.4% of $100,000 ($2,400) → closes all PcJ trades, no new trades that day.
- Max: equity ≤ highest midnight balance − 8% of $100,000 ($8,000) → closes all PcJ trades and halts until restarted.
- Max 2% open risk, one trade per symbol, max 20 lots per order. Friday 21:45 WAT closes everything; no new orders after 18:45 WAT Friday.
- `STOP` file in the folder: no new orders. `CLOSEALL` file: closes every PcJ trade and exits.
- Only magic number 31125 is touched; your manual trades are left alone.
