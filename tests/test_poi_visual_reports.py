import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trade_engine"))

import csv

from poi_visual_reports import (
    summarise_poi_journal, write_poi_lifecycle_csv, write_trade_charts_html,
    write_poi_touch_charts_html,
)


def test_poi_summary_distinguishes_touch_and_untouched_states():
    rows = [
        {"source_tf": "4H", "kind": "OB", "status": "TRADE_SIGNAL_CREATED",
         "first_touch_index": 12, "fully_mitigated_within_24h": False,
         "first_reaction_within_12h_index": 20},
        {"source_tf": "1H", "kind": "AOB", "status": "UNTOUCHED_EXPIRED",
         "first_touch_index": None},
        {"source_tf": "4H", "kind": "OB", "status": "INVALIDATED_BEFORE_FIRST_TOUCH",
         "first_touch_index": None},
    ]
    result = summarise_poi_journal(rows)
    assert result["total_pois"] == 3
    assert result["eligible_for_touch_observation"] == 3
    assert result["first_touched"] == 1
    assert result["never_touched_or_not_observed"] == 2
    assert result["first_touch_rate_pct"] == 33.33
    assert result["reaction_beyond_zone_within_12h"] == 1
    assert result["trade_signals_created"] == 1


def test_poi_lifecycle_csv_and_self_contained_trade_chart_are_written(tmp_path):
    rows = [{
        "poi_id": "4H|OB|LONG|1", "source_tf": "4H", "kind": "OB",
        "side": "LONG", "status": "TRADE_SIGNAL_CREATED",
        "zone_low": 99.0, "zone_high": 101.0,
    }]
    csv_path = write_poi_lifecycle_csv(rows, tmp_path / "poi.csv")
    with csv_path.open(encoding="utf-8") as handle:
        saved = list(csv.DictReader(handle))
    assert len(saved) == 1
    assert saved[0]["poi_id"] == rows[0]["poi_id"]

    candles = [
        {"t": 0, "close_t": 299999, "o": 100, "h": 102, "l": 99, "c": 101},
        {"t": 300000, "close_t": 599999, "o": 101, "h": 104, "l": 100, "c": 103},
        {"t": 600000, "close_t": 899999, "o": 103, "h": 105, "l": 101, "c": 102},
        {"t": 900000, "close_t": 1199999, "o": 102, "h": 103, "l": 98, "c": 99},
    ]
    trade = {
        "entry_i": 2, "exit_i": 3, "touch_index": 0, "signal_index": 1,
        "fvg_5m_index": 1, "side": "LONG", "poi_tf": "4H",
        "poi_module": "OB", "poi_zone": [99, 101], "entry_zone": [101, 102],
        "entry": 103, "stop": 98, "target": 110, "outcome": "LOSS",
        "net_pnl_10000": -40, "net_pnl_for_100_inr_risk": -4,
        "net_r": -0.4,
    }
    chart_path = write_trade_charts_html([*candles, *candles[1:]], [trade], tmp_path / "chart.html")
    document = chart_path.read_text(encoding="utf-8")
    assert "<svg" in document
    assert "POI first touch" in document
    assert "5M FVG created" in document
    assert "HTF POI" in document
    assert "₹-40.00" in document



def test_poi_touch_chart_shows_zone_and_no_touch_status(tmp_path):
    candles = [
        {"t": i * 300000, "close_t": i * 300000 + 299999,
         "o": 100 + i, "h": 102 + i, "l": 99 + i, "c": 101 + i}
        for i in range(8)
    ]
    pois = [{
        "poi_id": "4H|OB|LONG|1", "source_tf": "4H", "kind": "OB",
        "side": "LONG", "status": "UNTOUCHED_EXPIRED",
        "first_5m_index": 1, "first_touch_index": None,
        "zone_low": 99, "zone_high": 101, "full_low": 98, "full_high": 102,
    }]
    chart = write_poi_touch_charts_html(candles, pois, tmp_path / "poi.html")
    document = chart.read_text(encoding="utf-8")
    assert "<svg" in document
    assert "UNTOUCHED_EXPIRED" in document
    assert "No first touch observed" in document
    assert "Full block" in document
    assert "Active POI zone" in document
