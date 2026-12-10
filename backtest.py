"""Backtest the same strategy the live bot uses, on a CSV of candles.

Usage:
    python backtest.py historical_data_BTC.csv --cash 1000 --fee 0.006

The CSV needs a date (or timestamp) column and a close column. Column names are
matched case-insensitively and the Alpha Vantage style ("4. close") is accepted.

Simplifications, so read the numbers with these in mind:
  * Fills happen at the bar's close price, not the next bar's open.
  * Stop-loss and take-profit are checked on closes, not intrabar highs and lows.
  * One position at a time per product, the same as the live bot.
"""
import argparse

import pandas as pd

from strategy import MIN_CANDLES_BY_STRATEGY, SCORERS, StrategyParams, buy_amount, exit_reason, wants_buy


def load_closes(path: str) -> pd.Series:
    df = pd.read_csv(path)
    df.columns = [c.strip().lower() for c in df.columns]
    close_col = next((c for c in df.columns if c in ("close", "4. close")), None)
    if close_col is None:
        raise ValueError("CSV needs a 'close' column")
    time_col = next((c for c in df.columns if c in ("date", "timestamp", "time")), None)
    if time_col:
        df = df.sort_values(time_col)
    return df[close_col].astype(float).reset_index(drop=True)


def backtest(closes: pd.Series, cash: float, fee: float, params: StrategyParams, strategy: str = "trend") -> dict:
    scorer = SCORERS[strategy]
    warmup = MIN_CANDLES_BY_STRATEGY[strategy]
    gbp = cash
    qty = 0.0
    entry = None
    trades = []      # one dict per completed round trip
    cost_basis = 0.0
    equity_curve = []

    for i in range(warmup, len(closes)):
        price = float(closes.iloc[i])
        window = closes.iloc[: i + 1]
        score = scorer(window)
        if score is None:
            continue

        held_value = qty * price
        if qty > 0:
            reason = exit_reason(price, entry, score, params)
            if reason:
                proceeds = qty * price * (1 - fee)
                gbp += proceeds
                trades.append({"pnl": proceeds - cost_basis, "reason": reason})
                qty, entry, cost_basis = 0.0, None, 0.0
                held_value = 0.0
        elif wants_buy(score, params):
            portfolio_value = gbp
            amount = buy_amount(gbp, portfolio_value, held_value, params)
            if amount > 0:
                qty = amount * (1 - fee) / price
                gbp -= amount
                entry = price
                cost_basis = amount

        equity_curve.append(gbp + qty * price)

    if qty > 0:  # mark any open position to the last price
        last = float(closes.iloc[-1])
        equity_curve.append(gbp + qty * last)

    equity = pd.Series(equity_curve) if equity_curve else pd.Series([cash])
    running_max = equity.cummax()
    max_drawdown = float(((equity - running_max) / running_max).min())
    wins = [t for t in trades if t["pnl"] > 0]
    return {
        "start": cash,
        "end": float(equity.iloc[-1]),
        "return_pct": (float(equity.iloc[-1]) / cash - 1) * 100,
        "max_drawdown_pct": max_drawdown * 100,
        "round_trips": len(trades),
        "win_rate_pct": (len(wins) / len(trades) * 100) if trades else 0.0,
        "stop_losses": sum(t["reason"] == "stop-loss" for t in trades),
        "take_profits": sum(t["reason"] == "take-profit" for t in trades),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("csv")
    parser.add_argument("--cash", type=float, default=1000.0)
    parser.add_argument("--fee", type=float, default=0.006, help="fee per side, e.g. 0.006 = 0.6%%")
    parser.add_argument("--strategy", choices=sorted(SCORERS), default="trend")
    parser.add_argument("--buy-score", type=int, default=2)
    parser.add_argument("--sell-score", type=int, default=-2)
    parser.add_argument("--stop-loss", type=float, default=0.05)
    parser.add_argument("--take-profit", type=float, default=0.10)
    parser.add_argument("--max-trade-fraction", type=float, default=0.10)
    parser.add_argument("--max-position-fraction", type=float, default=0.25)
    args = parser.parse_args()

    params = StrategyParams(
        buy_score=args.buy_score,
        sell_score=args.sell_score,
        stop_loss=args.stop_loss,
        take_profit=args.take_profit,
        max_trade_fraction=args.max_trade_fraction,
        max_position_fraction=args.max_position_fraction,
    )
    params.validate()

    closes = load_closes(args.csv)
    result = backtest(closes, args.cash, args.fee, params, args.strategy)
    for key, value in result.items():
        print(f"{key:>18}: {value:,.2f}" if isinstance(value, float) else f"{key:>18}: {value}")


if __name__ == "__main__":
    main()
