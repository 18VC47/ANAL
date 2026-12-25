import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trade_engine"))
from regime_engine import (
    adx_series, aggregate, atr_series, bollinger, ema,
    rsi_series, run_regime_backtest,
)


def make_15m_candles(count=5000):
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


def test_dual_regime_backtest_returns_separate_oos_results():
    candles = make_15m_candles(5000)
    report = run_regime_backtest(candles)
    assert report["status"] == "complete"
    assert report["engine"] == "dual_regime_v1"
    assert report["execution_timeframe"] == "15m"
    assert set(report["full_sample"]) == {"breakout_retest", "mean_reversion"}
    assert set(report["out_of_sample"]) == {"breakout_retest", "mean_reversion"}
    for section in ("full_sample", "out_of_sample"):
        for strategy in ("breakout_retest", "mean_reversion"):
            metrics = report[section][strategy]["metrics"]
            assert metrics["trades"] >= 0
            assert 0 <= metrics["win_rate_pct"] <= 100
            assert "profit_factor" in metrics
            assert "expectancy_r" in metrics
    assert report["assumptions"]["same_bar_stop_and_target"].startswith("Stop first")
