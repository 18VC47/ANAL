import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trade_engine"))
from regime_engine import (
    _grid, _rank_score, _segment_pass, adx_series, aggregate,
    _simulate, atr_series, bollinger, ema, rsi_series, run_regime_backtest,
)


def make_15m_candles(count=10000):
    candles = []
    start = (1700000000000 // (240 * 60 * 1000)) * (240 * 60 * 1000)
    previous = 40000.0
    for i in range(count):
        close = 40000.0 + 0.22 * i + 900.0 * math.sin(i / 410.0) + 120.0 * math.sin(i / 23.0)
        open_price = previous
        high = max(open_price, close) + 18.0 + 8.0 * abs(math.sin(i / 7.0))
        low = min(open_price, close) - 18.0 - 8.0 * abs(math.cos(i / 9.0))
        t = start + i * 15 * 60 * 1000
        candles.append({
            "t": t, "o": open_price, "h": high, "l": low, "c": close,
            "v": 10.0, "close_t": t + 15 * 60 * 1000 - 1,
        })
        previous = close
    return candles


def test_indicator_series_are_aligned_and_warm_up():
    candles = make_15m_candles(300)
    assert len(atr_series(candles, 14)) == len(candles)
    assert len(rsi_series(candles, 14)) == len(candles)
    assert len(adx_series(candles, 14)) == len(candles)
    middle, upper, lower = bollinger(candles, 20, 2.0)
    assert len(middle) == len(upper) == len(lower) == len(candles)
    assert atr_series(candles, 14)[-1] > 0
    assert 0 <= rsi_series(candles, 14)[-1] <= 100
    assert adx_series(candles, 14)[-1] is not None


def test_aggregate_excludes_incomplete_utc_buckets():
    candles = make_15m_candles(32)
    assert len(aggregate(candles, 60)) == 8
    assert len(aggregate(candles[:-1], 60)) == 7
    assert len(aggregate(candles, 240)) == 2


def test_ema_is_causal():
    values = [float(i) + math.sin(i) for i in range(100)]
    full = ema(values, 20)
    prefix = ema(values[:60], 20)
    assert full[:60] == prefix


def test_parameter_grid_is_small_and_deterministic():
    grid = _grid()
    assert len(grid["breakout_retest"]) == 32
    assert len(grid["mean_reversion"]) == 48
    assert len({tuple(sorted(x.items())) for x in grid["breakout_retest"]}) == 32


def test_training_ranking_rejects_negative_edge():
    negative = {
        "trades": 30, "profit_factor": 0.9, "expectancy_r": -0.1,
        "max_drawdown_pct": 10,
    }
    positive = {
        "trades": 30, "profit_factor": 1.2, "expectancy_r": 0.08,
        "max_drawdown_pct": 8,
    }
    excessive_drawdown = {**positive, "max_drawdown_pct": 25}
    assert _rank_score(negative) < -900
    assert _rank_score(excessive_drawdown) < -900
    assert _rank_score(positive) > -900


def test_validation_gate_requires_sample_profit_and_risk_control():
    good = {"trades": 12, "profit_factor": 1.1, "expectancy_r": 0.1, "max_drawdown_pct": 10}
    too_few = {**good, "trades": 7}
    loss_making = {**good, "expectancy_r": -0.01}
    high_dd = {**good, "max_drawdown_pct": 25}
    assert _segment_pass(good)
    assert not _segment_pass(too_few)
    assert not _segment_pass(loss_making)
    assert not _segment_pass(high_dd)


def test_dual_regime_optimizer_uses_train_validation_and_untouched_test():
    candles = make_15m_candles(10000)
    report = run_regime_backtest(candles)
    assert report["status"] == "complete"
    assert report["engine"] == "dual_regime_v3_train_validate_test"
    assert report["execution_timeframe"] == "15m"
    assert set(report) >= {"training", "validation", "test", "selected_params", "optimisation"}
    assert report["segments"]["training"]["candles"] > 0
    assert report["segments"]["validation"]["candles"] > 0
    assert report["segments"]["test"]["candles"] > 0
    assert report["assumptions"]["parameter_selection"].startswith("Candidates ranked only")
    for strategy in ("breakout_retest", "mean_reversion"):
        assert report["optimisation"][strategy]["candidate_count"] in (32, 48)
        if strategy in report["selected_params"]:
            for section in ("training", "validation", "test"):
                metrics = report[section][strategy]["metrics"]
                assert metrics["trades"] >= 0
                assert 0 <= metrics["win_rate_pct"] <= 100
                assert "profit_factor" in metrics
                assert "expectancy_r" in metrics
                assert set(metrics["by_side"]) == {"LONG", "SHORT"}



def test_simulator_rejects_fills_where_costs_dominate_initial_risk():
    candles = [
        {"t": 0, "o": 100, "h": 100.5, "l": 99.5, "c": 100, "close_t": 1},
        {"t": 2, "o": 100, "h": 101, "l": 99.5, "c": 100.5, "close_t": 3},
        {"t": 4, "o": 100.5, "h": 101, "l": 100, "c": 100.7, "close_t": 5},
    ]
    tight_stop = {
        0: {"strategy": "mean_reversion", "side": "LONG",
            "stop": 99.8, "target": 100.3, "minimum_entry_rr": 1.25}
    }
    assert _simulate(candles, tight_stop, fee_bps=5, slippage_bps=2) == []


def test_simulator_uses_next_open_rr_and_allows_cost_efficient_trade():
    candles = [
        {"t": 0, "o": 100, "h": 100.5, "l": 99.5, "c": 100, "close_t": 1},
        {"t": 2, "o": 100, "h": 101, "l": 99.5, "c": 100.5, "close_t": 3},
        {"t": 4, "o": 100.5, "h": 101, "l": 100, "c": 100.7, "close_t": 5},
    ]
    signal = {
        0: {"strategy": "breakout_retest", "side": "LONG",
            "stop": 99, "target": 102, "minimum_entry_rr": 1.25}
    }
    trades = _simulate(candles, signal, fee_bps=5, slippage_bps=2)
    assert len(trades) == 1
    assert trades[0]["entry"] == 100
    assert trades[0]["entry_rr"] == 2.0
    assert trades[0]["cost_r"] <= 0.25
