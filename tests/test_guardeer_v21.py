import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trade_engine"))

from guardeer_v21 import (
    aggregate_bars, aggregate_calendar, current_period_opens, confirmed_swings,
    detect_fvgs, detect_order_blocks, detect_liquidity_sweep_flags,
    detect_volume_imbalances, ema_series, rolling_mean, simulate, summarise,
    structure_map, intermediate_swings, first_full_fvg_fill,
    _poi_retest_geometry, _map_completed, _rvol, _select_filter_variant_on_train,
    idm_fvg_windows, _taker_buy_ratio, _poi_post_touch_metrics,
    _out_of_sample_edge_gate, _full_block_mitigation_hit,
    _fvg_retest_confirmation, _mss_direct_plan,
    _first_post_touch_choch, _is_1h_reversal_allowed,
    _first_post_touch_prior_swing_break,
    detect_lecture6_sweep_pois, add_lecture6_ob_poi_routes,
)


def bar(i, o, h, l, c, v=1.0, width=5 * 60 * 1000):
    t = 1704067200000 + i * width
    return {
        "t": t, "close_t": t + width - 1, "o": o, "h": h, "l": l,
        "c": c, "v": v,
    }


def test_aggregate_only_complete_contiguous_15m_bars_and_sum_volume():
    source = [bar(i, 10+i, 12+i, 9+i, 11+i, v=2) for i in range(6)]
    grouped = aggregate_bars(source, 15)
    assert len(grouped) == 2
    assert grouped[0]["o"] == 10
    assert grouped[0]["c"] == 13
    assert grouped[0]["v"] == 6
    broken = [dict(x) for x in source]
    broken[1]["t"] += 5 * 60 * 1000
    broken_groups = aggregate_bars(broken, 15)
    assert len(broken_groups) == 1
    assert broken_groups[0]["t"] == source[3]["t"]


def test_ema_uses_sma_seed_and_is_causal():
    values = [1, 2, 3, 4, 5, 6]
    ema = ema_series(values, 3)
    assert ema[:2] == [None, None]
    assert ema[2] == 2
    assert ema[3] == 3
    later = ema_series(values[:5], 3)
    assert ema[:5] == later


def test_rolling_volume_average_uses_only_trailing_bars():
    values = [2, 4, 6, 8]
    means = rolling_mean(values, 2)
    assert means == [None, 3, 5, 7]


def test_fvg_uses_inside_bar_compression_and_third_unit_close():
    bars = [
        bar(0, 9, 10, 8, 9),
        bar(1, 9.2, 9.7, 8.5, 9.3),  # inside mother
        bar(2, 10.4, 12, 10.2, 11.8),
        bar(3, 12, 13, 12, 12.8),
    ]
    zones = detect_fvgs(bars)
    assert any(z["side"] == "LONG" and z["created_index"] == 3
               and z["low"] == 10 and z["high"] == 12 for z in zones)


def test_confirmed_swing_waits_for_right_hand_candle():
    bars = [
        bar(0, 8, 9, 7, 8), bar(1, 9, 12, 8, 10),
        bar(2, 10, 10.5, 7.5, 9), bar(3, 9, 10, 8, 9),
    ]
    highs, lows = confirmed_swings(bars)
    peak = next(p for p in highs if p["index"] == 1)
    assert peak["confirm_index"] == 2
    assert peak["price"] == 12


def test_order_block_uses_multiple_opposing_candles_as_a_group():
    bars = [bar(i, 100, 101, 99, 100) for i in range(18)]
    bars[14] = bar(14, 100, 103, 97, 100)  # breaks the opposing/inside-bar group
    bars[15] = bar(15, 100, 101, 98.8, 99.0)
    bars[16] = bar(16, 99, 100, 97.8, 98.0)
    bars[17] = bar(17, 98, 105, 97.8, 104.5)
    structure = {
        "events": [{
            "kind": "BOS_UP", "index": 17, "side": "LONG",
            "level": 101.5, "swing_index": 12,
        }]
    }
    zones = detect_order_blocks(bars, structure, fvgs=[])
    assert len(zones) == 1
    assert zones[0]["kind"] == "AOB"
    assert zones[0]["source_indices"] == [15, 16]
    assert zones[0]["full_low"] == 97.8
    assert zones[0]["full_high"] == 101


def test_normal_ob_uses_only_candle_wick_segment_overlapping_fvg():
    bars = [bar(i, 10, 11, 9, 10) for i in range(18)]
    bars[15] = bar(15, 10, 11, 7, 9)
    bars[16] = bar(16, 10, 11, 8, 9)
    bars[17] = bar(17, 9, 16, 8.5, 15.5)
    structure = {"events": [{
        "kind": "BOS_UP", "index": 17, "side": "LONG",
        "level": 12, "swing_index": 12,
    }]}
    fvgs = [{"kind": "FVG", "side": "LONG", "low": 7.5, "high": 8.5,
             "created_index": 16, "mid": 8.0}]
    zones = detect_order_blocks(bars, structure, fvgs=fvgs)
    assert len(zones) == 1
    # No confirmed IDM anchor exists in this fixture, so the recent FVG
    # must not be attached arbitrarily; the group stays an AOB.
    assert zones[0]["kind"] == "AOB"
    assert zones[0]["low"] == zones[0]["full_low"]
    assert zones[0]["high"] == zones[0]["full_high"]


def test_aob_uses_full_block_and_fifty_percent_mean_threshold():
    zone = {"kind": "AOB", "low": 90, "high": 110,
            "full_low": 90, "full_high": 110, "mean_threshold": 100}
    assert _poi_retest_geometry(zone, None, 50) == (90.0, 110.0, 100.0)


def test_fresh_ob_uses_fvg_wick_overlap_but_fully_filled_ob_uses_mean_threshold():
    zone = {"kind": "OB", "low": 96, "high": 98,
            "full_low": 90, "full_high": 110, "mean_threshold": 100}
    assert _poi_retest_geometry(zone, None, 50) == (96.0, 98.0, None)
    assert _poi_retest_geometry(zone, 49, 50) == (90.0, 110.0, 100.0)
    assert _poi_retest_geometry(zone, 50, 50) == (96.0, 98.0, None)


def test_fvg_is_not_mitigated_by_partial_touch():
    candles = [
        bar(0, 12, 13, 11, 12), bar(1, 12, 14, 11.5, 13),
        bar(2, 13, 15, 12.5, 14),
        bar(3, 14, 14, 13.5, 13.8),
        bar(4, 13.8, 14.2, 12.2, 12.5),  # partial bullish FVG tap only
        bar(5, 12.5, 13.0, 10.9, 12.0),  # far edge fully filled
    ]
    fvg = {"side": "LONG", "low": 11.0, "high": 12.5}
    assert first_full_fvg_fill(candles, fvg, 3) == 5


def test_volume_imbalance_is_body_gap_not_raw_volume_spike():
    bars = [
        bar(0, 10, 11, 9, 10.5, v=100),
        bar(1, 12, 13, 11.5, 12.5, v=1),
    ]
    zones = detect_volume_imbalances(bars)
    assert len(zones) == 1
    assert zones[0]["kind"] == "VOLUME_IMBALANCE"
    assert zones[0]["low"] == 10.5
    assert zones[0]["high"] == 12


def test_simulator_enters_next_bar_open_and_deducts_two_sided_costs():
    candles = [bar(0, 100, 101, 99, 100), bar(1, 100, 103, 99, 102)]
    candles += [bar(i, 102, 103, 101, 102) for i in range(2, 10)]
    signal = {
        "signal_index": 0, "side": "LONG", "planned_rr": 2.0,
        "stop": 99, "target": 102, "net_return_pct": 0,
    }
    trades = simulate(candles, [signal], 0, len(candles), max_hold=2)
    assert len(trades) == 1
    assert trades[0]["entry"] == 100
    assert trades[0]["exit"] == 99
    assert trades[0]["outcome"] == "LOSS"  # same-bar stop/target collision is stop-first
    assert trades[0]["fees_slippage_pct"] > 0


def test_summary_distinguishes_fixed_notional_from_compounding():
    trades = [
        {"net_return_pct": 10, "net_pnl_1000": 100, "gross_pnl_1000": 110,
         "costs_1000": 10, "net_r": 1.0},
        {"net_return_pct": -5, "net_pnl_1000": -50, "gross_pnl_1000": -40,
         "costs_1000": 10, "net_r": -0.5},
    ]
    result = summarise(trades)
    assert result["fixed_1000_net_pnl_inr"] == 50
    assert result["fixed_10000_net_pnl_inr"] == 500
    assert result["compounded_1000_end_inr"] == 1045



def test_ith_itl_are_nested_pivots_among_confirmed_short_swings():
    highs = [
        {"kind": "STH", "index": 1, "confirm_index": 2, "price": 10},
        {"kind": "STH", "index": 5, "confirm_index": 6, "price": 14},
        {"kind": "STH", "index": 9, "confirm_index": 10, "price": 12},
    ]
    lows = [
        {"kind": "STL", "index": 2, "confirm_index": 3, "price": 7},
        {"kind": "STL", "index": 6, "confirm_index": 7, "price": 4},
        {"kind": "STL", "index": 10, "confirm_index": 11, "price": 5},
    ]
    ith, itl = intermediate_swings(highs, lows)
    assert len(ith) == len(itl) == 1
    assert ith[0]["kind"] == "ITH" and ith[0]["price"] == 14
    assert ith[0]["confirm_index"] == 10
    assert itl[0]["kind"] == "ITL" and itl[0]["price"] == 4
    assert itl[0]["confirm_index"] == 11


def test_nested_structure_exposes_separate_st_and_it_reference_swings():
    bars = [bar(i, 10, 11, 9, 10) for i in range(20)]
    bars[2] = bar(2, 10, 14, 9, 11)
    bars[6] = bar(6, 10, 16, 9, 11)
    bars[10] = bar(10, 10, 13, 9, 11)
    nested = structure_map(bars, nested=True)
    assert "short_highs" in nested and "highs" in nested
    assert all(p["kind"] == "ITH" for p in nested["highs"])


def test_calendar_aggregation_keeps_only_complete_utc_week():
    start = 1704067200000  # 2024-01-01 Monday 00:00 UTC
    daily = []
    for i in range(7):
        t = start + i * 24 * 60 * 60 * 1000
        daily.append({
            "t": t, "close_t": t + 24 * 60 * 60 * 1000 - 1,
            "o": 100+i, "h": 105+i, "l": 98+i, "c": 103+i,
            "v": 10, "high_t": t+12, "low_t": t+6,
        })
    weekly = aggregate_calendar(daily, "week")
    assert len(weekly) == 1
    assert weekly[0]["o"] == 100
    assert weekly[0]["c"] == 109
    assert weekly[0]["v"] == 70


def test_current_period_open_is_reset_at_utc_day_boundary():
    candles = [bar(0, 100, 101, 99, 100), bar(1, 102, 103, 101, 102)]
    candles[1]["t"] = candles[0]["t"] + 24 * 60 * 60 * 1000
    candles[1]["close_t"] = candles[1]["t"] + 5 * 60 * 1000 - 1
    opens = current_period_opens(candles, "day")
    assert opens == [100, 102]


def test_previous_completed_day_is_used_for_pdh_pdl_sweep():
    base = 1704067200000
    m15 = []
    for i in range(9):
        t = base + i * 15 * 60 * 1000
        m15.append({"t": t, "close_t": t + 15*60*1000 - 1,
                    "o": 100, "h": 101, "l": 99, "c": 100, "v": 1})
    bars5 = []
    for i in range(27):
        t = base + i * 5 * 60 * 1000
        high, low, close = 100.5, 99.5, 100
        if i == 8:
            high, close = 102, 100.5
        bars5.append({"t": t, "close_t": t + 5*60*1000 - 1,
                      "o": 100, "h": high, "l": low, "c": close, "v": 1})
    daily = [{"t": base-86400000, "close_t": base-1,
              "o": 100, "h": 101.5, "l": 98.5, "c": 100, "v": 1}]
    structure15 = structure_map(m15)
    m15_map = _map_completed(m15, bars5)
    d1_map = [0] * len(bars5)
    _, short_flags, sources = detect_liquidity_sweep_flags(
        bars5, m15, structure15, daily, m15_map, d1_map
    )
    assert short_flags[8] is True
    assert sources[8] == "PDH_SWEEP_RECLAIM"


def test_liquidity_sweep_cannot_use_pivot_before_right_candle_closes():
    base = 1704067200000
    m15 = []
    ranges = [(10, 8), (9, 7), (10, 8), (10, 9), (11, 9)]
    for i, (high, low) in enumerate(ranges):
        t = base + i * 15 * 60 * 1000
        m15.append({
            "t": t, "close_t": t + 15 * 60 * 1000 - 1,
            "o": 9, "h": high, "l": low, "c": 9.2, "v": 10,
        })
    bars5 = []
    for i in range(15):
        t = base + i * 5 * 60 * 1000
        low = 8
        close = 8.5
        if i == 8:  # last 5m candle of the pivot's right-hand 15m candle
            low, close = 6, 8
        if i == 9:  # first 5m bar after the 15m pivot is confirmed
            low, close = 6, 8
        bars5.append({
            "t": t, "close_t": t + 5 * 60 * 1000 - 1,
            "o": 8.5, "h": 9, "l": low, "c": close, "v": 1,
        })
    structure15 = structure_map(m15)
    m15_map = _map_completed(m15, bars5)
    long_flags, _, _ = detect_liquidity_sweep_flags(
        bars5, m15, structure15, [], m15_map, [0] * len(bars5)
    )
    assert long_flags[8] is False
    assert long_flags[9] is True


def test_rvol_uses_only_previous_completed_volume_bars():
    values = [10.0] * 22
    means = [None] + rolling_mean(values, 20)[:-1]
    # The current spike is compared with the 20 bars before it, not itself.
    values[21] = 30.0
    assert _rvol(values, means, 21) == 3.0
    # Changing a future bar cannot alter an earlier signal's RVOL.
    later_values = values[:]
    later_values[21] = 1000.0
    assert _rvol(later_values, means, 20) == 1.0


def test_filter_variant_selection_uses_only_train_metrics_and_requires_sample_gate():
    results = {
        "train_winner": {
            "segments": {
                "train": {"trades": 35, "profit_factor": 1.3, "expectancy_r": 0.2},
                "validation": {"profit_factor": 0.7},
                "test": {"profit_factor": 9.0},
            }
        },
        "test_cherry_pick": {
            "segments": {
                "train": {"trades": 8, "profit_factor": 3.0, "expectancy_r": 2.0},
                "validation": {"profit_factor": 1.0},
                "test": {"profit_factor": 100.0},
            }
        },
    }
    picked = _select_filter_variant_on_train(results)
    assert picked["selected_variant"] == "train_winner"
    assert picked["reason"] == "TRAIN_ONLY_EDGE_GATE_PASSED"


def test_filter_variant_selection_returns_no_edge_when_train_gate_fails():
    results = {
        "low_sample": {
            "segments": {
                "train": {"trades": 4, "profit_factor": 3.0, "expectancy_r": 1.0},
                "validation": {}, "test": {},
            }
        },
        "negative_edge": {
            "segments": {
                "train": {"trades": 50, "profit_factor": 0.8, "expectancy_r": -0.2},
                "validation": {}, "test": {},
            }
        },
    }
    picked = _select_filter_variant_on_train(results)
    assert picked["selected_variant"] is None
    assert picked["reason"].startswith("NO_TRAIN_VARIANT")


def test_idm_window_uses_first_internal_pullback_after_prior_same_direction_break():
    structure = {
        "events": [
            {"kind": "BOS_UP", "index": 10, "side": "LONG"},
            {"kind": "BOS_UP", "index": 30, "side": "LONG"},
        ],
        "short_lows": [
            {"index": 4, "confirm_index": 5, "price": 90},
            {"index": 14, "confirm_index": 15, "price": 95},
            {"index": 19, "confirm_index": 20, "price": 94},
        ],
        "short_highs": [],
    }
    windows = idm_fvg_windows(structure)
    assert windows[10]["idm_index"] == 4
    assert windows[10]["fvg_start_index"] == 4
    assert windows[30]["idm_index"] == 14
    assert windows[30]["fvg_end_index"] == 30


def test_ob_fvg_selection_is_anchored_from_idm_not_arbitrary_recent_gap():
    bars = [bar(i, 10, 11, 9, 10) for i in range(18)]
    bars[15] = bar(15, 10, 11, 7, 9)
    bars[16] = bar(16, 10, 11, 8, 9)
    bars[17] = bar(17, 9, 16, 8.5, 15.5)
    structure = {
        "events": [{
            "kind": "BOS_UP", "index": 17, "side": "LONG",
            "level": 12, "swing_index": 12,
        }],
        "short_lows": [{"index": 12, "confirm_index": 13, "price": 8.0}],
        "short_highs": [],
    }
    fvgs = [
        {"kind": "FVG", "side": "LONG", "low": 7.5, "high": 8.5,
         "created_index": 10, "mid": 8.0},  # before IDM: must be ignored
        {"kind": "FVG", "side": "LONG", "low": 7.5, "high": 8.5,
         "created_index": 16, "mid": 8.0},  # after IDM: valid overlap
    ]
    zones = detect_order_blocks(bars, structure, fvgs=fvgs)
    assert len(zones) == 1
    assert zones[0]["kind"] == "OB"
    assert zones[0]["fvg_indices"] == [16]
    assert zones[0]["idm_index"] == 12


def test_aggregate_bars_preserves_binance_aggressor_volume_fields():
    source = [bar(i, 10+i, 12+i, 9+i, 11+i, v=10) for i in range(3)]
    for i, candle in enumerate(source):
        candle.update({
            "qv": 100.0 + i,
            "trade_count": 20 + i,
            "taker_buy_base": 6.0 + i,
            "taker_buy_quote": 60.0 + i,
        })
    grouped = aggregate_bars(source, 15)
    assert len(grouped) == 1
    assert grouped[0]["v"] == 30
    assert grouped[0]["qv"] == 303.0
    assert grouped[0]["trade_count"] == 63
    assert grouped[0]["taker_buy_base"] == 21.0
    assert grouped[0]["taker_buy_quote"] == 183.0


def test_taker_buy_ratio_is_bounded_and_venue_volume_specific():
    assert _taker_buy_ratio({"v": 10, "taker_buy_base": 6}) == 0.6
    assert _taker_buy_ratio({"v": 0, "taker_buy_base": 0}) is None
    assert _taker_buy_ratio({"v": 10, "taker_buy_base": 12}) is None


def test_research_binance_normaliser_retains_taker_volume_and_trade_count():
    from research_market_data import _normalise
    row = [
        1704067200000, "42000", "42100", "41900", "42050", "12.5",
        1704067499999, "525625", 1234, "7.25", "304812.5", "0",
    ]
    result = _normalise([row])[0]
    assert result["v"] == 12.5
    assert result["qv"] == 525625.0
    assert result["trade_count"] == 1234
    assert result["taker_buy_base"] == 7.25
    assert result["taker_buy_quote"] == 304812.5


def test_poi_post_touch_metrics_exclude_touch_candle_and_separate_mitigation_from_close_invalidation():
    bars = [
        bar(0, 100, 120, 80, 100),  # touch candle: deliberately extreme; must be excluded
        bar(1, 100, 104, 98, 103),
        bar(2, 103, 106, 97, 105),
        bar(3, 105, 105, 89, 91),   # full wick mitigation, but close holds above full_low
        bar(4, 91, 92, 88, 89),     # close invalidates the bullish block
    ]
    zone = {"side": "LONG", "full_low": 90, "full_high": 110}
    result = _poi_post_touch_metrics(bars, zone, 0, 95, 100)
    assert result["touch_depth_pct"] == 100.0
    assert result["post_touch_24h_max_favourable_pct"] == 6.0
    assert result["post_touch_24h_max_adverse_pct"] == 12.0
    assert result["first_reaction_within_12h_index"] == 1
    assert result["full_mitigation_index"] == 3
    assert result["close_invalidation_index"] == 4
    assert result["fully_mitigated_within_24h"] is True
    assert result["close_invalidated_within_24h"] is True


def test_poi_post_touch_metrics_are_directionally_symmetric_for_short_zones():
    bars = [
        bar(0, 105, 120, 90, 105),
        bar(1, 105, 106, 99, 100),
        bar(2, 100, 108, 95, 97),
        bar(3, 97, 111, 96, 108),
    ]
    zone = {"side": "SHORT", "full_low": 100, "full_high": 110}
    result = _poi_post_touch_metrics(bars, zone, 0, 100, 105)
    assert result["touch_depth_pct"] == 100.0
    assert result["first_reaction_within_12h_index"] == 2
    assert result["full_mitigation_index"] == 3
    assert result["close_invalidation_index"] is None


def test_holdout_gate_requires_minimum_sample_and_positive_net_edge():
    good = {
        "trades": 20, "profit_factor": 1.05,
        "expectancy_r": 0.01, "max_drawdown_pct": 20.0,
    }
    assert _out_of_sample_edge_gate(good) is True
    assert _out_of_sample_edge_gate({**good, "trades": 19}) is False
    assert _out_of_sample_edge_gate({**good, "profit_factor": 1.04}) is False
    assert _out_of_sample_edge_gate({**good, "expectancy_r": 0.0}) is False
    assert _out_of_sample_edge_gate({**good, "max_drawdown_pct": 20.01}) is False
    assert _out_of_sample_edge_gate(None) is False



def test_full_block_wick_mitigation_consumes_long_and_short_pois():
    long_zone = {"side": "LONG", "full_low": 90.0, "full_high": 100.0}
    short_zone = {"side": "SHORT", "full_low": 100.0, "full_high": 110.0}
    assert not _full_block_mitigation_hit({"l": 90.01, "h": 99}, long_zone)
    assert _full_block_mitigation_hit({"l": 89.99, "h": 99}, long_zone)
    assert not _full_block_mitigation_hit({"l": 101, "h": 109.99}, short_zone)
    assert _full_block_mitigation_hit({"l": 101, "h": 110.01}, short_zone)



def test_fvg_retest_midpoint_close_ablation_is_separate_from_body_confirmation():
    long_zone = bar(0, 100, 103, 99, 101)
    assert _fvg_retest_confirmation(long_zone, "LONG", 100.5) == (True, True)

    long_bearish_body = bar(1, 102, 103, 100, 101)
    assert _fvg_retest_confirmation(long_bearish_body, "LONG", 100.5) == (True, False)

    short_bearish_body = bar(2, 100, 101, 97, 98)
    assert _fvg_retest_confirmation(short_bearish_body, "SHORT", 99.0) == (True, True)

    short_bullish_body = bar(3, 97, 100, 96, 99.5)
    assert _fvg_retest_confirmation(short_bullish_body, "SHORT", 99.0) == (False, False)



def test_mss_direct_entry_plan_uses_poi_invalidation_and_minimum_rr():
    long = _mss_direct_plan(
        "LONG", reference_entry=100, poi_low=95, poi_high=98,
        mss_level=101, atr=2, target=110, min_rr=1.5,
    )
    assert long is not None
    assert long["stop"] == 94.8
    assert long["target"] == 110
    assert long["planned_rr"] > 1.5

    short = _mss_direct_plan(
        "SHORT", reference_entry=100, poi_low=102, poi_high=105,
        mss_level=99, atr=2, target=90, min_rr=1.5,
    )
    assert short is not None
    assert short["stop"] == 105.2
    assert short["planned_rr"] > 1.5

    assert _mss_direct_plan(
        "LONG", 100, 95, 98, 101, 2, 103, min_rr=1.5
    ) is None



def test_1h_countertrend_fallback_requires_recent_sweep_and_explicit_mode():
    assert _is_1h_reversal_allowed("1H", "BEARISH", "LONG", True, True)
    assert _is_1h_reversal_allowed("1H", "BULLISH", "SHORT", True, True)
    assert _is_1h_reversal_allowed("1H", "NEUTRAL", "LONG", True, True)
    assert not _is_1h_reversal_allowed("1H", "BEARISH", "LONG", False, True)
    assert not _is_1h_reversal_allowed("1H", "BEARISH", "LONG", True, False)
    assert not _is_1h_reversal_allowed("4H", "BEARISH", "LONG", True, True)
    assert not _is_1h_reversal_allowed("1H", "BULLISH", "LONG", True, True)


def test_countertrend_fallback_waits_for_post_touch_15m_choch():
    structure = {
        "events": [
            {"kind": "CHOCH_UP", "index": 4, "swing_index": 3, "level": 101.0},
            {"kind": "CHOCH_UP", "index": 8, "swing_index": 7, "level": 103.0},
            {"kind": "CHOCH_DOWN", "index": 9, "swing_index": 8, "level": 99.0},
        ]
    }
    result = _first_post_touch_choch([], structure, touch15=5, side="LONG")
    assert result == {"index": 8, "swing_index": 7, "level": 103.0, "kind": "CHOCH_UP"}
    assert _first_post_touch_choch([], structure, touch15=9, side="LONG") is None



def test_simulate_can_backtest_predeclared_one_r_target_model():
    candles = [
        bar(0, 100.0, 100.2, 99.8, 100.0),
        bar(1, 100.0, 100.4, 99.5, 100.2),
        bar(2, 100.2, 101.2, 100.1, 101.0),
        bar(3, 101.0, 101.1, 100.8, 101.0),
    ]
    signal = {
        "signal_index": 0, "side": "LONG", "stop": 99.0,
        "target": 101.0, "planned_rr": 1.0,
    }
    # Existing legacy runs remain at 1.5R by default; the new matrix can
    # explicitly test a 1R model without changing old results.
    assert simulate(candles, [signal], 0, len(candles), fee_bps=0,
                    slippage_bps=0, max_hold=1) == []
    trades = simulate(candles, [signal], 0, len(candles), fee_bps=0,
                      slippage_bps=0, max_hold=1, min_rr=0.95)
    assert len(trades) == 1
    assert trades[0]["outcome"] == "WIN"


def test_prior_swing_break_uses_only_previously_confirmed_unbroken_pivot():
    bars = [
        bar(0, 100.0, 100.4, 99.8, 100.0),
        bar(1, 100.0, 100.5, 99.9, 100.1),
        bar(2, 100.1, 100.3, 99.8, 100.0),
        bar(3, 100.0, 100.6, 99.9, 100.2),
        bar(4, 100.2, 101.2, 100.1, 101.1),
    ]
    structure = {
        "highs": [{"index": 1, "confirm_index": 2, "price": 101.0}],
        "lows": [],
    }
    result = _first_post_touch_prior_swing_break(bars, structure, 3, "LONG", 10)
    assert result == {"index": 4, "swing_index": 1, "level": 101.0, "kind": "PRIOR_SWING_BREAK"}
    # If the same pivot had already been broken before POI touch, it is stale.
    bars[3] = bar(3, 100.0, 101.2, 99.9, 101.1)
    assert _first_post_touch_prior_swing_break(bars, structure, 3, "LONG", 10) is None


def test_lecture6_idm_ifsc_sweep_poi_is_causal_and_close_back():
    width = 60 * 60 * 1000
    candles = [
        bar(0, 100.0, 101.0, 99.5, 100.2, width=width),
        bar(1, 100.1, 101.1, 98.0, 100.8, width=width),
    ]
    pivot = {"index": 0, "confirm_index": 0, "price": 99.0}
    structure = {
        "snapshots": [
            {"trend": "NEUTRAL"},
            {"trend": "BULLISH", "short_swing_low": pivot, "swing_low": pivot},
        ],
        "events": [],
    }
    close5 = [candles[-1]["close_t"] + k * 5 * 60 * 1000 for k in range(1, 20)]
    zones = detect_lecture6_sweep_pois(candles, structure, "1H", close5)
    assert any(z["poi_path"] == "IDM_SWEEP_IFSC" and z["side"] == "LONG"
               and z["created_index"] == 1 for z in zones)
    assert any(z["poi_path"] == "ITH_ITL_SWEEP_IFSC" for z in zones)
    # A wick-only sweep without a close back above the level is not an IFSC POI.
    candles[1]["c"] = 98.5
    assert detect_lecture6_sweep_pois(candles, structure, "1H", close5) == []


def test_lecture6_first_and_last_ob_routes_are_distinct():
    structure = {
        "events": [
            {"kind": "BOS_UP", "side": "LONG", "index": 6, "level": 110.0},
        ],
        "short_lows": [
            {"index": 2, "confirm_index": 3, "price": 95.0},
            {"index": 4, "confirm_index": 5, "price": 98.0},
        ],
        "short_highs": [],
    }
    zones = [
        {"source_tf": "1H", "side": "LONG", "kind": "AOB", "created_index": 4,
         "full_low": 97.0, "full_high": 100.0},
        {"source_tf": "1H", "side": "LONG", "kind": "OB", "created_index": 6,
         "full_low": 99.0, "full_high": 102.0},
    ]
    routed = add_lecture6_ob_poi_routes(zones, structure, "1H")
    assert any(z["poi_path"] == "FIRST_OB_AFTER_IDM" and z["created_index"] == 4
               for z in routed)
    assert any(z["poi_path"] == "LAST_OB_BEFORE_BOS" and z["created_index"] == 6
               for z in routed)
