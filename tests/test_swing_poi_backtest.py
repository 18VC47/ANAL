import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trade_engine"))

from swing_poi_backtest import aggregate, confirmed_pivots, structure_direction


def _bar(ts, o, h, l, c, width=300_000):
    return {"t": ts, "close_t": ts + width - 1, "o": o, "h": h, "l": l, "c": c, "v": 1.0}


def test_aggregate_builds_utc_aligned_15m_bars():
    candles = [
        _bar(0, 10, 12, 9, 11),
        _bar(300_000, 11, 13, 10, 12),
        _bar(600_000, 12, 14, 11, 13),
        _bar(900_000, 13, 15, 12, 14),
    ]
    bars = aggregate(candles, 15)
    assert len(bars) == 2
    assert bars[0]["t"] == 0
    assert bars[0]["o"] == 10
    assert bars[0]["h"] == 14
    assert bars[0]["l"] == 9
    assert bars[0]["c"] == 13
    assert bars[0]["close_t"] == 899_999


def test_pivot_is_available_only_after_two_right_hand_candles_close():
    bars = [
        _bar(0, 10, 12, 9, 11),
        _bar(300_000, 11, 13, 10, 12),
        _bar(600_000, 12, 20, 11, 18),
        _bar(900_000, 12, 15, 10, 11),
        _bar(1_200_000, 10, 14, 9, 10),
    ]
    pivots = confirmed_pivots(bars, 2, 2, "5M")
    highs = [p for p in pivots if p["kind"] == "supply"]
    assert len(highs) == 1
    assert highs[0]["pivot_t"] == 600_000
    assert highs[0]["confirm_t"] == 1_499_999


def test_confirmed_swing_that_is_retested_before_confirmation_is_excluded():
    bars = [
        _bar(0, 10, 12, 9, 11),
        _bar(300_000, 11, 13, 10, 12),
        _bar(600_000, 12, 20, 11, 18),
        _bar(900_000, 12, 16, 10, 11),
        # Trades back into the pivot's wick-to-body supply band before confirmation.
        _bar(1_200_000, 10, 19, 9, 10),
    ]
    pivots = confirmed_pivots(bars, 2, 2, "5M")
    assert not any(p["kind"] == "supply" and p["pivot_t"] == 600_000 for p in pivots)


def test_four_hour_structure_needs_both_lower_highs_and_lower_lows():
    pivots = [
        {"kind": "supply", "price": 110, "confirm_t": 1},
        {"kind": "demand", "price": 90, "confirm_t": 2},
        {"kind": "supply", "price": 105, "confirm_t": 3},
        {"kind": "demand", "price": 85, "confirm_t": 4},
    ]
    assert structure_direction(pivots, 4) == -1
    assert structure_direction(pivots, 3) == 0
