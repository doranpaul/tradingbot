"""Pure trading logic: indicators, signals, exits and position sizing.

Nothing in this module touches the network, so it can be unit-tested and
shared by the live bot and the backtester.
"""
from dataclasses import dataclass
from decimal import Decimal, ROUND_DOWN
from typing import Optional

import pandas as pd
import ta

# MACD needs 26 closes to warm up plus 9 for its signal line; 35 covers it.
MIN_CANDLES = 35
# Trend strategy uses a 50-period EMA plus a 20-period momentum check.
TREND_MIN_CANDLES = 60


@dataclass(frozen=True)
class StrategyParams:
    buy_score: int = 2             # enter when score >= this (score ranges -4..4)
    sell_score: int = -2           # exit on signal when score <= this
    stop_loss: float = 0.05        # exit everything if price falls this far below entry
    take_profit: float = 0.10      # exit everything if price rises this far above entry
    max_trade_fraction: float = 0.10     # one buy uses at most this share of portfolio value
    max_position_fraction: float = 0.25  # a coin never exceeds this share of portfolio value

    def validate(self) -> None:
        if not -4 <= self.sell_score < self.buy_score <= 4:
            raise ValueError("Need -4 <= SELL_SCORE < BUY_SCORE <= 4")
        for name in ("stop_loss", "take_profit", "max_trade_fraction", "max_position_fraction"):
            value = getattr(self, name)
            if not 0 < value <= 1:
                raise ValueError(f"{name} must be between 0 and 1, got {value}")


def score_closes(closes: pd.Series) -> Optional[int]:
    """Return a signal score from -4 (strongly bearish) to +4 (strongly bullish).

    Returns None when there isn't enough history for the indicators yet.
    """
    closes = pd.Series(closes, dtype=float).dropna().reset_index(drop=True)
    if len(closes) < MIN_CANDLES:
        return None

    rsi = ta.momentum.RSIIndicator(closes, window=14).rsi().iloc[-1]
    macd_diff = ta.trend.MACD(closes).macd_diff().iloc[-1]
    bands = ta.volatility.BollingerBands(closes, window=20, window_dev=2)
    upper = bands.bollinger_hband().iloc[-1]
    lower = bands.bollinger_lband().iloc[-1]
    sma = ta.trend.SMAIndicator(closes, window=20).sma_indicator().iloc[-1]
    price = closes.iloc[-1]

    if any(pd.isna(v) for v in (rsi, macd_diff, upper, lower, sma)):
        return None

    score = 0
    if rsi < 30:          # oversold
        score += 1
    elif rsi > 70:        # overbought
        score -= 1
    if macd_diff > 0:     # momentum turning up
        score += 1
    elif macd_diff < 0:
        score -= 1
    if price < lower:     # stretched below the band
        score += 1
    elif price > upper:
        score -= 1
    if price > sma:       # trend
        score += 1
    elif price < sma:
        score -= 1
    return score


def score_trend(closes: pd.Series) -> Optional[int]:
    """Trend-following score from -4 to +4.

    +2 / -2 for a fast EMA above / below a slow EMA (the trend direction),
    +1 / -1 for price above / below the slow EMA (is the trend confirmed by price),
    +1 / -1 for 20-bar momentum positive / negative (is it still moving).
    Buying only when all of these agree means fewer trades, and fewer whipsaws.
    """
    closes = pd.Series(closes, dtype=float).dropna().reset_index(drop=True)
    if len(closes) < TREND_MIN_CANDLES:
        return None

    fast = ta.trend.EMAIndicator(closes, window=20).ema_indicator().iloc[-1]
    slow = ta.trend.EMAIndicator(closes, window=50).ema_indicator().iloc[-1]
    momentum = closes.iloc[-1] - closes.iloc[-21]
    price = closes.iloc[-1]
    if any(pd.isna(v) for v in (fast, slow)):
        return None

    score = 0
    score += 2 if fast > slow else -2
    score += 1 if price > slow else -1
    score += 1 if momentum > 0 else -1
    return score


# Strategy registry. Pick one with STRATEGY in .env or --strategy in backtest.py.
SCORERS = {"vote": score_closes, "trend": score_trend}
MIN_CANDLES_BY_STRATEGY = {"vote": MIN_CANDLES, "trend": TREND_MIN_CANDLES}


def exit_reason(price: float, entry: Optional[float], score: int, params: StrategyParams) -> Optional[str]:
    """Why a held position should be closed right now, or None to keep holding."""
    if entry:
        if price <= entry * (1 - params.stop_loss):
            return "stop-loss"
        if price >= entry * (1 + params.take_profit):
            return "take-profit"
    if score <= params.sell_score:
        return "signal"
    return None


def wants_buy(score: int, params: StrategyParams) -> bool:
    return score >= params.buy_score


def buy_amount(gbp_available: float, portfolio_value: float, held_value: float, params: StrategyParams) -> float:
    """How much GBP to spend on one buy, respecting the per-trade and per-coin caps."""
    room_under_cap = params.max_position_fraction * portfolio_value - held_value
    amount = min(params.max_trade_fraction * portfolio_value, room_under_cap, gbp_available)
    return max(0.0, amount)


def floor_to(value: float, increment: str) -> str:
    """Round down to the exchange's increment so orders aren't rejected for precision."""
    inc = Decimal(increment)
    quantised = (Decimal(str(value)) / inc).to_integral_value(rounding=ROUND_DOWN) * inc
    return format(quantised, "f")
