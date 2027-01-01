"""Public Binance candle retrieval. No trading/account endpoints are used."""
import csv
import io
import json
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone
from config import BASE_URL, SYMBOL

ARCHIVE_BASE = "https://data.binance.vision/data/spot"


def _get(url, timeout=25):
    request = urllib.request.Request(
        url, headers={'User-Agent': 'ChartLab-Research/2.1'}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _timestamp_ms(value):
    """Binance spot archives switched to microsecond timestamps from 2025-01-01."""
    stamp = int(value)
    return stamp // 1000 if stamp >= 100_000_000_000_000 else stamp


def _normalise(rows):
    return [{
        't': _timestamp_ms(r[0]), 'o': float(r[1]), 'h': float(r[2]),
        'l': float(r[3]), 'c': float(r[4]), 'v': float(r[5]),
        'close_t': _timestamp_ms(r[6]),
    } for r in rows]


def _archive_url(interval, year, month, day=None):
    symbol = SYMBOL.upper()
    if day is None:
        filename = f"{symbol}-{interval}-{year:04d}-{month:02d}.zip"
        return f"{ARCHIVE_BASE}/monthly/klines/{symbol}/{interval}/{filename}"
    filename = f"{symbol}-{interval}-{year:04d}-{month:02d}-{day:02d}.zip"
    return f"{ARCHIVE_BASE}/daily/klines/{symbol}/{interval}/{filename}"


def _download_archive_rows(url, timeout=60):
    request = urllib.request.Request(
        url, headers={'User-Agent': 'ChartLab-Research/2.1'}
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
                if len(row) < 7:
                    continue
                try:
                    rows.append({
                        't': _timestamp_ms(row[0]),
                        'o': float(row[1]), 'h': float(row[2]),
                        'l': float(row[3]), 'c': float(row[4]),
                        'v': float(row[5]), 'close_t': _timestamp_ms(row[6]),
                    })
                except (TypeError, ValueError):
                    # Skip an optional CSV header row, not malformed numeric candles.
                    if row and row[0].strip().lower() in ("open_time", "open time"):
                        continue
                    raise RuntimeError(f"Malformed kline row in Binance archive: {url}")
    return rows


def _fetch_archive_history(interval, days, max_candles, end_ms=None):
    """Download complete monthly archives plus daily archives for the current month."""
    end = int(end_ms if end_ms is not None else time.time() * 1000)
    start = end - int(days) * 86400 * 1000
    current = datetime.fromtimestamp(end / 1000, timezone.utc)
    first_month = datetime.fromtimestamp(start / 1000, timezone.utc).replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )
    current_month = current.replace(
        day=1, hour=0, minute=0, second=0, microsecond=0
    )

    all_rows = []
    month = first_month
    while (month.year, month.month) < (current_month.year, current_month.month):
        url = _archive_url(interval, month.year, month.month)
        try:
            all_rows.extend(_download_archive_rows(url))
        except urllib.error.HTTPError as exc:
            if exc.code != 404:
                raise
            # Binance publishes completed monthly archives on the first Monday
            # of the following month. At the start of a month, the prior month's
            # ZIP may not exist yet; fall back to that month's completed daily ZIPs.
            if month.month == 12:
                next_month = month.replace(year=month.year + 1, month=1)
            else:
                next_month = month.replace(month=month.month + 1)
            days_in_month = (next_month - month).days
            for day_num in range(1, days_in_month + 1):
                daily_url = _archive_url(interval, month.year, month.month, day_num)
                try:
                    all_rows.extend(_download_archive_rows(daily_url))
                except urllib.error.HTTPError as daily_exc:
                    if daily_exc.code == 404:
                        raise RuntimeError(
                            f"Monthly archive missing and daily fallback unavailable: {daily_url}"
                        ) from daily_exc
                    raise
        if month.month == 12:
            month = month.replace(year=month.year + 1, month=1)
        else:
            month = month.replace(month=month.month + 1)

    # A monthly archive for the current month is not published until the month is
    # complete. Binance publishes daily files the following day, so use completed
    # daily files through yesterday and deliberately exclude today's partial file.
    day = current_month.date()
    yesterday = current.date() - timedelta(days=1)
    while day <= yesterday:
        url = _archive_url(interval, day.year, day.month, day.day)
        try:
            all_rows.extend(_download_archive_rows(url))
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise RuntimeError(
                    f"Expected completed Binance daily archive is not available yet: {url}"
                ) from exc
            raise
        day += timedelta(days=1)

    unique = {
        row['t']: row for row in all_rows
        if row['t'] >= start and row['close_t'] <= end
    }
    candles = [unique[key] for key in sorted(unique)]
    if not candles:
        raise RuntimeError("Binance public archives returned no candles for the requested range")
    return candles[:max_candles]


def fetch_recent(interval, limit=1000):
    q = urllib.parse.urlencode({'symbol': SYMBOL, 'interval': interval, 'limit': min(1000, limit)})
    rows = _normalise(_get(BASE_URL + '?' + q))
    now = int(time.time() * 1000)
    return [x for x in rows if x['close_t'] <= now]


def fetch_history(interval, days=120, max_candles=30000, source="auto"):
    """Fetch completed candles from Binance API or official public ZIP archives.

    source='archive' is recommended for reproducible long backtests. In auto mode,
    an API 418/429 rate limit falls back to the archive dataset.
    """
    if source not in ("auto", "api", "archive"):
        raise ValueError("source must be one of: auto, api, archive")
    if source == "archive":
        return _fetch_archive_history(interval, days, max_candles)

    end = int(time.time() * 1000)
    start = end - days * 86400 * 1000
    all_rows, cursor = [], start
    try:
        while cursor < end and len(all_rows) < max_candles:
            params = urllib.parse.urlencode({'symbol': SYMBOL, 'interval': interval, 'limit': 1000,
                                             'startTime': cursor, 'endTime': end})
            batch = _normalise(_get(BASE_URL + '?' + params))
            if not batch:
                break
            all_rows.extend(batch)
            next_cursor = batch[-1]['close_t'] + 1
            if next_cursor <= cursor:
                break
            cursor = next_cursor
            if len(batch) < 1000:
                break
            time.sleep(0.08)
    except urllib.error.HTTPError as exc:
        if source == "auto" and exc.code in (418, 429):
            print(
                f"Binance API returned HTTP {exc.code}; falling back to official "
                "data.binance.vision historical archives."
            )
            return _fetch_archive_history(interval, days, max_candles, end_ms=end)
        raise

    now = int(time.time() * 1000)
    unique = {x['t']: x for x in all_rows if x['t'] >= start and x['close_t'] <= now}
    return [unique[k] for k in sorted(unique)][:max_candles]


def aggregate(candles, minutes):
    """Aggregate source candles to UTC-aligned minute bars (e.g. 45m from 15m)."""
    width = minutes * 60 * 1000
    buckets = {}
    for c in candles:
        key = (c['t'] // width) * width
        b = buckets.get(key)
        if b is None:
            buckets[key] = {'t': key, 'o': c['o'], 'h': c['h'], 'l': c['l'], 'c': c['c'],
                            'v': c['v'], 'close_t': key + width - 1}
        else:
            b['h'] = max(b['h'], c['h']); b['l'] = min(b['l'], c['l'])
            b['c'] = c['c']; b['v'] += c['v']
    return [buckets[k] for k in sorted(buckets) if buckets[k]['close_t'] <= int(time.time()*1000)]


def load_live_timeframes():
    data = {tf: fetch_recent(tf, 1000) for tf in ('5m', '15m', '30m', '1h', '2h', '4h', '1d')}
    # 45m is derived from 15m, not fetched as an unsupported Binance interval.
    data['45m'] = aggregate(data['15m'], 45)
    return data
