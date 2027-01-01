import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trade_engine"))

from swing_poi_backtest_v2 import (
    update_zone_lifecycle,
    mss_break_after_pivot_confirmed,
    _target_zone,
)


def _bar(t, o, h, l, c, width=300_000):
    return {"t": t, "close_t": t + width - 1, "o": o, "h": h, "l": l, "c": c}


def _zone(kind="supply", confirm_t=599_999):
    return {
        "id": 1, "kind": kind, "confirm_t": confirm_t,
        "pivot_t": 0, "low": 100.0, "high": 110.0,
        "touched": False,
    }


def test_confirmation_candle_cannot_be_used_as_first_retest():
    z = _zone("supply", 599_999)
    active, touched = update_zone_lifecycle([z], _bar(300_000, 105, 108, 102, 104), set())
    assert len(active) == 1
    assert touched == []
    assert z["touched"] is False


def test_first_touch_is_consumed_regardless_of_current_trend_or_open_trade():
    z = _zone("supply", 599_999)
    active, touched = update_zone_lifecycle([z], _bar(600_000, 105, 108, 102, 104), set())
    assert active == []
    assert touched == [z]
    assert z["touched"] is True


def test_open_gap_beyond_zone_invalidates_it():
    z = _zone("demand", 599_999)
    invalidated = set()
    active, touched = update_zone_lifecycle([z], _bar(600_000, 95, 99, 94, 98), invalidated)
    assert active == []
    assert touched == []
    assert z["id"] in invalidated


def test_target_zone_is_not_consumed_just_by_selecting_it():
    target = _zone("supply", 100)
    target.update({"id": 7, "low": 120.0, "high": 125.0})
    # Repeated target lookup should return the same untouched level.
    first = _target_zone([target], "LONG", 110.0, 1_000, set())
    second = _target_zone([target], "LONG", 110.0, 1_000, set())
    assert first == second
    assert first[2] == 7
    assert target["touched"] is False


def test_mss_break_must_happen_after_pivot_confirmation_and_poi_touch():
    pivot = {"pivot_t": 600_000, "confirm_t": 1_199_999, "price": 105.0}
    previous = {"close_t": 1_499_999, "c": 104.0}
    current = {"close_t": 2_399_999, "c": 106.0}
    assert mss_break_after_pivot_confirmed("LONG", pivot, previous, current, 500_000)


def test_mss_break_is_rejected_if_previous_close_already_broke_level():
    pivot = {"pivot_t": 600_000, "confirm_t": 1_199_999, "price": 105.0}
    previous = {"close_t": 1_499_999, "c": 106.0}
    current = {"close_t": 2_399_999, "c": 107.0}
    assert not mss_break_after_pivot_confirmed("LONG", pivot, previous, current, 500_000)


def test_mss_break_is_rejected_when_swing_pivot_predates_poi_touch():
    pivot = {"pivot_t": 400_000, "confirm_t": 1_199_999, "price": 105.0}
    previous = {"close_t": 1_499_999, "c": 104.0}
    current = {"close_t": 2_399_999, "c": 106.0}
    assert not mss_break_after_pivot_confirmed("LONG", pivot, previous, current, 500_000)
