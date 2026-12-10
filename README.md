# Coinbase trading bot

A rewrite of the original `base_bot2.py`. Strategy logic lives in `strategy.py`, which is shared by the live bot (`bot.py`) and the backtester (`backtest.py`).

## Setup

    python -m venv venv
    source venv/bin/activate
    pip install -r requirements.txt
    cp .env.example .env     # then fill in your keys

## Run

Paper mode is the default (`DRY_RUN=true`). The bot logs what it would buy or sell and places no orders.

    python bot.py

Set `DRY_RUN=false` only after you've watched the dry-run log and are satisfied with its decisions.

## Strategies

Set `STRATEGY` in `.env` (or `--strategy` in the backtester):

- `trend` (default): buys when a 20-bar EMA is above a 50-bar EMA, price is above the 50-bar EMA, and 20-bar momentum is positive. Exits on stop-loss, take-profit, or a bearish reading.
- `vote`: the original indicator-vote strategy (RSI, MACD, Bollinger Bands, SMA). Kept for comparison.

### Results so far

On `historical_data_BTC.csv` (366 daily bars, 2021), with default settings and no tuning:

| Strategy | Return (fees included) | Max drawdown | Round trips |
|---|---|---|---|
| Buy and hold (100%) | +57.3% | n/a | 1 |
| `trend` | -0.9% | -4.2% | 17 |
| `vote` | -2.4% | -7.7% | 20 |

Neither strategy beat buy-and-hold on this data. The position caps mean the bot is mostly in cash (at most 25% of portfolio value per coin), so it can't capture much of a rise. Treat these numbers as a sanity check, not evidence of an edge. Before trusting either strategy, test it on several years of data across several coins, using walk-forward testing, with realistic fees and slippage.

## Backtest

    python backtest.py historical_data_BTC.csv --cash 1000 --fee 0.006

The backtester uses the same scoring and exit rules as the live bot. It fills at bar closes and ignores slippage, so treat its results as a rough guide.

## Tests

    pip install pytest
    pytest -q

## What changed from `base_bot2.py`

- **No secrets in code.** Keys come from `.env`.
- **Paper mode by default.**
- **Stop-loss and take-profit work.** The old code called `.get()` on SDK response objects, which don't have that method, so the entry price was never saved. Responses are now read with `[]`.
- **Exits close the whole position.** The old code sold only a score-sized fraction.
- **Candles over REST**, not WebSocket ticks collected for one minute out of every six.
- **Order sizes use the exchange's own increments and minimums** (from `get_product`), not hardcoded numbers. Buy minimums are in GBP and sell minimums are in coin.
- **Position caps.** A coin is never bought above `MAX_POSITION_FRACTION` of portfolio value, and the bot never adds to an open position.
- **No forced £1 buys.**
- **Persistent entry prices** in `bot_state.json`, written atomically.
- **Errors are logged and the loop continues.** A failed cycle doesn't stop the bot.
- **Graceful shutdown** wakes the loop immediately instead of waiting up to five minutes.

## Known limits

- The bot holds at most one buy per coin and doesn't average down.
- Entry prices come from the order's average fill price. If that lookup fails, the last price is used instead, and a warning is logged.
- The backtest CSV is daily data, but the live bot runs on five-minute candles. Backtest on candles at the same timeframe before trusting it.
- Exits are checked on closes, not intrabar, so a fast spike through a stop may not be caught in backtests.
