import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trade_engine"))

from swing_poi_backtest_v4 import (
    cap_target_by_rr, poi_within_max_age, max_setup_wait_bars,
    update_zone_lifecycle, mss_break_after_pivot_confirmed, _target_zone,
    ema, rolling_mean,
)


def _bar(t, o, h, l, c, width=300_000):
    return {"t": t, "close_t": t + width - 1, "o": o, "h": h, "l": l, "c": c}


def _zone(kind="supply", confirm_t=599_999, source="1H"):
    return {"id": 1, "kind": kind, "confirm_t": confirm_t, "pivot_t": 0,
            "low": 100.0, "high": 110.0, "touched": False, "source": source}


def test_true_target_cap_uses_realized_risk():
    assert cap_target_by_rr(100, 98, 140, "LONG", 3) == 106


def test_ema_is_causal_and_seeded_by_first_period_average():
    result = ema([1, 2, 3, 4, 5], 3)
    assert result[:2] == [None, None]
    assert result[2] == 2
    assert result[3] > result[2]


def test_rolling_mean_uses_only_trailing_observations():
    assert rolling_mean([1, 2, 3, 4], 2) == [None, 1.5, 2.5, 3.5]


def test_target_zone_can_be_restricted_to_one_timeframe():
    near_15m = _zone("supply", 100, "15M")
    near_15m.update({"id": 2, "low": 115, "high": 120})
    far_1h = _zone("supply", 100, "1H")
    far_1h.update({"id": 3, "low": 130, "high": 135})
    picked = _target_zone([near_15m, far_1h], "LONG", 110, 1000, set(), {"1H"})
    assert picked[2] == 3


def test_true_target_cap_clips_short_target():
    assert cap_target_by_rr(100, 102, 60, "SHORT", 1.5) == 97


def test_poi_age_and_wait_boundaries():
    assert poi_within_max_age(0, 3_600_000, 1)
    assert not poi_within_max_age(0, 3_600_001, 1)
    assert max_setup_wait_bars(4) == 48


def test_first_touch_lifecycle_is_one_time():
    z = _zone()
    active, touched = update_zone_lifecycle([z], _bar(600_000, 105, 108, 102, 104), set())
    assert not active and touched == [z] and z["touched"]


def test_mss_cross_requires_prior_close_on_other_side():
    pivot = {"pivot_t": 600_000, "confirm_t": 1_199_999, "price": 105}
    previous = {"close_t": 1_499_999, "c": 104}
    current = {"close_t": 1_799_999, "c": 106}
    assert mss_break_after_pivot_confirmed("LONG", pivot, previous, current, 500_000)
