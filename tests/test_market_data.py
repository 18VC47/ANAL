import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trade_engine"))

from market_data import _archive_url, _normalise


def test_binance_klines_normalise_milliseconds_and_microseconds():
    millis = 1735689600000
    micros = millis * 1000
    rows = [
        [millis, "100", "102", "99", "101", "12", millis + 899999],
        [micros, "101", "103", "100", "102", "15", (millis + 900000) * 1000],
    ]
    result = _normalise(rows)
    assert result[0]["t"] == millis
    assert result[0]["close_t"] == millis + 899999
    assert result[1]["t"] == millis
    assert result[1]["close_t"] == millis + 900000
    assert result[0]["v"] == 12.0


def test_archive_url_uses_official_monthly_and_daily_layout():
    assert _archive_url("15m", 2026, 12) == (
        "https://data.binance.vision/data/spot/monthly/klines/"
        "BTCUSDT/15m/BTCUSDT-15m-2026-12.zip"
    )
    assert _archive_url("15m", 2026, 12, 27) == (
        "https://data.binance.vision/data/spot/daily/klines/"
        "BTCUSDT/15m/BTCUSDT-15m-2026-12-27.zip"
    )



def test_auto_source_falls_back_to_archives_on_http_429(monkeypatch):
    import urllib.error
    import market_data

    def raise_rate_limit(*args, **kwargs):
        raise urllib.error.HTTPError("https://api.binance.com", 429, "Too Many Requests", {}, None)

    expected = [{"t": 1, "o": 1, "h": 1, "l": 1, "c": 1, "v": 1, "close_t": 1}]
    monkeypatch.setattr(market_data, "_get", raise_rate_limit)
    monkeypatch.setattr(
        market_data, "_fetch_archive_history",
        lambda interval, days, max_candles, end_ms=None: expected,
    )
    assert market_data.fetch_history("15m", days=2, source="auto") == expected
