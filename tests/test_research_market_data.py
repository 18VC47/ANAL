import csv
import io
import sys
import zipfile
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "trade_engine"))

import research_market_data as market


def _row(open_time, close_time, *, microseconds=False):
    if microseconds:
        open_time *= 1000
        close_time *= 1000
    return [
        open_time, "42000", "42100", "41900", "42050", "12.5",
        close_time, "525625", "1234", "7.25", "304812.5", "0",
    ]


def test_normalise_preserves_aggressor_fields_and_microsecond_timestamps():
    ms = 1_704_067_200_000
    row = _row(ms, ms + 299_999)
    parsed = market._normalise([row])[0]
    assert parsed["t"] == ms
    assert parsed["close_t"] == ms + 299_999
    assert parsed["v"] == 12.5
    assert parsed["qv"] == 525625.0
    assert parsed["trade_count"] == 1234
    assert parsed["taker_buy_base"] == 7.25
    assert parsed["taker_buy_quote"] == 304812.5

    newer = market._normalise([_row(ms, ms + 299_999, microseconds=True)])[0]
    assert newer["t"] == ms
    assert newer["close_t"] == ms + 299_999


def test_download_archive_rows_reads_all_binance_kline_columns(monkeypatch):
    stream = io.BytesIO()
    row = _row(1_704_067_200_000, 1_704_067_499_999)
    with zipfile.ZipFile(stream, "w", zipfile.ZIP_DEFLATED) as archive:
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(row)
        archive.writestr("BTCUSDT-5m.csv", buffer.getvalue())
    payload = stream.getvalue()

    class FakeResponse:
        def __enter__(self):
            return self
        def __exit__(self, *args):
            return False
        def read(self):
            return payload

    monkeypatch.setattr(market.urllib.request, "urlopen", lambda *args, **kwargs: FakeResponse())
    result = market._download_archive_rows("https://example.test/sample.zip")
    assert len(result) == 1
    assert result[0]["taker_buy_base"] == 7.25
    assert result[0]["trade_count"] == 1234


def test_archive_history_uses_only_completed_current_month_daily_files(monkeypatch):
    end = int(datetime(2024, 2, 3, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
    start = end - 2 * 86_400_000
    feb1 = int(datetime(2024, 2, 1, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
    feb2 = int(datetime(2024, 2, 2, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
    today = int(datetime(2024, 2, 3, tzinfo=timezone.utc).timestamp() * 1000)
    calls = []

    def fake_download(url):
        calls.append(url)
        day = int(url.rsplit("-", 1)[1].split(".")[0])
        open_time = {1: feb1, 2: feb2, 3: today}[day]
        return market._normalise([_row(open_time, open_time + 299_999)])

    monkeypatch.setattr(market, "_download_archive_rows", fake_download)
    rows = market._fetch_archive_history("5m", 2, 100, end_ms=end)

    assert [row["t"] for row in rows] == [feb1, feb2]
    assert len(calls) == 2
    assert all("2024-02-03" not in url for url in calls)



def test_archive_history_falls_back_to_daily_files_when_monthly_zip_is_delayed(monkeypatch):
    end = int(datetime(2024, 2, 1, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
    jan30 = int(datetime(2024, 1, 30, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
    requested = []

    def fake_download(url):
        requested.append(url)
        if "/monthly/" in url:
            raise market.urllib.error.HTTPError(url, 404, "Not published", None, None)
        filename = url.rsplit("/", 1)[-1].replace(".zip", "")
        day = int(filename.rsplit("-", 1)[1])
        day_start = int(datetime(2024, 1, day, 12, 0, tzinfo=timezone.utc).timestamp() * 1000)
        if day == 31:
            raise market.urllib.error.HTTPError(url, 404, "Not published", None, None)
        return [{
            "t": day_start, "close_t": day_start + 299_999,
            "o": 10.0, "h": 11.0, "l": 9.0, "c": 10.5, "v": 1.0,
            "qv": 10.5, "trade_count": 1,
            "taker_buy_base": 0.5, "taker_buy_quote": 5.25,
        }]

    monkeypatch.setattr(market, "_download_archive_rows", fake_download)
    rows = market._fetch_archive_history("5m", 2, 1000, end_ms=end)
    assert rows
    assert rows[0]["t"] == jan30
    assert all(row["t"] < end for row in rows)
    assert any("/monthly/" in url for url in requested)
    assert any("2024-01-30.zip" in url for url in requested)
