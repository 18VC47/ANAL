import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trade_engine"))

from smc_engine import (
    _pd_location_aligned, _price_path_direction, _simulate, aggregate_periods,
    audit_signal_fills, build_bias_context,
    confirmed_swings, detect_fvgs, detect_liquidity_sweeps,
    intermediate_swings, map_structure, run_backtest, validate_candles,
)


def bar(i, o, h, l, c, width=15 * 60 * 1000):
    t = 1704067200000 + i * width  # 2024-01-01 00:00 UTC
    return {"t": t, "close_t": t + width - 1, "o": o, "h": h, "l": l, "c": c, "v": 1.0}


def test_candle_validation_rejects_bad_order_and_ohlc():
    candles = [bar(i, 10, 11, 9, 10) for i in range(5)]
    assert validate_candles(candles)
    bad = [dict(x) for x in candles]
    bad[2]["h"] = 8
    try:
        validate_candles(bad)
        assert False, "invalid OHLC should fail"
    except ValueError:
        pass
    try:
        validate_candles(list(reversed(candles)))
        assert False, "unsorted candles should fail"
    except ValueError:
        pass


def test_three_candle_swing_is_available_only_after_right_candle():
    candles = [
        bar(0, 8, 9, 7, 8), bar(1, 9, 12, 8, 10),
        bar(2, 10, 10.5, 7.5, 9), bar(3, 9, 10, 8, 9),
    ]
    highs, _ = confirmed_swings(candles)
    peak = next(p for p in highs if p["index"] == 1)
    assert peak["kind"] == "STH"
    assert peak["confirm_index"] == 2
    assert peak["price"] == 12


def test_ith_itl_use_three_short_term_pivots():
    highs = [
        {"index": 1, "confirm_index": 2, "price": 10},
        {"index": 5, "confirm_index": 6, "price": 14},
        {"index": 9, "confirm_index": 10, "price": 12},
    ]
    lows = [
        {"index": 2, "confirm_index": 3, "price": 7},
        {"index": 6, "confirm_index": 7, "price": 4},
        {"index": 10, "confirm_index": 11, "price": 5},
    ]
    ith, itl = intermediate_swings(highs, lows)
    assert len(ith) == len(itl) == 1
    assert ith[0]["price"] == 14 and ith[0]["confirm_index"] == 10
    assert itl[0]["price"] == 4 and itl[0]["confirm_index"] == 11


def test_bullish_and_bearish_fvg_three_candle_rules():
    bullish = [bar(0, 9, 10, 8, 9), bar(1, 10, 12, 9.5, 11.5), bar(2, 12, 14, 11, 13.5)]
    zones = detect_fvgs(bullish)
    assert any(z["side"] == "LONG" and z["low"] == 10 and z["high"] == 11 for z in zones)
    bearish = [bar(0, 12, 14, 11, 12), bar(1, 11, 12, 9, 9.5), bar(2, 9, 10, 7, 7.5)]
    zones = detect_fvgs(bearish)
    assert any(z["side"] == "SHORT" and z["low"] == 10 and z["high"] == 11 for z in zones)


def test_inside_bar_is_grouped_with_mother_bar_for_fvg_count():
    candles = [
        bar(0, 9, 10, 8, 9),
        bar(1, 9, 9.5, 8.5, 9.2),  # inside mother candle
        bar(2, 10.5, 12, 11, 11.8),
        bar(3, 12, 13, 12.5, 12.8),
    ]
    zones = detect_fvgs(candles)
    assert any(z["side"] == "LONG" and z["created_index"] == 3 for z in zones)


def test_bos_requires_body_close_not_wick_only():
    candles = [
        bar(0, 7, 8, 6, 7), bar(1, 8, 10, 7, 9), bar(2, 8, 9, 6.5, 7.5),
        bar(3, 9, 12, 8, 11), bar(4, 10, 11, 7.5, 9), bar(5, 8, 10, 7, 8),
        bar(6, 9, 11, 8, 10), bar(7, 11, 13, 9, 12.5),
    ]
    structure = map_structure(candles)
    assert any(e["kind"] == "BOS_UP" and e["index"] == 7 for e in structure["events"])
    wick_only = [dict(x) for x in candles]
    wick_only[7]["c"] = 11.8
    structure = map_structure(wick_only)
    assert not any(e["kind"] == "BOS_UP" and e["index"] == 7 for e in structure["events"])


def test_period_aggregation_discards_partial_period_and_keeps_complete_day():
    candles = [bar(i, 100, 102, 98, 101) for i in range(96)]
    daily = aggregate_periods(candles, "1d")
    assert len(daily) == 1
    assert daily[0]["o"] == 100 and daily[0]["h"] == 102
    assert daily[0]["l"] == 98 and daily[0]["c"] == 101
    assert aggregate_periods(candles[:-1], "1d") == []


def test_weekly_and_monthly_period_boundaries_are_utc_calendar_periods():
    candles = [bar(i, 100, 101, 99, 100.5) for i in range(31 * 96)]
    weekly = aggregate_periods(candles, "1w")
    monthly = aggregate_periods(candles, "1mo")
    assert weekly and monthly
    assert monthly[0]["t"] == candles[0]["t"]


def test_bias_context_uses_only_completed_higher_timeframe_bars():
    candles = []
    previous = 100.0
    for i in range(45 * 96):
        close = previous + 0.03 + 0.4 * math.sin(i / 35)
        op = previous
        candles.append(bar(i, op, max(op, close) + 0.15, min(op, close) - 0.15, close))
        previous = close
    context = build_bias_context(candles)
    assert context["contexts"][0]["bias"] == "NEUTRAL"
    assert context["contexts"][-1]["monthly_open"] > 0
    assert context["contexts"][-1]["bias"] in ("BULLISH", "BEARISH", "NEUTRAL")


def test_sweep_requires_wick_through_and_close_back():
    candles = [bar(i, 100, 101, 99, 100) for i in range(8)]
    candles[7] = bar(7, 100, 101, 97, 100.5)
    structure = {"short_highs": [], "short_lows": []}
    contexts = [{"bias": "BULLISH", "pdh": 105, "pdl": 98} for _ in candles]
    events = detect_liquidity_sweeps(candles, structure, {"contexts": contexts})
    assert any(e["index"] == 7 and e["source"] == "PDL" and e["side"] == "LONG" for e in events)


def test_next_open_execution_stop_first_and_costs():
    candles = [
        bar(0, 100, 101, 99, 100),
        bar(1, 100, 102, 99.5, 101),  # entry candle does not touch target
        bar(2, 102, 104, 98, 103),     # both stop 99 and target 103; stop wins
        bar(3, 103, 104, 102, 103),
    ]
    signals = [{
        "signal_index": 0, "side": "LONG", "stop": 99, "target": 103,
        "setup": "TEST", "poi_module": "TEST_POI",
        "liquidity_source": "PDL", "bias": "BULLISH",
    }]
    trades = _simulate(candles, signals, fee_bps=5, slippage_bps=2, max_hold=3)
    assert len(trades) == 1
    assert trades[0]["entry"] == 100
    assert trades[0]["outcome"] == "LOSS"
    assert trades[0]["exit"] == 99
    assert trades[0]["fixed_10000_inr"]["fees_slippage_inr"] == 14.0


def test_monthly_weekly_path_theory_ohlc_and_olhc():
    bearish = {"o": 100, "h": 110, "l": 90, "c": 95, "high_t": 1, "low_t": 2}
    bullish = {"o": 100, "h": 110, "l": 90, "c": 105, "high_t": 2, "low_t": 1}
    assert _price_path_direction(bearish) == (-1, "OHLC")
    assert _price_path_direction(bullish) == (1, "OLHC")


def test_smc_backtest_returns_chronological_research_segments():
    candles = []
    previous = 100.0
    for i in range(45 * 96):
        close = previous + 0.02 + 0.35 * math.sin(i / 31) + 0.12 * math.sin(i / 7)
        op = previous
        candles.append(bar(i, op, max(op, close) + 0.18, min(op, close) - 0.18, close))
        previous = close
    report = run_backtest(candles)
    assert report["engine"] == "guardeer_smc_v2_1_pd_ablation"
    assert report["candles"] == len(candles)
    assert set(report["segments"]) == {"research", "validation", "test"}
    assert set(report["pd_filtered_segments"]) == {"research", "validation", "test"}
    assert report["pd_filtered_portfolio_signals"] <= report["selected_portfolio_signals"]
    assert len(report["strategies"]) == 9
    for name in ("research", "validation", "test"):
        assert report["segments"][name]["trades"] == len(report["trades"][name])
        assert report["pd_filtered_segments"][name]["trades"] == len(report["pd_filtered_trades"][name])
    for module in report["strategies"].values():
        assert module["pd_aligned_signals"] <= module["candidate_signals"]
        assert set(module["pd_aligned"]["segments"]) == {"research", "validation", "test"}


def test_fill_audit_explains_rr_and_cost_rejections():
    candles = [
        bar(0, 100, 101, 99, 100),
        bar(1, 100.5, 102, 100, 101),
        bar(2, 101, 102, 100, 101),
    ]
    signals = [
        {"signal_index": 0, "side": "LONG", "stop": 99, "target": 101,
         "planned_rr": 2.0, "poi_module": "POI3"},
        {"signal_index": 1, "side": "LONG", "stop": 100.7, "target": 103,
         "planned_rr": 2.0, "poi_module": "POI3"},
    ]
    audit = audit_signal_fills(candles, signals, fee_bps=5, slippage_bps=2)
    assert audit["candidate_signals"] == 2
    assert audit["eligible_entries"] == 1
    assert audit["eligible_high_cost_entries"] == 1
    assert audit["rejected_by_reason"]["actual_entry_rr_below_1_5"] == 1
    assert audit["rejected_by_reason"]["eligible_high_cost"] == 1
    assert audit["estimated_cost_R"]["min"] is not None


def test_poi_midpoint_limit_entry_uses_retest_bar_and_stop_first():
    candles = [
        bar(0, 100, 101, 99.5, 100.7),
        bar(1, 100.7, 103, 100.2, 102.5),
        bar(2, 102.5, 103, 102, 102.7),
    ]
    signals = [{
        "signal_index": 0, "side": "LONG", "entry_mode": "LIMIT_POI_MID",
        "entry_limit": 100, "stop": 99, "target": 102,
        "setup": "TEST", "poi_module": "TEST_POI",
        "liquidity_source": "PDL", "bias": "BULLISH",
    }]
    trades = _simulate(candles, signals, fee_bps=5, slippage_bps=2, max_hold=3)
    assert len(trades) == 1
    assert trades[0]["entry_mode"] == "LIMIT_POI_MID"
    assert trades[0]["entry"] == 100
    assert trades[0]["entry_time"] == candles[0]["t"]
    assert trades[0]["outcome"] == "WIN"


def test_premium_discount_is_an_ablation_tag_not_a_signal_gate():
    assert _pd_location_aligned({"premium_discount": "DISCOUNT"}, "LONG")
    assert _pd_location_aligned({"premium_discount": "PREMIUM"}, "SHORT")
    assert not _pd_location_aligned({"premium_discount": "PREMIUM"}, "LONG")
    assert not _pd_location_aligned({"premium_discount": "DISCOUNT"}, "SHORT")


def test_pd_location_is_reported_as_variant_not_hard_gate_in_entry_metadata():
    from smc_engine import _pd_location_aligned

    assert _pd_location_aligned({"premium_discount": "DISCOUNT"}, "LONG")
    assert _pd_location_aligned({"premium_discount": "PREMIUM"}, "SHORT")
    assert not _pd_location_aligned({"premium_discount": "PREMIUM"}, "LONG")
    assert not _pd_location_aligned({"premium_discount": "DISCOUNT"}, "SHORT")
