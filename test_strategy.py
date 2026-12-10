"""Offline tests for the pure strategy logic. Run with: pytest -q"""
import numpy as np
import pandas as pd
import pytest

from strategy import (
    MIN_CANDLES,
    StrategyParams,
    buy_amount,
    exit_reason,
    floor_to,
    score_closes,
    wants_buy,
)

PARAMS = StrategyParams(buy_score=2, sell_score=-2, stop_loss=0.05, take_profit=0.10,
                        max_trade_fraction=0.10, max_position_fraction=0.25)


def test_score_returns_none_without_enough_history():
    assert score_closes(pd.Series([100.0] * (MIN_CANDLES - 1))) is None


def test_score_stays_in_range_on_random_walk():
    rng = np.random.default_rng(0)
    closes = pd.Series(100 * np.exp(np.cumsum(rng.normal(0, 0.01, 300))))
    for end in range(MIN_CANDLES, len(closes), 17):
        score = score_closes(closes.iloc[:end])
        assert score is not None and -4 <= score <= 4


def test_score_is_bullish_after_a_steady_rise_and_bearish_after_a_steady_fall():
    up = pd.Series(np.linspace(100, 200, 80))
    down = pd.Series(np.linspace(200, 100, 80))
    assert score_closes(up) > 0
    assert score_closes(down) < 0


def test_stop_loss_fires_below_entry():
    assert exit_reason(94.0, 100.0, 0, PARAMS) == "stop-loss"


def test_take_profit_fires_above_entry():
    assert exit_reason(111.0, 100.0, 0, PARAMS) == "take-profit"


def test_bearish_signal_exits_when_price_is_between_the_limits():
    assert exit_reason(100.0, 100.0, -2, PARAMS) == "signal"


def test_holds_when_nothing_triggers():
    assert exit_reason(102.0, 100.0, 0, PARAMS) is None


def test_no_entry_price_means_no_stop_or_target():
    assert exit_reason(10.0, None, 0, PARAMS) is None


def test_buy_threshold():
    assert wants_buy(2, PARAMS)
    assert not wants_buy(1, PARAMS)


def test_buy_amount_respects_per_trade_cap():
    # 10% of 1000 portfolio is 100; cash and position room are not binding.
    assert buy_amount(gbp_available=500, portfolio_value=1000, held_value=0, params=PARAMS) == pytest.approx(100)


def test_buy_amount_respects_per_coin_cap():
    # Cap is 25% of 1000 = 250. Already holding 240, so only 10 of room is left.
    assert buy_amount(gbp_available=500, portfolio_value=1000, held_value=240, params=PARAMS) == pytest.approx(10)


def test_buy_amount_respects_available_cash():
    assert buy_amount(gbp_available=30, portfolio_value=1000, held_value=0, params=PARAMS) == pytest.approx(30)


def test_buy_amount_never_negative():
    assert buy_amount(gbp_available=500, portfolio_value=1000, held_value=900, params=PARAMS) == 0.0


def test_floor_to_rounds_down_to_increment():
    assert floor_to(0.123456789, "0.00000001") == "0.12345678"
    assert floor_to(12.9, "1") == "12"


def test_params_validation_rejects_inverted_thresholds():
    with pytest.raises(ValueError):
        StrategyParams(buy_score=-1, sell_score=1).validate()
    with pytest.raises(ValueError):
        StrategyParams(stop_loss=0).validate()


def test_trend_score_none_without_enough_history():
    from strategy import TREND_MIN_CANDLES, score_trend
    assert score_trend(pd.Series([100.0] * (TREND_MIN_CANDLES - 1))) is None


def test_trend_score_signs_follow_direction():
    from strategy import score_trend
    up = pd.Series(np.linspace(100, 200, 120))
    down = pd.Series(np.linspace(200, 100, 120))
    assert score_trend(up) == 4
    assert score_trend(down) == -4
