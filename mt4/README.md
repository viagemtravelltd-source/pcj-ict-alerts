# PcJ_Levels — MT4 drawing EA

Draws the PcJ scanners' levels and setups on a live MT4 chart. **It never opens, changes or closes a trade.**

## Install (once)
1. MT4: **File → Open Data Folder → MQL4 → Experts**, copy `PcJ_Levels.mq4` there.
2. MT4: **Tools → Options → Expert Advisors** → tick **Allow WebRequest for listed URL** → add `https://raw.githubusercontent.com` → OK.
3. In the Navigator, right-click **Expert Advisors → Refresh** (MT4 compiles the file).
4. Drag **PcJ_Levels** onto a chart (e.g. XAUUSD, any timeframe; M15 or H1 is best). AutoTrading is not needed.

## Use
- Buttons at the top left switch each layer on / off (remembered per symbol):
  Sessions · HTF lvls · Arrays · v3.11 zn · v3.11 PD · WEIGHTY · v3.11 · ICT · LM · Panel
- The chart symbol is recognised with or without a broker suffix (XAUUSDm, XAUUSD.r, GOLD, NAS100, …); set `SymbolOverride` if not.
- Prices are your broker's live ticks; the levels come from the scanners and refresh every 15 minutes (the EA re-reads every minute).
- One EA per chart: put it on a chart without a trading EA.

## Layers
| Button | What it draws |
|---|---|
| Sessions | Asia, London, NY AM, NY PM highs / lows (blue dashed) |
| HTF lvls | PDH/PDL, PWH/PWL, PMH/PML, Asia, H1 swings (gold dotted) |
| Arrays | ICT D1 / H4 order blocks and FVGs (green = bullish, red = bearish boxes) |
| v3.11 zn | v3.11 support / resistance zones |
| v3.11 PD | v3.11 PDH / PDL with status |
| WEIGHTY | WEIGHTY gold trades: entry (magenta), stop (red), TP (green) |
| v3.11 | v3.11 setups pending / waiting for confirmation / open |
| ICT | ICT FIRED (killzone + bias) and gold sweep entries |
| LM | Liquidity Map setups (Dayo's scanner) |
| Panel | bias of each system, WEIGHTY status, update time |
