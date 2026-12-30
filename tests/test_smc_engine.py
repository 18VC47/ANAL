import math
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trade_engine"))

from smc_engine import (
    _classify_structure_break, _external_sweep_poi_block,
    _first_external_sweep_choch, _first_limit_retest_signal,
    _first_swing_break_after_pivot,
    _preavailability_zone_consumption,
    _first_zone_rejection, _has_fresh_poi_beyond_idm, _last_opposing_block_before_choch,
    _nearest_parent_liquidity_target, _nearest_internal_liquidity_target,
    detect_liquidity_sweeps, detect_order_blocks,
    _select_first_fresh_ob_beyond_idm,
    _zone_fresh_through, _daily_narrative_destination, _hierarchical_context_tags,
    _index_daily_zone_first_touches,
    _metrics, _nearest_liquidity_target, _prepare_nearest_liquidity_targets,
    _pd_location_aligned, _price_path_direction, _reverse_direction_signals,
    _simulate, _zone_confluences,
    aggregate_intraday, aggregate_periods, audit_signal_fills, build_bias_context,
    _developing_period_series, confirmed_swings,
    detect_equal_liquidity_pools, detect_fvgs, detect_liquidity_sweeps,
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
        bar(8, 12.5, 13.5, 12.0, 13.5),
    ]
    structure = map_structure(candles)
    assert not any(e["kind"] == "BOS_UP" and e["index"] == 7 for e in structure["events"])
    assert any(e["kind"] == "BOS_UP" and e["index"] == 8 for e in structure["events"])
    wick_only = [dict(x) for x in candles]
    wick_only[7]["c"] = 11.8
    wick_only[8]["c"] = 12.9
    structure = map_structure(wick_only)
    assert not any(e["kind"] == "BOS_UP" for e in structure["events"])


def test_indexed_nearest_liquidity_targets_match_exact_confirmed_pivot_scan():
    candles = [
        bar(0, 100, 101, 99, 100),
        bar(1, 100, 102, 99, 100.5),
        bar(2, 100.5, 103, 99, 101),
        bar(3, 101, 102, 98, 100),
        bar(4, 100, 103, 97, 102),
        bar(5, 102, 104, 96, 98),
    ]
    structure = {
        "short_highs": [
            {"index": 0, "confirm_index": 1, "price": 105},
            {"index": 2, "confirm_index": 3, "price": 103},
            {"index": 4, "confirm_index": 5, "price": 107},
        ],
        "short_lows": [
            {"index": 0, "confirm_index": 1, "price": 95},
            {"index": 2, "confirm_index": 3, "price": 97},
            {"index": 4, "confirm_index": 5, "price": 93},
        ],
    }
    _prepare_nearest_liquidity_targets(candles, structure)
    for i, candle in enumerate(candles):
        entry = candle["c"]
        context = {
            "pdh": 110, "dealing_range_high": 120,
            "pdl": 90, "dealing_range_low": 88,
        }
        expected_highs = [
            p["price"] for p in structure["short_highs"]
            if p["confirm_index"] < i and p["price"] > entry
        ]
        expected_lows = [
            p["price"] for p in structure["short_lows"]
            if p["confirm_index"] < i and p["price"] < entry
        ]
        high_options = [110, 120] + expected_highs
        low_options = [90, 88] + expected_lows
        assert _nearest_liquidity_target(candles, structure, context, i, "LONG", entry) == min(
            [x for x in high_options if x > entry], default=None
        )
        assert _nearest_liquidity_target(candles, structure, context, i, "SHORT", entry) == max(
            [x for x in low_options if x < entry], default=None
        )

    # Retest entries use a POI midpoint rather than the signal close; they must
    # fall back to the exact price-filtered scan, not reuse the close cache.
    context = {"pdh": 110, "dealing_range_high": 120}
    assert _nearest_liquidity_target(candles, structure, context, 4, "LONG", 104.5) == 105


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


def test_intraday_aggregation_from_5m_requires_complete_contiguous_group():
    width = 5 * 60 * 1000
    candles = [bar(i, 100 + i, 102 + i, 98 + i, 101 + i, width=width)
               for i in range(3)]
    fifteen = aggregate_intraday(candles, 15, base_minutes=5)
    assert len(fifteen) == 1
    assert fifteen[0]["o"] == candles[0]["o"]
    assert fifteen[0]["c"] == candles[-1]["c"]
    assert fifteen[0]["h"] == max(c["h"] for c in candles)
    assert aggregate_intraday(candles[:1] + candles[2:], 15, base_minutes=5) == []


def test_period_aggregation_supports_complete_five_minute_bars():
    width = 5 * 60 * 1000
    candles = [bar(i, 100, 102, 98, 101, width=width) for i in range(48)]
    four_hour = aggregate_periods(candles, "4h", base_minutes=5)
    assert len(four_hour) == 1
    assert four_hour[0]["t"] == candles[0]["t"]
    assert four_hour[0]["close_t"] == candles[-1]["close_t"]
    # Automatic timeframe inference in bias context must not assume 15m bars.
    context = build_bias_context(candles)
    assert context["contexts"][0]["bias"] == "NEUTRAL"


def test_bias_context_uses_developing_mwd_narrative_and_completed_4h_structure():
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
    assert context["contexts"][-1]["bias_basis"] == "DEVELOPING_MONTHLY_WEEKLY_DAILY_OHLC"
    assert context["contexts"][-1]["completed_period_bias"] in ("BULLISH", "BEARISH", "NEUTRAL")


def test_developing_daily_period_uses_current_open_and_prior_day_levels():
    width = 12 * 60 * 60 * 1000
    candles = [
        bar(0, 100, 110, 95, 105, width=width),   # day 1, first half
        bar(1, 105, 108, 98, 102, width=width),   # day 1, second half
        bar(2, 102, 106, 101, 105, width=width),  # day 2, first half
        bar(3, 105, 112, 104, 111, width=width),  # day 2, second half
    ]
    series = _developing_period_series(candles, "1d")

    assert series[1]["o"] == 100
    assert series[1]["h"] == 110 and series[1]["l"] == 95
    assert series[2]["o"] == 102
    assert series[2]["previous_high"] == 110
    assert series[2]["previous_low"] == 95
    assert series[3]["h"] == 112 and series[3]["l"] == 101
    assert series[3]["direction"] == 1
    assert series[3]["pattern"] == "OLHC"


def test_order_block_uses_last_opposing_group_without_arbitrary_atr_lookback():
    candles = [bar(i, 100, 101, 99, 100) for i in range(10)]
    candles[2] = bar(2, 101, 102, 98, 99)        # opposing mother candle
    candles[3] = bar(3, 99.5, 101, 99, 100)      # inside candle, grouped
    candles[4] = bar(4, 100, 101, 98.5, 99.5)    # opposing candle in same group
    candles[5] = bar(5, 99.5, 103, 99, 101)      # non-opposing departure before event
    structure = {"events": [{"kind": "CHOCH_UP", "index": 8}]}

    blocks = detect_order_blocks(candles, structure, fvg_zones=[])
    assert len(blocks) == 1
    block = blocks[0]
    assert block["kind"] == "AOB"
    assert block["side"] == "LONG"
    assert block["created_index"] == 8
    assert block["source_index"] == 2
    assert block["source_end_index"] == 4
    assert block["low"] == 98
    assert block["high"] == 102


def test_order_block_refines_entry_to_unmitigated_fvg_overlap():
    candles = [bar(i, 103, 104, 102, 103) for i in range(10)]
    candles[2] = bar(2, 101, 102, 98, 99)       # last opposing source candle
    candles[3] = bar(3, 99.5, 101, 99, 100)     # inside bar
    candles[4] = bar(4, 100, 101, 98.5, 99.5)   # same mother-bar group
    candles[5] = bar(5, 99.5, 103, 99.5, 102)   # bullish displacement
    candles[6] = bar(6, 104, 105, 103, 104.5)
    candles[7] = bar(7, 104, 105, 103, 104.5)

    fvg = {
        "kind": "FVG", "side": "LONG", "low": 99.0, "high": 100.0,
        "mid": 99.5, "created_index": 5,
    }
    block = detect_order_blocks(
        candles, {"events": [{"kind": "CHOCH_UP", "index": 8}]}, [fvg]
    )[0]
    assert block["kind"] == "OB"
    assert block["fvg_state"] == "UNMITIGATED_OVERLAP"
    assert block["low"] == 98 and block["high"] == 102
    assert block["entry_low"] == 99 and block["entry_high"] == 100
    assert block["mid"] == 99.5


def test_order_block_uses_full_block_when_overlapping_fvg_was_mitigated():
    candles = [bar(i, 103, 104, 102, 103) for i in range(10)]
    candles[2] = bar(2, 101, 102, 98, 99)
    candles[3] = bar(3, 99.5, 101, 99, 100)
    candles[4] = bar(4, 100, 101, 98.5, 99.5)
    candles[5] = bar(5, 99.5, 103, 99.5, 102)
    candles[6] = bar(6, 104, 105, 99.5, 104.5)  # fully trades into FVG zone

    fvg = {
        "kind": "FVG", "side": "LONG", "low": 99.0, "high": 100.0,
        "mid": 99.5, "created_index": 5,
    }
    block = detect_order_blocks(
        candles, {"events": [{"kind": "CHOCH_UP", "index": 8}]}, [fvg]
    )[0]
    assert block["kind"] == "OB"
    assert block["fvg_state"] == "MITIGATED_OR_ABSENT"
    assert block["entry_low"] == 98 and block["entry_high"] == 102
    assert block["mid"] == 100.0


def test_h1_setup_targets_nearest_confirmed_higher_timeframe_liquidity():
    width = 5 * 60 * 1000
    candles = [bar(i, 100, 101, 99, 100, width=width) for i in range(48)]
    h1 = aggregate_intraday(candles, 60, base_minutes=5)
    h4 = aggregate_periods(candles, "4h", base_minutes=5)
    h1_structure = {
        "short_highs": [{"confirm_index": 2, "price": 110.0}],
        "short_lows": [],
    }
    h4_structure = {
        "short_highs": [{"confirm_index": 0, "price": 120.0}],
        "short_lows": [],
    }
    target, source = _nearest_parent_liquidity_target(
        candles, 47, "LONG", 100.0,
        {"daily_narrative_destination_level": 130.0},
        h1, h1_structure, [], h4, h4_structure, [],
    )
    assert target == 110.0
    assert source == "1H_BSL"

def test_ith_external_sweep_uses_first_post_sweep_swing_and_wick_confirmation():
    candles = [bar(i, 100, 101, 99, 100) for i in range(7)]
    candles[3] = bar(3, 100, 100.5, 95.0, 99.0)  # wick through first swing low
    candles[4] = bar(4, 99.0, 99.5, 94.0, 94.0)   # later close beyond full wick
    structure = {
        "short_highs": [],
        "short_lows": [{"kind": "STL", "index": 1, "confirm_index": 2, "price": 100.0}],
    }
    sweep = {"source": "ITH", "index": 0, "side": "SHORT"}
    event = _first_external_sweep_choch(candles, structure, sweep, max_wait=5)
    assert event is not None
    assert event["index"] == 4
    assert event["level"] == 95.0
    assert event["wick_confirmed"] is True


def test_h1_mss_requires_close_beyond_full_sweep_wick():
    candles = [bar(i, 100, 101, 99, 100) for i in range(8)]
    candles[2] = bar(2, 99.5, 105.0, 99.0, 100.0)  # wick over swing, no close
    candles[3] = bar(3, 100.0, 103.0, 99.5, 102.0)  # close above swing, below wick
    candles[4] = bar(4, 102.0, 106.0, 101.5, 105.5)  # extends wick
    candles[5] = bar(5, 106.0, 107.0, 105.5, 107.0)  # close beyond previous wick
    pivot = {"index": 1, "confirm_index": 1, "price": 100.0}
    zone = {"low": 98.0, "high": 103.0}

    event, reason = _first_swing_break_after_pivot(
        candles, pivot, "LONG", 2, 6, invalidation_zone=zone
    )
    assert event is not None
    assert event["index"] == 5
    assert event["level"] == 106.0
    assert event["wick_confirmed"] is True
    assert reason is None


def test_h1_mss_short_waits_for_close_beyond_lower_sweep_wick():
    candles = [bar(i, 100, 101, 99, 100) for i in range(8)]
    candles[2] = bar(2, 100.5, 101.0, 95.0, 100.0)  # lower wick through swing
    candles[3] = bar(3, 100.0, 100.5, 97.0, 98.0)  # close below swing, not wick
    candles[4] = bar(4, 98.0, 98.5, 94.0, 95.0)  # extend lower wick
    candles[5] = bar(5, 94.0, 94.0, 93.0, 93.0)  # close beyond previous wick
    pivot = {"index": 1, "confirm_index": 1, "price": 100.0}
    zone = {"low": 97.0, "high": 102.0}

    event, reason = _first_swing_break_after_pivot(
        candles, pivot, "SHORT", 2, 6, invalidation_zone=zone
    )
    assert event is not None
    assert event["index"] == 5
    assert event["level"] == 94.0
    assert event["wick_confirmed"] is True
    assert reason is None


def test_external_sweep_first_swing_choc_requires_close_beyond_full_wick():
    candles = [bar(i, 100, 101, 99, 100) for i in range(10)]
    candles[3] = bar(3, 99.0, 105.0, 98.0, 100.5)  # wick beyond first swing
    candles[4] = bar(4, 100.5, 104.0, 99.5, 103.0)  # still below prior wick
    candles[5] = bar(5, 103.0, 106.0, 102.0, 105.5)  # extends wick
    candles[6] = bar(6, 106.0, 107.0, 105.0, 107.0)  # body closes beyond wick
    structure = {
        "short_highs": [{"kind": "STH", "index": 1, "confirm_index": 2, "price": 100.0}],
        "short_lows": [],
    }
    sweep = {"source": "PDL", "index": 0, "side": "LONG"}
    result = _first_external_sweep_choch(candles, structure, sweep, max_wait=8)
    assert result is not None
    assert result["index"] == 6
    assert result["level"] == 106.0
    assert result["wick_confirmed"] is True


def test_initial_ob_displacement_overlap_does_not_consume_poi():
    candles = [bar(i, 103, 104, 102, 103) for i in range(10)]
    # The initial departure/displacement overlaps the source zone, but does not
    # close completely beyond the outer block before confirmation.
    candles[3] = bar(3, 99.0, 101.0, 98.5, 100.5)
    candles[4] = bar(4, 100.5, 101.8, 99.2, 101.5)
    zone = {
        "low": 98.0, "high": 102.0, "entry_low": 99.0, "entry_high": 100.0,
        "source_index": 1, "source_end_index": 2,
        "created_index": 5, "available_index": 5,
    }
    assert _preavailability_zone_consumption(candles, zone, "LONG") is None


def test_initial_departure_wick_is_not_a_retest_but_later_return_consumes_poi():
    candles = [bar(i, 103, 104, 102, 103) for i in range(10)]
    # This candle's wick overlaps the block, but it closes above the entire
    # block. That establishes departure; it is not itself a retest.
    candles[3] = bar(3, 99.0, 103.0, 98.8, 102.5)
    candles[4] = bar(4, 102.5, 104.0, 99.5, 103.0)  # later return after departure
    zone = {
        "low": 98.0, "high": 102.0, "entry_low": 99.0, "entry_high": 100.0,
        "source_index": 1, "source_end_index": 2,
        "created_index": 5, "available_index": 5,
    }
    assert _preavailability_zone_consumption(candles, zone, "LONG") == "consumed_touch_before_availability"


def test_source_poi_close_through_fails_even_before_departure():
    candles = [bar(i, 103, 104, 102, 103) for i in range(10)]
    candles[3] = bar(3, 99.0, 100.0, 96.0, 97.0)  # close through long OB low
    zone = {
        "low": 98.0, "high": 102.0, "entry_low": 99.0, "entry_high": 100.0,
        "source_index": 1, "source_end_index": 2,
        "created_index": 5, "available_index": 5,
    }
    assert _preavailability_zone_consumption(candles, zone, "LONG") == "consumed_invalid_before_availability"


def test_poi5_uses_shared_source_faithful_block_not_eight_bar_scan():
    candles = [bar(i, 103, 104, 102, 103) for i in range(24)]
    candles[5] = bar(5, 101, 102, 98, 99)       # opposing candle after sweep
    candles[6] = bar(6, 99.5, 101, 99, 100)     # inside mother candle
    candles[7] = bar(7, 100, 103, 99.5, 102)    # displacement
    sweep = {
        "source": "PDL", "index": 4, "side": "LONG",
        "level": 99.0, "extreme": 97.5,
    }
    mss = {"index": 20, "swing_index": 18, "level": 102.0}
    block = _external_sweep_poi_block(candles, sweep, mss, [])
    assert block is not None
    assert block["kind"] == "AOB"
    assert block["source_index"] == 5
    assert block["source_end_index"] == 6
    assert block["created_index"] == 20
    assert block["available_index"] == 20
    assert block["liquidity_source"] == "PDL"


def test_external_sweep_detection_keeps_countertrend_separate():
    candles = [
        bar(0, 95, 99, 92, 96),
        bar(1, 99, 102, 98, 99.5),  # sweep PDH: countertrend short in bullish macro
        bar(2, 92, 94, 89, 91),     # sweep PDL: aligned long in bullish macro
    ]
    structure = {
        "short_highs": [], "short_lows": [],
        "intermediate_highs": [], "intermediate_lows": [],
    }
    bias = {
        "contexts": [
            {"bias": "BULLISH", "pdh": 100.0, "pdl": 90.0},
            {"bias": "BULLISH", "pdh": 100.0, "pdl": 90.0},
            {"bias": "BULLISH", "pdh": 100.0, "pdl": 90.0},
        ]
    }
    aligned = detect_liquidity_sweeps(candles, structure, bias)
    both = detect_liquidity_sweeps(candles, structure, bias, include_countertrend=True)
    assert [(x["index"], x["side"]) for x in aligned] == [(2, "LONG")]
    assert {(x["index"], x["side"]) for x in both} == {(1, "SHORT"), (2, "LONG")}
    counter = next(x for x in both if x["index"] == 1)
    assert counter["countertrend"] is True
    assert counter["aligned"] is False
    assert counter["external"] is True


def test_countertrend_poi_retest_keeps_parent_bias_and_targets_internal_liquidity():
    candles = [bar(i, 97, 98, 96, 97) for i in range(40)]
    candles[35] = bar(35, 100.0, 100.2, 98.8, 99.0)  # bearish rejection at short POI

    contexts = [
        {
            "bias": "BULLISH", "h4_structure": "BULLISH",
            "premium_discount": "PREMIUM",
            "daily_narrative_side": "BULLISH",
            "daily_reason": "DEVELOPING_OHLC",
            "daily_narrative_destination_type": "INTERNAL_POI",
            "daily_narrative_destination_level": 110.0,
            "pdh": 110.0, "pdl": 80.0,
            "dealing_range_high": 112.0, "dealing_range_low": 78.0,
        }
        for _ in candles
    ]
    structure = {
        "short_highs": [],
        "short_lows": [{"index": 5, "confirm_index": 8, "price": 95.0}],
    }
    bias = {"contexts": contexts}
    zone = {
        "kind": "OB", "side": "SHORT", "low": 98.0, "high": 100.0,
        "entry_low": 99.0, "entry_high": 100.0, "mid": 99.5,
        "created_index": 10, "available_index": 10,
        "source_index": 9, "source_end_index": 9,
    }

    signal = _first_limit_retest_signal(
        candles, structure, bias, zone, "SHORT",
        "POI5_EXTERNAL_COUNTERTREND_MSS_RETEST",
        "COUNTERTREND_INTERNAL_TARGET",
        start_index=34, max_wait=5, stop_extreme=101.0,
        min_rr=1.5, countertrend=True,
    )
    assert signal is not None
    assert signal["side"] == "SHORT"
    assert signal["bias"] == "BULLISH"  # parent bias is preserved, not falsified
    assert signal["countertrend"] is True
    assert signal["target"] == 95.0
    assert signal["liquidity_target_source"] == "INTERNAL_SWING_LOW"


def test_countertrend_target_uses_internal_poi_not_pdh_pdl():
    candles = [bar(i, 100, 101, 99, 100) for i in range(40)]
    structure = {"short_highs": [], "short_lows": [
        {"index": 5, "confirm_index": 7, "price": 98.0},
        {"index": 12, "confirm_index": 14, "price": 96.5},
    ]}
    zones = [{
        "kind": "OB", "side": "LONG", "low": 95.0, "high": 96.0,
        "mid": 95.5, "created_index": 3, "available_index": 3,
    }]
    target, source = _nearest_internal_liquidity_target(
        candles, structure,
        {"pdl": 80.0, "dealing_range_low": 75.0},
        35, "SHORT", 100.0, zones=zones,
    )
    assert target == 98.0
    assert source == "INTERNAL_SWING_LOW"


def test_poi1_direct_idm_entry_requires_no_fresh_poi_beyond_idm():
    candles = [bar(i, 100, 101, 99, 100) for i in range(12)]
    zone = {
        "kind": "AOB", "side": "LONG", "low": 95.0, "high": 97.0,
        "mid": 96.0, "created_index": 2,
    }
    assert _has_fresh_poi_beyond_idm(candles, [zone], "LONG", 98.0, 10)

    # Once price has already interacted with the zone, it is no longer a
    # remaining POI beyond IDM and must not block the direct sweep entry.
    candles[6] = bar(6, 98, 99, 96, 98.5)
    assert not _has_fresh_poi_beyond_idm(candles, [zone], "LONG", 98.0, 10)

    upper_zone = {
        "kind": "FVG", "side": "SHORT", "low": 103.0, "high": 105.0,
        "mid": 104.0, "created_index": 2,
    }
    assert _has_fresh_poi_beyond_idm(candles, [upper_zone], "SHORT", 102.0, 10)


def test_poi3_block_becomes_available_at_choch_not_origin_candle():
    candles = [bar(i, 103, 105, 102.5, 104) for i in range(20)]
    candles[4] = bar(4, 100, 102, 98, 99)      # last opposing/source candle
    candles[5] = bar(5, 99, 103, 100, 102)    # CHoCH departure still overlaps source zone
    candles[15] = bar(15, 100, 102.5, 99.5, 101.5)  # genuine post-CHoCH retest

    event = {"kind": "CHOCH_UP", "index": 5, "side": "LONG"}
    block = _last_opposing_block_before_choch(candles, event, [])
    assert block is not None
    assert block["source_index"] == 4
    assert block["created_index"] == 5
    assert block["available_index"] == 5

    contexts = [
        {"bias": "BULLISH", "h4_structure": "BULLISH",
         "pdh": 110.0, "dealing_range_high": 110.0}
        for _ in candles
    ]
    structure = {"short_highs": [], "short_lows": []}
    signal = _first_limit_retest_signal(
        candles, structure, {"contexts": contexts}, block, "LONG",
        "POI3_LAST_OB_BEFORE_CHOCH", "LAST_OB_BEFORE_CHOCH",
        start_index=6, max_wait=12, min_rr=1.5,
    )
    assert signal is not None
    assert signal["signal_index"] == 15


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


def test_poi_retest_requires_first_fresh_touch_and_directional_rejection():
    candles = [bar(i, 105, 106, 104, 105) for i in range(16)]
    candles[14] = bar(14, 100.1, 101.3, 99.6, 100.6)
    structure = {"short_highs": [], "short_lows": []}
    bias = {"contexts": [
        {"bias": "BULLISH", "h4_structure": "BULLISH",
         "pdh": 110, "pdl": 90, "dealing_range_high": 110,
         "dealing_range_low": 90}
        for _ in candles
    ]}
    zone = {"low": 99, "high": 101, "mid": 100,
            "created_index": 0, "source_index": 0, "kind": "OB"}
    signal = _first_limit_retest_signal(
        candles, structure, bias, zone, "LONG", "TEST_POI", "FRESH_RETEST",
        start_index=1, max_wait=15, min_rr=1.0,
    )
    assert signal is not None
    assert signal["signal_index"] == 14
    assert signal["entry_mode"] == "NEXT_OPEN_AFTER_REJECTION"

    consumed = [dict(c) for c in candles]
    consumed[10] = bar(10, 99.5, 101.1, 99.3, 99.8)
    no_later_revisit = _first_limit_retest_signal(
        consumed, structure, bias, zone, "LONG", "TEST_POI", "CONSUMED_RETEST",
        start_index=12, max_wait=15, min_rr=1.0,
    )
    assert no_later_revisit is None


def test_poi_retest_diagnostics_explain_no_touch_without_changing_signal_result():
    candles = [bar(i, 105, 106, 104, 105) for i in range(4)]
    structure = {"short_highs": [], "short_lows": []}
    bias = {"contexts": [
        {"bias": "BULLISH", "h4_structure": "BULLISH",
         "pdh": 110, "pdl": 90, "dealing_range_high": 110,
         "dealing_range_low": 90}
        for _ in candles
    ]}
    zone = {"low": 99, "high": 101, "mid": 100,
            "created_index": 0, "source_index": 0, "kind": "HTF_FVG"}
    diagnostics = {}

    signal = _first_limit_retest_signal(
        candles, structure, bias, zone, "LONG", "POI_HTF_LTF_MSS_FVG",
        "HTF_POI_TAP_FIRST_LTF_SWING_MSS_FVG_RETEST",
        start_index=1, max_wait=2, min_rr=1.0,
        reject_counts=diagnostics,
    )

    assert signal is None
    assert diagnostics == {"htf_retest_reject_no_touch_in_retest_window": 1}


def test_simulate_rr_threshold_is_configurable_and_reports_1000_inr_notional():
    candles = [
        bar(0, 100, 101, 99, 100),
        bar(1, 100, 101, 99.5, 100.5),
        bar(2, 100.5, 102, 100, 101),
    ]
    signals = [{
        "signal_index": 0, "side": "LONG", "stop": 99, "target": 102.4,
        "setup": "RR_TEST", "poi_module": "TEST_POI",
        "liquidity_source": "PDL", "bias": "BULLISH",
    }]
    assert _simulate(candles, signals, max_hold=2, min_rr=2.5) == []
    trades = _simulate(candles, signals, max_hold=2, min_rr=2.0)
    assert len(trades) == 1
    assert trades[0]["fixed_1000_inr"]["position_notional_inr"] == 1000.0
    assert trades[0]["fixed_1000_inr"]["fees_slippage_inr"] == 1.4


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
    assert report["engine"] == "guardeer_smc_v2_3_mtf_direction_diagnostics"
    assert report["timeframe"] == "15m"
    assert report["max_hold_hours"] == 24
    assert set(report["direction_reversal_diagnostic"]["segments"]) == {"research", "validation", "test"}
    assert report["candles"] == len(candles)
    assert set(report["segments"]) == {"research", "validation", "test"}
    assert set(report["hierarchical_context_aligned_segments"]) == {"research", "validation", "test"}
    assert report["hierarchical_context_aligned_portfolio_signals"] <= report["selected_portfolio_signals"]
    assert set(report["pd_filtered_segments"]) == {"research", "validation", "test"}
    assert report["pd_filtered_portfolio_signals"] <= report["selected_portfolio_signals"]
    assert len(report["strategies"]) == 12
    for name in ("research", "validation", "test"):
        assert report["segments"][name]["trades"] == len(report["trades"][name])
        assert report["pd_filtered_segments"][name]["trades"] == len(report["pd_filtered_trades"][name])
    for module in report["strategies"].values():
        assert module["pd_aligned_signals"] <= module["candidate_signals"]
        assert set(module["pd_aligned"]["segments"]) == {"research", "validation", "test"}
        assert module["hierarchical_context_aligned"]["candidate_signals"] <= module["candidate_signals"]
        assert set(module["hierarchical_context_aligned"]["segments"]) == {"research", "validation", "test"}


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


def test_rejection_confirmation_executes_next_bar_not_retrospective_midpoint():
    candles = [
        bar(0, 100, 101, 99.5, 100.7),  # retest/rejection known only at this close
        bar(1, 100, 102.8, 99.8, 102.5),  # next-bar open entry
        bar(2, 102.5, 104, 102, 103.5),
    ]
    signals = [{
        "signal_index": 0, "side": "LONG", "entry_mode": "NEXT_OPEN_AFTER_REJECTION",
        "entry_reference": 100, "confirmation_close": 100.7,
        "stop": 99, "target": 103,
        "setup": "TEST", "poi_module": "TEST_POI",
        "liquidity_source": "PDL", "bias": "BULLISH",
    }]
    trades = _simulate(candles, signals, fee_bps=5, slippage_bps=2, max_hold=3)
    assert len(trades) == 1
    assert trades[0]["entry_mode"] == "NEXT_OPEN_AFTER_REJECTION"
    assert trades[0]["entry"] == 100
    assert trades[0]["entry_time"] == candles[1]["t"]
    assert trades[0]["outcome"] == "WIN"


def test_premium_discount_is_an_ablation_tag_not_a_signal_gate():
    assert _pd_location_aligned({"premium_discount": "DISCOUNT"}, "LONG")
    assert _pd_location_aligned({"premium_discount": "PREMIUM"}, "SHORT")
    assert not _pd_location_aligned({"premium_discount": "PREMIUM"}, "LONG")
    assert not _pd_location_aligned({"premium_discount": "DISCOUNT"}, "SHORT")


def test_parent_timeframe_bias_is_not_overruled_by_lower_timeframe_countertrend():
    tags = _hierarchical_context_tags(
        "BULLISH",
        {
            "1mo": "BULLISH", "1w": "BULLISH", "1d": "BULLISH", "4h": "BULLISH",
            "1h": "BEARISH", "30m": "BEARISH", "15m": "BULLISH", "5m": "BEARISH",
        },
        "BULLISH",
    )
    assert tags["parent_timeframe_context_aligned"] is True
    assert tags["hierarchical_context_state"] == "PARENT_ALIGNED_LTF_COUNTERTREND"
    assert tags["hierarchy_countertrend_frames"] == "1h|30m|5m"
    assert tags["hierarchy_aligned_frames"] == "15m"
    assert tags["hierarchy_parent_bias"] == "BULLISH"


def test_higher_timeframe_conflict_blocks_parent_context_ablation():
    tags = _hierarchical_context_tags(
        "BULLISH",
        {"1d": "BULLISH", "4h": "BEARISH", "1h": "BULLISH", "15m": "BULLISH"},
        "BULLISH",
    )
    assert tags["parent_timeframe_context_aligned"] is False
    assert tags["hierarchical_context_state"] == "4H_STRUCTURE_CONFLICT"

    narrative_conflict = _hierarchical_context_tags(
        "BULLISH",
        {"1d": "BULLISH", "4h": "BULLISH", "1h": "BULLISH"},
        "BEARISH",
    )
    assert narrative_conflict["parent_timeframe_context_aligned"] is False
    assert narrative_conflict["hierarchical_context_state"] == "DAILY_NARRATIVE_CONFLICT"

def test_bos_wick_sweep_requires_later_body_close_beyond_sweep_wick():
    reference = {"kind": "STH", "index": 10, "price": 100.0}
    pending = {}

    # First candle wicks above the swing but closes back below it.
    event = _classify_structure_break(
        "BULLISH", 99.0, latest_high=reference,
        bar_high=105.0, bar_low=98.0, pending_breaks=pending,
    )
    assert event is None
    assert pending[("BOS_UP", 10)]["wick_level"] == 105.0

    # A close beyond the old swing but still below the sweep wick is not BOS.
    event = _classify_structure_break(
        "BULLISH", 101.0, latest_high=reference,
        bar_high=103.0, bar_low=99.0, pending_breaks=pending,
    )
    assert event is None

    # The next body close beyond the prior wick confirms the BOS.
    event = _classify_structure_break(
        "BULLISH", 106.0, latest_high=reference,
        bar_high=106.0, bar_low=102.0, pending_breaks=pending,
    )
    assert event is not None
    assert event["kind"] == "BOS_UP"
    assert event["level"] == 105.0
    assert event["wick_confirmed"] is True


def test_choch_wick_sweep_requires_later_body_close_beyond_sweep_wick():
    reference = {"kind": "ITH", "index": 8, "price": 110.0}
    pending = {}

    # In a bearish parent structure, the first upside wick is not CHoCH.
    event = _classify_structure_break(
        "BEARISH", 108.0, protected_high=reference,
        bar_high=115.0, bar_low=107.0, pending_breaks=pending,
    )
    assert event is None
    assert pending[("CHOCH_UP", 8)]["wick_level"] == 115.0

    # Closing above the original ITH but below the sweep wick still fails.
    event = _classify_structure_break(
        "BEARISH", 112.0, protected_high=reference,
        bar_high=113.0, bar_low=109.0, pending_breaks=pending,
    )
    assert event is None

    event = _classify_structure_break(
        "BEARISH", 116.0, protected_high=reference,
        bar_high=116.0, bar_low=111.0, pending_breaks=pending,
    )
    assert event is not None
    assert event["kind"] == "CHOCH_UP"
    assert event["level"] == 115.0
    assert event["protected"] is True
    assert event["wick_confirmed"] is True


def test_choch_requires_protected_intermediate_swing_not_minor_internal_pivot():
    high = {"kind": "STH", "index": 12, "price": 110}
    low = {"kind": "STL", "index": 14, "price": 96}
    protected_low = {"kind": "ITL", "index": 8, "price": 94}
    assert _classify_structure_break(
        "BULLISH", 95, latest_high=high, latest_low=low,
        protected_low=protected_low,
    ) is None
    event = _classify_structure_break(
        "BULLISH", 93, latest_high=high, latest_low=low,
        protected_low=protected_low,
    )
    assert event["kind"] == "CHOCH_DOWN"
    assert event["reference_kind"] == "ITL"
    assert event["protected"] is True


def test_bearish_choch_requires_protected_ith_body_close():
    protected_high = {"kind": "ITH", "index": 5, "price": 106}
    local_high = {"kind": "STH", "index": 9, "price": 104}
    assert _classify_structure_break(
        "BEARISH", 105, latest_high=local_high,
        protected_high=protected_high,
    ) is None
    event = _classify_structure_break(
        "BEARISH", 107, latest_high=local_high,
        protected_high=protected_high,
    )
    assert event["kind"] == "CHOCH_UP"
    assert event["reference_kind"] == "ITH"


def test_metrics_do_not_compound_fixed_notional_and_no_loss_pf_is_undefined():
    trades = [
        {"net_r": 1.0, "fixed_10000_inr": {"net_pnl_inr": 50.0},
         "risk_100_inr_model": {"net_pnl_inr": 5.0}},
        {"net_r": 0.5, "fixed_10000_inr": {"net_pnl_inr": 50.0},
         "risk_100_inr_model": {"net_pnl_inr": 4.0}},
    ]
    metrics = _metrics(trades)
    assert metrics["profit_factor"] is None
    assert metrics["profit_factor_status"] == "NO_LOSSES_IN_SAMPLE"
    assert metrics["fixed_10000_inr_net_pnl"] == 100.0
    assert metrics["risk_100_inr_model_net_pnl"] == 9.0
    assert metrics["net_return_pct"] == 1.0


def test_bpr_confluence_is_not_available_before_its_formation():
    zone = {"low": 99.0, "high": 101.0}
    bprs = [
        {"low": 99.5, "high": 100.5, "created_index": 12},
        {"low": 99.5, "high": 100.5, "created_index": 18},
    ]
    assert _zone_confluences(zone, bprs, available_at=15) == ["BPR"]
    assert _zone_confluences(zone, bprs, available_at=10) == []

def test_equal_high_pool_is_only_confirmed_after_both_swings():
    candles = [bar(i, 100, 102, 98, 100) for i in range(10)]
    structure = {
        "short_highs": [
            {"kind": "STH", "index": 1, "confirm_index": 2, "price": 110.00},
            {"kind": "STH", "index": 5, "confirm_index": 6, "price": 110.04},
        ],
        "short_lows": [],
    }
    pools = detect_equal_liquidity_pools(candles, structure, tolerance_bps=5.0)
    assert len(pools) == 1
    assert pools[0]["kind"] == "EQH"
    assert pools[0]["confirm_index"] == 6
    assert round(pools[0]["level"], 2) == 110.02


def test_external_sweep_choch_uses_first_confirmed_post_sweep_swing():
    candles = [
        bar(0, 100, 100.5, 99, 100),
        bar(1, 100, 101, 97, 99),        # external PDL sweep
        bar(2, 99, 102, 98, 100),        # first post-sweep swing high
        bar(3, 100, 101, 99, 100),       # confirms that swing
        bar(4, 100, 103, 99.5, 102.5),   # body-close through first swing
        bar(5, 102.5, 104, 101, 103),
        bar(6, 103, 104, 102, 103.5),
        bar(7, 103.5, 104, 103, 103.5),
        bar(8, 104, 105, 103.5, 105),    # close beyond the full prior wick
    ]
    structure = {
        "short_highs": [
            {"kind": "STH", "index": 2, "confirm_index": 3, "price": 102.0},
            {"kind": "STH", "index": 5, "confirm_index": 6, "price": 104.0},
        ],
        "short_lows": [],
    }
    sweep = {"index": 1, "side": "LONG", "source": "PDL", "level": 98.0}
    mss = _first_external_sweep_choch(candles, structure, sweep, max_wait=7)
    assert mss["kind"] == "EXTERNAL_CHOCH_UP"
    assert mss["index"] == 8
    assert mss["level"] == 104.0
    assert mss["wick_confirmed"] is True
    assert mss["swing_index"] == 2


def test_equal_low_sweep_requires_wick_through_and_close_back():
    candles = [bar(i, 100, 101, 99, 100) for i in range(8)]
    candles[7] = bar(7, 100, 101, 97, 100.5)
    structure = {
        "short_highs": [],
        "short_lows": [
            {"kind": "STL", "index": 1, "confirm_index": 2, "price": 98.00},
            {"kind": "STL", "index": 4, "confirm_index": 5, "price": 98.02},
        ],
    }
    contexts = [{"bias": "BULLISH", "pdh": 105, "pdl": 99.5} for _ in candles]
    events = detect_liquidity_sweeps(candles, structure, {"contexts": contexts})
    assert any(e["index"] == 7 and e["source"] == "EQUAL_LOW" and e["side"] == "LONG" for e in events)


def test_poi2_selects_fresh_preexisting_ob_beyond_idm_and_skips_consumed_zone():
    candles = [bar(i, 100, 100.5, 99.5, 100) for i in range(10)]
    # The nearer OB was tapped and rejected; the next lower OB remains untouched.
    candles[4] = bar(4, 98.8, 99.2, 98.2, 98.8)
    candles[8] = bar(8, 99.6, 100.0, 99.3, 99.5)
    blocks = [
        {"kind": "AOB", "side": "LONG", "low": 98.0, "high": 99.0,
         "created_index": 1, "mid": 98.5, "source_index": 1},
        {"kind": "AOB", "side": "LONG", "low": 96.0, "high": 97.0,
         "created_index": 2, "mid": 96.5, "source_index": 2},
    ]
    selected = _select_first_fresh_ob_beyond_idm(
        candles, blocks, "LONG", level=100.0, idm_index=6, failed_at=8
    )
    assert selected is blocks[1]


def test_poi3_finds_last_opposing_block_before_choch_not_only_event_bar_ob():
    candles = [bar(i, 100, 101, 99, 100) for i in range(10)]
    candles[6] = bar(6, 100.5, 101.0, 98.0, 99.0)  # last opposing candle
    candles[7] = bar(7, 99.0, 103.0, 98.8, 102.5)   # CHoCH displacement
    event = {"kind": "CHOCH_UP", "index": 7, "side": "LONG"}
    block = _last_opposing_block_before_choch(candles, event, [])
    assert block is not None
    assert block["kind"] == "AOB"
    assert block["source_index"] == 6
    assert block["created_index"] == 7
    assert block["available_index"] == 7


def test_bias_context_exposes_causal_fractal_narrative_and_ote_proxy():
    candles = []
    previous = 100.0
    width = 5 * 60 * 1000
    for i in range(90 * 24 * 12):
        close = previous + 0.01 + 0.65 * math.sin(i / 17) + 0.25 * math.sin(i / 5)
        op = previous
        candles.append(bar(
            i, op, max(op, close) + 0.12, min(op, close) - 0.12, close,
            width=width,
        ))
        previous = close
    structure = map_structure(candles)
    context = build_bias_context(
        candles, base_minutes=5, execution_structure=structure
    )
    latest = context["contexts"][-1]
    assert latest["fractal_frames_available"] >= 2
    assert latest["fractal_trend_4h"] != "UNAVAILABLE"
    assert latest["fractal_trend_1h"] != "UNAVAILABLE"
    assert latest["fractal_trend_1w"] != "UNAVAILABLE"
    # A 90-day synthetic fixture does not contain enough completed monthly pivots.
    assert latest["fractal_trend_1mo"] == "UNAVAILABLE"
    assert latest["daily_narrative_side"] in ("BULLISH", "BEARISH", "NEUTRAL")
    assert latest["hierarchical_context_state"] in (
        "NO_DIRECTIONAL_PARENT", "DAILY_NARRATIVE_CONFLICT", "4H_STRUCTURE_CONFLICT",
        "PARENT_ALIGNED_LTF_COUNTERTREND", "PARENT_ALIGNED_LTF_ALIGNED",
        "PARENT_ALIGNED_LTF_NEUTRAL_OR_UNAVAILABLE",
    )
    assert "1w:" in latest["timeframe_hierarchy_signature"]
    assert "dealing_range_high" not in latest or latest["dealing_range_high"] >= latest["dealing_range_low"]
    assert latest["ote_proxy_source"] == "20_COMPLETED_DAY_RANGE_NOT_IMPULSE_LEG"
    assert "15m" in context["timeframes"]



def test_poi3_block_is_consumed_if_it_was_tapped_before_choch_confirmation():
    candles = [bar(i, 100, 101, 99, 100) for i in range(10)]
    candles[6] = bar(6, 100.5, 101.0, 98.0, 99.0)  # source opposing candle
    candles[7] = bar(7, 101.5, 102.5, 101.2, 102.0)  # full departure beyond block
    candles[8] = bar(8, 100.0, 102.5, 98.5, 101.5)  # later retest after departure
    candles[9] = bar(9, 101.5, 103.0, 101.0, 102.5)  # CHoCH confirmation
    event = {"kind": "CHOCH_UP", "index": 9, "side": "LONG"}
    block = _last_opposing_block_before_choch(candles, event, [])
    assert block is not None
    assert block["source_index"] == 6
    assert block["created_index"] == 9
    assert block["available_index"] == 9
    assert not _zone_fresh_through(candles, block, "LONG", event["index"])


def test_limit_entry_does_not_claim_target_hit_before_fill_on_same_candle():
    candles = [
        bar(0, 104, 105, 103, 104),
        bar(1, 105, 110, 99, 109),  # limit 100 touched; high could precede fill
        bar(2, 105, 106, 101, 103),
        bar(3, 103, 105, 102, 104),
    ]
    signal = {
        "signal_index": 1, "side": "LONG", "entry_mode": "LIMIT_POI_MID",
        "entry_limit": 100.0, "stop": 95.0, "target": 108.0,
        "planned_rr": 1.6, "setup": "TEST", "poi_module": "TEST",
        "liquidity_source": "TEST", "bias": "BULLISH",
    }
    trades = _simulate(candles, [signal], fee_bps=0, slippage_bps=0, max_hold=2)
    assert len(trades) == 1
    assert trades[0]["entry"] == 100.0
    assert trades[0]["outcome"] == "TIME"


def test_limit_order_gap_through_fills_at_better_open():
    candles = [
        bar(0, 100, 101, 99, 100),
        bar(1, 98.0, 99.0, 97.0, 98.5),  # opens below a buy limit at 100
        bar(2, 98.5, 99.0, 97.5, 98.0),
        bar(3, 98.0, 99.0, 97.0, 98.5),
    ]
    signal = {
        "signal_index": 1, "side": "LONG", "entry_mode": "LIMIT_POI_MID",
        "entry_limit": 100.0, "stop": 95.0, "target": 110.0,
        "planned_rr": 2.0, "setup": "TEST", "poi_module": "TEST",
        "liquidity_source": "TEST", "bias": "BULLISH",
    }
    audit = audit_signal_fills(candles, [signal], fee_bps=0, slippage_bps=0)
    assert audit["details"][0]["decision"] == "eligible"
    assert audit["details"][0]["entry_price"] == 98.0


def test_simulator_preserves_lecture_context_tags_in_trade_record():
    candles = [
        bar(0, 100, 101, 99.5, 100.7),
        bar(1, 100, 102.8, 99.8, 102.5),
        bar(2, 102.5, 104, 102, 103.5),
    ]
    signal = {
        "signal_index": 0, "side": "LONG", "entry_mode": "NEXT_OPEN_AFTER_REJECTION",
        "entry_reference": 100, "confirmation_close": 100.7,
        "stop": 99, "target": 103,
        "setup": "TEST", "poi_module": "TEST_POI",
        "liquidity_source": "PDL", "bias": "BULLISH",
        "fractal_aligned": True, "narrative_aligned": True,
        "ote_aligned": False, "lecture_1_11_context_aligned": True,
        "fractal_trend_signature": "1d:BULLISH|4h:BULLISH",
    }
    trades = _simulate(candles, [signal], max_hold=3)
    assert len(trades) == 1
    assert trades[0]["fractal_aligned"] is True
    assert trades[0]["narrative_aligned"] is True
    assert trades[0]["ote_aligned"] is False
    assert trades[0]["lecture_1_11_context_aligned"] is True
    assert trades[0]["fractal_trend_signature"] == "1d:BULLISH|4h:BULLISH"



def test_daily_narrative_preindexed_zone_is_available_until_its_first_touch():
    daily = [
        {"t": i, "o": 85, "h": 87, "l": 83, "c": 85}
        for i in range(5)
    ]
    daily[1] = {"t": 1, "o": 85, "h": 88, "l": 84, "c": 86}
    daily[3] = {"t": 3, "o": 86, "h": 92, "l": 90.5, "c": 91}
    zone = {
        "kind": "FVG", "low": 90.0, "high": 91.0, "created_index": 1,
    }
    indexed = _index_daily_zone_first_touches(daily, [zone])
    assert indexed[0][1] == 3

    structure = {"short_highs": [], "short_lows": []}
    before_touch = _daily_narrative_destination(
        daily, 2, "LONG", structure, indexed
    )
    after_touch = _daily_narrative_destination(
        daily, 3, "LONG", structure, indexed
    )
    assert before_touch["kind"] == "FVG"
    assert before_touch["level"] == 90.0
    assert after_touch["kind"] is None


def test_direction_reversal_mirrors_stop_target_about_actual_entry():
    candles = [
        bar(0, 100, 101, 99, 100),
        bar(1, 102, 103, 101, 102),  # actual next-open fill, not signal close
        bar(2, 102, 104, 100, 102),
    ]
    signals = [
        {"signal_index": 0, "side": "LONG", "stop": 98, "target": 108,
         "setup": "LONG_SETUP", "poi_module": "POI1", "entry_mode": "NEXT_OPEN"},
        {"signal_index": 0, "side": "SHORT", "stop": 106, "target": 96,
         "setup": "SHORT_SETUP", "poi_module": "POI4", "entry_mode": "NEXT_OPEN"},
    ]
    mirrored, skipped = _reverse_direction_signals(candles, signals)
    assert skipped == 0
    assert len(mirrored) == 2
    inverse_long = next(x for x in mirrored if x["direction_reversed_from"] == "LONG")
    inverse_short = next(x for x in mirrored if x["direction_reversed_from"] == "SHORT")
    assert inverse_long["side"] == "SHORT"
    assert inverse_long["stop"] == 106
    assert inverse_long["target"] == 96
    assert inverse_long["planned_rr"] == 1.5
    assert inverse_short["side"] == "LONG"
    assert inverse_short["stop"] == 98
    assert inverse_short["target"] == 108
    assert inverse_short["planned_rr"] == 1.5


def test_simulator_keeps_direction_reversal_origin_in_trade_record():
    candles = [
        bar(0, 100, 101, 99, 100),
        bar(1, 102, 103, 101, 102),
        bar(2, 102, 103, 100, 102),
    ]
    signal = {
        "signal_index": 0, "side": "SHORT", "stop": 104, "target": 98,
        "setup": "REVERSE_DIAGNOSTIC", "poi_module": "POI1",
        "liquidity_source": "PDL", "bias": "BULLISH",
        "direction_reversed": True, "direction_reversed_from": "LONG",
    }
    trade = _simulate(candles, [signal], max_hold=2)[0]
    assert trade["direction_reversed"] is True
    assert trade["direction_reversed_from"] == "LONG"


def test_limit_retest_uses_refined_entry_region_not_outer_ob_range():
    candles = [bar(i, 103, 104, 102, 103) for i in range(40)]
    candles[15] = bar(15, 102, 103, 101.5, 102.2)  # touches outer OB only
    candles[16] = bar(16, 100.0, 101.5, 99.8, 101.2)  # touches refined overlap

    structure = {"short_highs": [], "short_lows": []}
    contexts = [
        {"bias": "BULLISH", "h4_structure": "BULLISH",
         "pdh": 110.0, "dealing_range_high": 110.0}
        for _ in candles
    ]
    zone = {
        "kind": "OB", "side": "LONG", "low": 98.0, "high": 103.0,
        "entry_low": 100.0, "entry_high": 101.0, "mid": 100.5,
        "created_index": 1,
    }
    signal = _first_limit_retest_signal(
        candles, structure, {"contexts": contexts}, zone, "LONG",
        "ADV_AOB_RETEST", "OB_FVG_OVERLAP", start_index=15, max_wait=5,
    )
    assert signal is not None
    assert signal["signal_index"] == 16
    assert signal["entry_zone"] == [100.0, 101.0]
    assert signal["zone"] == [98.0, 103.0]


def test_parent_poi_rejection_uses_refined_ob_fvg_overlap():
    candles = [bar(i, 104, 105, 103, 104) for i in range(6)]
    # First candle trades into the outer OB but misses the refined FVG overlap.
    candles[2] = bar(2, 103, 105, 101.5, 104.5)
    # Later candle reaches the refined region and closes bullish above its midpoint.
    candles[3] = bar(3, 100.2, 102, 99.8, 101.5)
    zone = {
        "low": 98.0, "high": 106.0, "mid": 100.5,
        "entry_low": 100.0, "entry_high": 101.0,
    }
    index, reason = _first_zone_rejection(candles, zone, "LONG", 1, 4)
    assert index == 3
    assert reason is None


def test_htf_poi_touch_before_structure_confirmation_consumes_zone():
    candles = [bar(i, 103, 104, 102, 103) for i in range(7)]
    candles[3] = bar(3, 99.5, 100.5, 98.8, 100.2)  # retests before CHoCH is confirmed
    zone = {
        "low": 98.0, "high": 102.0, "mid": 99.5,
        "entry_low": 99.0, "entry_high": 100.0,
        "source_index": 1, "source_end_index": 2,
        "created_index": 4, "available_index": 4,
    }
    index, reason = _first_zone_rejection(candles, zone, "LONG", 5, 2)
    assert index is None
    assert reason == "consumed_touch_before_availability"


def test_htf_poi_requires_rejection_on_its_first_touch():
    # Pre-touch candles stay fully above the bullish POI.
    candles = [bar(i, 103, 104, 102, 103) for i in range(6)]
    zone = {"low": 99.0, "high": 101.0, "mid": 100.0}

    # First touch closes red, so the POI is consumed even though a later bar
    # would have produced a bullish rejection.
    candles[2] = bar(2, 101.2, 101.5, 100.2, 100.8)
    candles[3] = bar(3, 100.0, 102.0, 100.5, 101.5)
    index, reason = _first_zone_rejection(candles, zone, "LONG", 1, 4)
    assert index is None
    assert reason == "first_touch_no_rejection"

    # A directional close from the first touch is accepted.
    candles[2] = bar(2, 100.0, 102.0, 100.5, 101.5)
    index, reason = _first_zone_rejection(candles, zone, "LONG", 1, 4)
    assert index == 2
    assert reason is None


def test_5m_backtest_enables_lecture6_15m_poi_to_5m_mss_path():
    candles = []
    previous = 100.0
    for i in range(45 * 288):
        close = previous + 0.01 + 0.35 * math.sin(i / 91) + 0.12 * math.sin(i / 17)
        op = previous
        candles.append(bar(
            i, op, max(op, close) + 0.18, min(op, close) - 0.18,
            close, width=5 * 60 * 1000,
        ))
        previous = close
    report = run_backtest(candles)
    assert report["timeframe"] == "5m"
    assert report["max_hold_bars"] == 288
    assert report["diagnostics"]["stage_counts"]["htf_ltf_status"] == "COMPLETED"
    assert report["diagnostics"]["stage_counts"]["h1_ltf_status"] == "COMPLETED"
