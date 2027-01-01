#!/usr/bin/env python3
"""Isolated Binance research data fetcher retaining aggressor-volume kline fields.

Historical runs prefer official data.binance.vision ZIP archives because the
REST API can rate-limit or geographically deny GitHub-hosted runners. If explicitly
requested, the public REST endpoint remains available for a recent-history probe.
"""
from __future__ import annotations

import csv
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import date, datetime, timedelta, timezone

BASE_URL = "https://api.binance.com/api/v3/klines"
ARCHIVE_BASE = "https://data.binance.vision/data/spot"
SYMBOL = "BTCUSDT"


def _get(url: str, timeout: int = 25):
    request = urllib.request.Request(
        url, headers={"User-Agent": "ChartLab-Research-V2.1/1.0"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _timestamp_ms(value) -> int:
    """Binance spot archives switched to microsecond timestamps from 2025-01-01."""
    stamp = int(value)
    return stamp // 1000 if stamp >= 100_000_000_000_000 else stamp


def _normalise(rows):
    result = []
    for row in rows:
        if len(row) < 11:
            raise ValueError(f"Unexpected Binance kline row length: {len(row)}")
        result.append({
            "t": _timestamp_ms(row[0]), "o": float(row[1]), "h": float(row[2]),
            "l": float(row[3]), "c": float(row[4]), "v": float(row[5]),
            "close_t": _timestamp_ms(row[6]), "qv": float(row[7]),
            "trade_count": int(row[8]),
            "taker_buy_base": float(row[9]),
            "taker_buy_quote": float(row[10]),
        })
    return result


def _archive_url(interval: str, year: int, month: int, day: int | None = None) -> str:
    if day is None:
        filename = f"{SYMBOL}-{interval}-{year:04d}-{month:02d}.zip"
        return f"{ARCHIVE_BASE}/monthly/klines/{SYMBOL}/{interval}/{filename}"
    filename = f"{SYMBOL}-{interval}-{year:04d}-{month:02d}-{day:02d}.zip"
    return f"{ARCHIVE_BASE}/daily/klines/{SYMBOL}/{interval}/{filename}"


def _download_archive_rows(url: str, timeout: int = 90):
    request = urllib.request.Request(
        url, headers={"User-Agent": "ChartLab-Research-V2.1/1.0"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        payload = response.read()
    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
        csv_names = [name for name in archive.namelist() if name.lower().endswith(".csv")]
        if not csv_names:
            raise RuntimeError(f"No CSV found inside Binance archive: {url}")
        rows = []
        with archive.open(csv_names[0]) as raw:
            reader = csv.reader(io.TextIOWrapper(raw, encoding="utf-8"))
            for row in reader:
                if len(row) < 11:
                    continue
                try:
                    rows.extend(_normalise([row]))
                except (TypeError, ValueError):
                    # Binance archives can include a header row in some months.
                    if row and row[0].strip().lower() in ("open_time", "open time"):
                        continue
                    raise RuntimeError(f"Malformed Binance kline row in archive: {url}")
    return rows


def _fetch_archive_history(interval: str, days: int, max_candles: int, end_ms: int | None = None):
    """Fetch complete monthly files and completed daily files for the current month."""
    if int(days) <= 0 or int(max_candles) <= 0:
        raise ValueError("days and max_candles must be positive")
    end = int(end_ms if end_ms is not None else time.time() * 1000)
    start = end - int(days) * 86_400_000
    current = datetime.fromtimestamp(end / 1000, timezone.utc)
    first_month = datetime.fromtimestamp(start / 1000, timezone.utc).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    current_month = current.replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )

    rows = []
    # Leave a small publication buffer for the most recent daily archive files.
    safe_complete_day = current.date() - timedelta(days=2)
    month = first_month
    while (month.year, month.month) < (current_month.year, current_month.month):
        monthly_url = _archive_url(interval, month.year, month.month)
        try:
            rows.extend(_download_archive_rows(monthly_url))
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            # Some venues/files publish monthly ZIPs several days after month-end.
            # Fall back to the daily ZIPs for that month; do not fabricate the latest
            # candles if Binance has not published the newest daily file yet.
            day = month.date()
            if month.month == 12:
                next_month = month.replace(year=month.year + 1, month=1)
            else:
                next_month = month.replace(month=month.month + 1)
            last_day = (next_month - timedelta(days=1)).date()
            while day <= last_day:
                daily_url = _archive_url(interval, day.year, day.month, day.day)
                try:
                    rows.extend(_download_archive_rows(daily_url))
                except urllib.error.HTTPError as daily_exc:
                    if daily_exc.code == 404 and day > safe_complete_day:
                        break
                    if daily_exc.code == 404:
                        raise RuntimeError(
                            f"Missing historical Binance daily archive: {daily_url}"
                        ) from daily_exc
                    raise
                day += timedelta(days=1)
        if month.month == 12:
            month = month.replace(year=month.year + 1, month=1)
        else:
            month = month.replace(month=month.month + 1)

    # Binance publishes completed daily archives after their UTC day has ended.
    day = current_month.date()
    yesterday = current.date() - timedelta(days=1)
    while day <= yesterday:
        url = _archive_url(interval, day.year, day.month, day.day)
        try:
            rows.extend(_download_archive_rows(url))
        except urllib.error.HTTPError as exc:
            if exc.code == 404 and day > safe_complete_day:
                break
            if exc.code == 404:
                raise RuntimeError(
                    f"Missing completed Binance daily archive: {url}"
                ) from exc
            raise
        day += timedelta(days=1)

    unique = {
        row["t"]: row for row in rows
        if start <= row["t"] and row["close_t"] <= end
    }
    result = [unique[key] for key in sorted(unique)]
    if not result:
        raise RuntimeError("Binance public archives returned no candles")
    return result[:int(max_candles)]


def _fetch_api_history(interval: str, days: int, max_candles: int):
    """Recent-history REST mode; expected to be unavailable on some hosted IPs."""
    now = int(time.time() * 1000)
    start = now - int(days) * 86_400_000
    all_rows, cursor = [], start
    while cursor < now and len(all_rows) < int(max_candles):
        params = urllib.parse.urlencode({
            "symbol": SYMBOL, "interval": interval, "limit": 1000,
            "startTime": cursor, "endTime": now,
        })
        batch = _normalise(_get(BASE_URL + "?" + params))
        if not batch:
            break
        all_rows.extend(batch)
        next_cursor = batch[-1]["close_t"] + 1
        if next_cursor <= cursor:
            break
        cursor = next_cursor
        if len(batch) < 1000:
            break
        time.sleep(0.08)
    unique = {
        row["t"]: row for row in all_rows
        if row["t"] >= start and row["close_t"] <= now
    }
    result = [unique[key] for key in sorted(unique)][:int(max_candles)]
    if not result:
        raise RuntimeError("Binance REST API returned no completed candles")
    return result


def fetch_history(interval="5m", days=730, max_candles=220000, source="archive"):
    """Fetch completed candles; archive mode is the reproducible default."""
    if source == "archive":
        return _fetch_archive_history(interval, days, max_candles)
    if source == "api":
        return _fetch_api_history(interval, days, max_candles)
    if source == "auto":
        try:
            return _fetch_archive_history(interval, days, max_candles)
        except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError):
            return _fetch_api_history(interval, days, max_candles)
    raise ValueError("source must be one of: archive, api, auto")
