# PcJ Liquidity Map — 28 FX pairs + BTCUSD, Telegram alerts

Scans the 28 FX pairs and BTCUSD every 15 minutes (BTCUSD alone on the weekend) on GitHub Actions with the rules of Liquidity Map prompt v1.5 and posts every alert to two Telegram chats: the Liquidity Map bot (`LM_TG_TOKEN` / `LM_TG_CHAT_ID`) and the ICT bot (`TG_BOT_TOKEN` / `TG_CHAT_ID`).

## What it sends

- **Signal alerts** — a setup that triggered in the last 45 minutes and passes every gate:
  - Setup A (sweep and reversal): an H1 sweep of a mapped level, then an M15 CHoCH, with TP1 at least 1.5R.
  - Setup C (Money Candle): an H4 C1 · C2 · C3 at a mapped level, with the D1 trend agreeing.
  - Plus, for both: at least 6 of 9 confluences, spread no more than 20% of the stop, status not NOT SUPPORTED, and not after 12:00 New York time on Friday.
- **Top-5 watchlist** — twice a day: before London (about 07:45 WAT in winter) and before New York AM (about 14:15 WAT in winter). You can also send it from the Actions tab at any time.
- Every alert says PAPER: no pair is cleared for real money yet.

## Files

```
.github/workflows/liquidity-map.yml
liquidity-map/lm_scan.py
pcj_ict_engine.py                    (engine v2.4 at the repo root, shared with the ICT scanner)
liquidity-map/state/sent.json        (starts as {} — remembers sent alerts)
```

## Setup (phone) — uses your existing ICT bot and chat

No new secrets: the workflow reads the ones the ICT scanner already uses (`MT_API_KEY`, `MT_ACCOUNT_ID`, `TG_BOT_TOKEN`, `TG_CHAT_ID`). Liquidity Map messages start with "PcJ LIQUIDITY MAP", so you can tell them from the ICT alerts in the same chat.

1. In pcj-ict-alerts on github.com: *Add file → Create new file*, type `.github/workflows/liquidity-map.yml` as the name, paste the file, *Commit*.
2. Same way, create `liquidity-map/lm_scan.py` (paste) and `liquidity-map/state/sent.json` (content: `{}`).
3. (Not needed: the scanner uses the repo's existing `pcj_ict_engine.py`.)
4. Optional: *Settings → Secrets and variables → Actions → Variables* → `LM_BALANCE` = your balance, for lot sizes.
5. Test: *Actions → PcJ Liquidity Map alerts → Run workflow*, tick "Send the Top-5 watchlist now". It should reach your existing Telegram chat within a few minutes.

**Moving to a separate channel later:** create a new bot and channel, then add two secrets, `LM_TG_TOKEN` and `LM_TG_CHAT_ID`. The workflow switches to them automatically; nothing else changes.

If the "Remember which alerts were sent" step fails with a permission error: *Settings → Actions → General → Workflow permissions → Read and write*.

## Notes

- Read-only: the scanner only calls GET endpoints. The key in your other prompts still has trading rights — a read-only key is safer here.
- GitHub can delay scheduled runs by 5–20 minutes at busy times; signals stay valid for 45 minutes.
- Not covered automatically: the news embargo (30 minutes around high-impact releases). Check the calendar before acting.
