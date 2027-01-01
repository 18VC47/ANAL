#!/usr/bin/env python3
"""Isolated Binance research data fetcher retaining aggressor-volume kline fields.

Does not replace trade_engine/market_data.py because that module is shared with
the existing scanner. Kline fields are defined by Binance public API:
base volume, quote volume, trade count, taker-buy base and quote volumes.
"""
from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request


BASE_URL = "https://api.binance.com/api/v3/klines"
SYMBOL = "BTCUSDT"


def _get(url: str, timeout: int = 25):
    request = urllib.request.Request(
        url, headers={"User-Agent": "ChartLab-Research-V2.1/1.0"}
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _normalise(rows):
    result = []
    for row in rows:
        if len(row) < 11:
            raise ValueError(f"Unexpected Binance kline row length: {len(row)}")
        result.append({
            "t": int(row[0]), "o": float(row[1]), "h": float(row[2]),
            "l": float(row[3]), "c": float(row[4]), "v": float(row[5]),
            "close_t": int(row[6]), "qv": float(row[7]),
            "trade_count": int(row[8]),
            "taker_buy_base": float(row[9]),
            "taker_buy_quote": float(row[10]),
        })
    return result


def fetch_history(interval="5m", days=730, max_candles=220000):
    """Fetch completed public klines oldest-first; no private/account endpoints."""
    now = int(time.time() * 1000)
    start = now - int(days) * 86_400_000
    all_rows = []
    cursor = start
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
    return [unique[key] for key in sorted(unique)][:int(max_candles)]