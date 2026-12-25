import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trade_engine"))

from delta_futures_backtest import (
    aggregate, latest, liquidation_price_proxy, maintenance_margin_rate,
    size_btc_to_inr_notional,
)


def bar(t, o=100.0, h=102.0, l=98.0, c=101.0):
    return {"t": t, "o": o, "h": h, "l": l, "c": c, "v": 1.0}


def test_latest_waits_for_the_actual_timeframe_close():
    hourly = [{"t": 0}, {"t": 3600}, {"t": 7200}]
    assert latest(hourly, 899, 900) == -1
    assert latest(hourly, 900, 900) == 0
    assert latest(hourly, 4499, 3600) == 0
    assert latest(hourly, 4500, 3600) == 1


def test_aggregate_keeps_only_complete_contiguous_bars():
    complete_hour = [bar(i * 300) for i in range(12)]
    hourly = aggregate(complete_hour, 3600)
    assert len(hourly) == 1
    assert hourly[0]["t"] == 0
    assert hourly[0]["o"] == 100.0
    assert hourly[0]["h"] == 102.0
    assert hourly[0]["l"] == 98.0
    assert hourly[0]["c"] == 101.0

    with_gap = complete_hour[:5] + complete_hour[6:]
    assert aggregate(with_gap, 3600) == []


def test_btc_quantity_conversion_includes_entry_price_and_rounds_down():
    quantity, actual_notional = size_btc_to_inr_notional(
        target_notional_inr=10000,
        entry_usd=50000,
        usd_inr=86,
        lot_btc=0.001,
    )
    assert quantity == 0.002
    assert actual_notional == 8600.0


def test_small_inr_notional_is_rejected_when_below_minimum_lot():
    quantity, actual_notional = size_btc_to_inr_notional(
        target_notional_inr=1000,
        entry_usd=50000,
        usd_inr=86,
        lot_btc=0.001,
    )
    assert quantity == 0.0
    assert actual_notional == 0.0


def test_published_base_and_scaled_maintenance_margin_rates():
    assert round(maintenance_margin_rate(100000), 6) == 0.0025
    assert round(maintenance_margin_rate(200000), 6) == 0.00375


def test_isolated_liquidation_price_proxy_long_and_short():
    long_px = liquidation_price_proxy("LONG", 50000, 5, 0.0025)
    short_px = liquidation_price_proxy("SHORT", 50000, 5, 0.0025)
    assert round(long_px, 2) == 40125.0
    assert round(short_px, 2) == 59875.0
