"""Guardeer Lectures 1-11 inspired BTC research engine v2.

Research-only. Intended sequence:
4H bias/dealing range + 4H/1H POI -> first post-touch 15m swing MSS
-> causal 5m FVG retest. EMA25/50 and relative volume are evaluated as
separate user-requested filters, not assumed to be part of the lectures.
"""
from __future__ import annotations

from bisect import bisect_right
from collections import defaultdict
from datetime import datetime, timezone, timedelta
from typing import Any


def _v(bar: dict, key: str) -> float:
    return float(bar[key])


def ema_series(values: list[float], period: int) -> list[float | None]:
    """EMA with a full-period SMA seed; no future data is used."""
    if period < 1:
        raise ValueError("period must be positive")
    out: list[float | None] = [None] * len(values)
    if len(values) < period:
        return out
    current = sum(values[:period]) / period
    out[period - 1] = current
    alpha = 2.0 / (period + 1.0)
    for i in range(period, len(values)):
        current = alpha * values[i] + (1.0 - alpha) * current
        out[i] = current
    return out


def rolling_mean(values: list[float], period: int) -> list[float | None]:
    out: list[float | None] = [None] * len(values)
    total = 0.0
    for i, value in enumerate(values):
        total += value
        if i >= period:
            total -= values[i - period]
        if i >= period - 1:
            out[i] = total / period
    return out


def atr_series(bars: list[dict], period: int = 14) -> list[float | None]:
    tr: list[float] = []
    for i, bar in enumerate(bars):
        high, low = _v(bar, "h"), _v(bar, "l")
        if i == 0:
            tr.append(high - low)
        else:
            prev_close = _v(bars[i - 1], "c")
            tr.append(max(high - low, abs(high - prev_close), abs(low - prev_close)))
    return ema_series(tr, period)


def aggregate_bars(source: list[dict], target_minutes: int, base_minutes: int = 5) -> list[dict]:
    """UTC-aligned aggregation; incomplete/gapped candles are discarded."""
    if target_minutes < base_minutes or target_minutes % base_minutes:
        raise ValueError("target_minutes must be a multiple of base_minutes")
    ratio = target_minutes // base_minutes
    width = target_minutes * 60_000
    base_width = base_minutes * 60_000
    buckets: dict[int, dict] = {}
    for candle in source:
        key = (int(candle["t"]) // width) * width
        bucket = buckets.get(key)
        if bucket is None:
            bucket = {
                "t": key, "o": _v(candle, "o"), "h": _v(candle, "h"),
                "l": _v(candle, "l"), "c": _v(candle, "c"),
                "v": float(candle.get("v") or 0.0),
                "qv": float(candle.get("qv") or 0.0),
                "trade_count": int(candle.get("trade_count") or 0),
                "taker_buy_base": float(candle.get("taker_buy_base") or 0.0),
                "taker_buy_quote": float(candle.get("taker_buy_quote") or 0.0),
                "close_t": int(candle["close_t"]),
                "high_t": int(candle["t"]), "low_t": int(candle["t"]),
                "_count": 0, "_first": int(candle["t"]),
                "_last": int(candle["t"]), "_contiguous": True,
            }
            buckets[key] = bucket
        else:
            if int(candle["t"]) != bucket["_last"] + base_width:
                bucket["_contiguous"] = False
            if _v(candle, "h") > bucket["h"]:
                bucket["h"], bucket["high_t"] = _v(candle, "h"), int(candle["t"])
            if _v(candle, "l") < bucket["l"]:
                bucket["l"], bucket["low_t"] = _v(candle, "l"), int(candle["t"])
            bucket["c"] = _v(candle, "c")
            bucket["v"] += float(candle.get("v") or 0.0)
            bucket["qv"] += float(candle.get("qv") or 0.0)
            bucket["trade_count"] += int(candle.get("trade_count") or 0)
            bucket["taker_buy_base"] += float(candle.get("taker_buy_base") or 0.0)
            bucket["taker_buy_quote"] += float(candle.get("taker_buy_quote") or 0.0)
            bucket["close_t"] = int(candle["close_t"])
            bucket["_last"] = int(candle["t"])
        bucket["_count"] += 1

    result = []
    for key in sorted(buckets):
        b = buckets[key]
        complete = (
            b["_count"] == ratio and b["_contiguous"] and b["_first"] == key
            and b["_last"] == key + width - base_width
            and b["close_t"] == key + width - 1
        )
        if complete:
            for field in ("_count", "_first", "_last", "_contiguous"):
                b.pop(field, None)
            result.append(b)
    return result


def confirmed_swings(bars: list[dict], pivot_prefix: str = "ST") -> tuple[list[dict], list[dict]]:
    """Three-candle swing; pivot i is known only at close of i+1."""
    highs, lows = [], []
    for i in range(1, len(bars) - 1):
        left, mid, right = bars[i - 1], bars[i], bars[i + 1]
        if _v(mid, "h") > _v(left, "h") and _v(mid, "h") >= _v(right, "h"):
            highs.append({"kind": pivot_prefix + "H", "index": i, "confirm_index": i + 1,
                          "price": _v(mid, "h")})
        if _v(mid, "l") < _v(left, "l") and _v(mid, "l") <= _v(right, "l"):
            lows.append({"kind": pivot_prefix + "L", "index": i, "confirm_index": i + 1,
                         "price": _v(mid, "l")})
    return highs, lows


def intermediate_swings(short_highs: list[dict], short_lows: list[dict]) -> tuple[list[dict], list[dict]]:
    """ITH/ITL are the middle of three consecutive confirmed STH/STL pivots."""
    result = []
    for pivots, kind in ((short_highs, "ITH"), (short_lows, "ITL")):
        nested = []
        for j in range(1, len(pivots) - 1):
            left, middle, right = pivots[j - 1], pivots[j], pivots[j + 1]
            is_extreme = (
                middle["price"] > left["price"] and middle["price"] > right["price"]
                if kind == "ITH" else
                middle["price"] < left["price"] and middle["price"] < right["price"]
            )
            if is_extreme:
                nested.append({
                    **middle, "kind": kind,
                    "confirm_index": max(int(middle["confirm_index"]), int(right["confirm_index"])),
                    "left_swing_index": int(left["index"]),
                    "right_swing_index": int(right["index"]),
                })
        result.append(nested)
    return result[0], result[1]


def structure_map(bars: list[dict], pivot_prefix: str = "ST", nested: bool = False) -> dict:
    """Causal structure: continuation breaks use ST swings; CHoCH uses protected IT swings."""
    short_highs, short_lows = confirmed_swings(bars, pivot_prefix="ST")
    if nested:
        highs, lows = intermediate_swings(short_highs, short_lows)
        high_prefix, low_prefix = "ITH", "ITL"
    else:
        highs, lows = short_highs, short_lows
        high_prefix = low_prefix = "ST"
    high_at, low_at = defaultdict(list), defaultdict(list)
    short_high_at, short_low_at = defaultdict(list), defaultdict(list)
    for pivot in highs:
        high_at[int(pivot["confirm_index"])].append(pivot)
    for pivot in lows:
        low_at[int(pivot["confirm_index"])].append(pivot)
    for pivot in short_highs:
        short_high_at[int(pivot["confirm_index"])].append(pivot)
    for pivot in short_lows:
        short_low_at[int(pivot["confirm_index"])].append(pivot)

    seen_highs, seen_lows = [], []
    seen_short_highs, seen_short_lows = [], []
    snapshots, events = [], []
    broken_highs, broken_lows = set(), set()
    broken_short_highs, broken_short_lows = set(), set()
    last_event_direction = None
    for i, bar in enumerate(bars):
        seen_highs.extend(high_at.get(i, []))
        seen_lows.extend(low_at.get(i, []))
        seen_short_highs.extend(short_high_at.get(i, []))
        seen_short_lows.extend(short_low_at.get(i, []))
        high = seen_highs[-1] if seen_highs else None
        low = seen_lows[-1] if seen_lows else None
        short_high = seen_short_highs[-1] if seen_short_highs else None
        short_low = seen_short_lows[-1] if seen_short_lows else None
        trend = "NEUTRAL"
        if len(seen_highs) >= 2 and len(seen_lows) >= 2:
            hh = seen_highs[-1]["price"] > seen_highs[-2]["price"]
            hl = seen_lows[-1]["price"] > seen_lows[-2]["price"]
            lh = seen_highs[-1]["price"] < seen_highs[-2]["price"]
            ll = seen_lows[-1]["price"] < seen_lows[-2]["price"]
            if hh and hl:
                trend = "BULLISH"
            elif lh and ll:
                trend = "BEARISH"

        close = _v(bar, "c")
        event = None
        if trend == "BULLISH":
            protected = low
            if protected and protected["index"] not in broken_lows and close < protected["price"]:
                event = {"kind": "CHOCH_DOWN", "side": "SHORT", "index": i,
                         "level": protected["price"], "swing_index": protected["index"],
                         "reference_kind": low_prefix, "protected": True}
                broken_lows.add(protected["index"])
            elif short_high and short_high["index"] not in broken_short_highs and close > short_high["price"]:
                event = {"kind": "BOS_UP", "side": "LONG", "index": i,
                         "level": short_high["price"], "swing_index": short_high["index"],
                         "reference_kind": "STH", "protected": False}
                broken_short_highs.add(short_high["index"])
        elif trend == "BEARISH":
            protected = high
            if protected and protected["index"] not in broken_highs and close > protected["price"]:
                event = {"kind": "CHOCH_UP", "side": "LONG", "index": i,
                         "level": protected["price"], "swing_index": protected["index"],
                         "reference_kind": high_prefix, "protected": True}
                broken_highs.add(protected["index"])
            elif short_low and short_low["index"] not in broken_short_lows and close < short_low["price"]:
                event = {"kind": "BOS_DOWN", "side": "SHORT", "index": i,
                         "level": short_low["price"], "swing_index": short_low["index"],
                         "reference_kind": "STL", "protected": False}
                broken_short_lows.add(short_low["index"])
        if event:
            events.append(event)
            last_event_direction = event["side"]
        snapshots.append({
            "trend": trend, "swing_high": high, "swing_low": low,
            "short_swing_high": short_high, "short_swing_low": short_low,
            "protected_high": high if trend == "BEARISH" else None,
            "protected_low": low if trend == "BULLISH" else None,
            "event": event, "last_event_direction": last_event_direction,
        })
    return {
        "highs": highs, "lows": lows,
        "short_highs": short_highs, "short_lows": short_lows,
        "events": events, "snapshots": snapshots,
    }


def _compress_inside_bars(bars: list[dict]) -> list[dict]:
    """Treat an inside bar as part of its mother candle when counting FVG units."""
    units = []
    for i, bar in enumerate(bars):
        item = {
            "o": _v(bar, "o"), "h": _v(bar, "h"), "l": _v(bar, "l"),
            "c": _v(bar, "c"), "start_index": i, "end_index": i,
        }
        if units and item["h"] <= units[-1]["h"] and item["l"] >= units[-1]["l"]:
            units[-1]["end_index"] = i
            continue
        units.append(item)
    return units


def detect_fvgs(bars: list[dict]) -> list[dict]:
    """Classic 3-unit FVG; inside bars are grouped with the mother candle."""
    units = _compress_inside_bars(bars)
    zones = []
    for i in range(2, len(units)):
        first, third = units[i - 2], units[i]
        created = int(third["end_index"])
        if third["l"] > first["h"]:
            zones.append({
                "kind": "FVG", "side": "LONG", "low": first["h"],
                "high": third["l"], "created_index": created,
                "mid": (first["h"] + third["l"]) / 2,
            })
        if third["h"] < first["l"]:
            zones.append({
                "kind": "FVG", "side": "SHORT", "low": third["h"],
                "high": first["l"], "created_index": created,
                "mid": (third["h"] + first["l"]) / 2,
            })
    return zones


def detect_volume_imbalances(bars: list[dict]) -> list[dict]:
    """Gap from prior candle close to current candle open; not traded-volume imbalance."""
    zones = []
    for i in range(1, len(bars)):
        prev, cur = bars[i - 1], bars[i]
        previous_close = _v(prev, "c")
        current_open = _v(cur, "o")
        if current_open > previous_close:
            zones.append({"kind": "VOLUME_IMBALANCE", "side": "LONG",
                          "low": previous_close, "high": current_open,
                          "created_index": i, "mid": (previous_close + current_open) / 2})
        elif current_open < previous_close:
            zones.append({"kind": "VOLUME_IMBALANCE", "side": "SHORT",
                          "low": current_open, "high": previous_close,
                          "created_index": i, "mid": (current_open + previous_close) / 2})
    return zones


def _overlap(a_low: float, a_high: float, b_low: float, b_high: float):
    low, high = max(a_low, b_low), min(a_high, b_high)
    return (low, high) if low < high else None


def idm_fvg_windows(structure: dict) -> dict[int, dict]:
    """Map each BOS/CHoCH event to the first internal pullback (IDM) in that leg.

    This is a mechanical interpretation of Lecture 3: after a same-direction
    structure break, the first confirmed opposite internal swing is the IDM.
    FVG candidates for the next displacement are restricted to IDM -> break.
    """
    events = sorted(structure.get("events", []), key=lambda x: int(x["index"]))
    short_highs = sorted(structure.get("short_highs", []), key=lambda x: int(x["index"]))
    short_lows = sorted(structure.get("short_lows", []), key=lambda x: int(x["index"]))
    out = {}
    prior_same_direction = {"LONG": None, "SHORT": None}
    for event in events:
        kind = event.get("kind")
        if kind not in ("BOS_UP", "BOS_DOWN", "CHOCH_UP", "CHOCH_DOWN"):
            continue
        side = "LONG" if kind.endswith("_UP") else "SHORT"
        event_index = int(event["index"])
        previous_break = prior_same_direction[side]
        pivot_set = short_lows if side == "LONG" else short_highs
        candidates = [
            p for p in pivot_set
            if int(p["confirm_index"]) < event_index
            and int(p["index"]) > (previous_break if previous_break is not None else -1)
        ]
        # The first internal counter-swing after the previous same-direction
        # break is the lecturer's IDM proxy; it is not the protected IT swing.
        if candidates:
            idm = candidates[0]
            out[event_index] = {
                "idm_index": int(idm["index"]),
                "idm_confirm_index": int(idm["confirm_index"]),
                "fvg_start_index": int(idm["index"]),
                "fvg_end_index": event_index,
                "side": side,
            }
        prior_same_direction[side] = event_index
    return out


def detect_order_blocks(bars: list[dict], structure: dict,
                        fvgs: list[dict], max_group: int = 8) -> list[dict]:
    """Build an opposing-candle *group* before structure displacement.

    A classic OB requires an overlapping, still-relevant FVG. An AOB is the
    whole opposing candle/group without FVG confluence. This deliberately
    avoids labelling every arbitrary opposing candle as an AOB.
    """
    atr = atr_series(bars)
    fvg_by_index = defaultdict(list)
    for fvg in fvgs:
        fvg_by_index[int(fvg["created_index"])].append(fvg)
    zones = []
    idm_windows = idm_fvg_windows(structure)
    for event in structure["events"]:
        if event["kind"] not in ("BOS_UP", "BOS_DOWN", "CHOCH_UP", "CHOCH_DOWN"):
            continue
        i = int(event["index"])
        idm_window = idm_windows.get(i)
        if i < 3 or atr[i] is None or atr[i] <= 0:
            continue
        impulse = bars[i]
        bar_range = _v(impulse, "h") - _v(impulse, "l")
        body = abs(_v(impulse, "c") - _v(impulse, "o"))
        if bar_range <= 0 or body / bar_range < 0.50 or bar_range < 0.8 * atr[i]:
            continue
        side = "LONG" if event["kind"].endswith("_UP") else "SHORT"
        source_indices = []
        group_high, group_low = None, None
        cursor = i - 1
        for _ in range(max_group):
            if cursor < 0:
                break
            c = bars[cursor]
            opposite = (_v(c, "c") < _v(c, "o")) if side == "LONG" else (
                _v(c, "c") > _v(c, "o"))
            inside = (
                group_high is not None
                and _v(c, "h") <= group_high and _v(c, "l") >= group_low
            )
            if not opposite and not inside:
                break
            source_indices.append(cursor)
            group_high = _v(c, "h") if group_high is None else max(group_high, _v(c, "h"))
            group_low = _v(c, "l") if group_low is None else min(group_low, _v(c, "l"))
            cursor -= 1
        if not source_indices or group_high is None or group_low is None:
            continue
        source_indices.reverse()
        wick_overlaps = []
        # Lecture 4: do not scan arbitrary gaps in the whole trend. Only use
        # FVGs formed from the relevant first internal IDM swing to this break.
        fvg_start = (
            int(idm_window["fvg_start_index"])
            if idm_window is not None else i + 1
        )
        for fvg_index in range(fvg_start, i + 1):
            for fvg in fvg_by_index.get(fvg_index, []):
                if fvg["side"] != side:
                    continue
                # For a bullish OB, test the lower wick of the selling block;
                # for a bearish OB, test the upper wick of the buying block.
                for source_index in source_indices:
                    source = bars[source_index]
                    if side == "LONG":
                        wick_low = _v(source, "l")
                        wick_high = min(_v(source, "o"), _v(source, "c"))
                    else:
                        wick_low = max(_v(source, "o"), _v(source, "c"))
                        wick_high = _v(source, "h")
                    overlap = _overlap(
                        wick_low, wick_high, float(fvg["low"]), float(fvg["high"])
                    )
                    if overlap:
                        wick_overlaps.append((fvg, source_index, overlap))
        if wick_overlaps:
            # Prefer the most recently formed FVG, then the latest relevant wick.
            latest_fvg = max(wick_overlaps, key=lambda item: (
                int(item[0]["created_index"]), int(item[1])
            ))
            overlap_low, overlap_high = latest_fvg[2]
            kind = "OB"
            related = [item[0] for item in wick_overlaps]
            associated_fvg_index = int(latest_fvg[0]["created_index"])
        else:
            overlap_low, overlap_high = group_low, group_high
            kind = "AOB"
            related = []
            associated_fvg_index = None
        zones.append({
            "kind": kind, "side": side, "low": overlap_low, "high": overlap_high,
            "full_low": group_low, "full_high": group_high,
            "mid": (overlap_low + overlap_high) / 2,
            "mean_threshold": (group_low + group_high) / 2,
            "created_index": i, "source_start_index": source_indices[0],
            "source_indices": source_indices, "fvg_indices": sorted({
                int(x["created_index"]) for x in related
            }),
            "associated_fvg_index": associated_fvg_index,
            "fvg_confluence": bool(related),
            "idm_index": idm_window["idm_index"] if idm_window else None,
            "idm_fvg_window_start": fvg_start,
            "idm_anchor_available": idm_window is not None,
            "event_kind": event["kind"],
        })
    return zones


def _poi_retest_geometry(zone: dict, first_fvg_fill_index: int | None,
                         touch_index: int) -> tuple[float, float, float | None]:
    """Return complete block + mean threshold for AOB/fully mitigated OB.

    A fresh FVG-confluent OB is retested only at its FVG-overlapping wick segment.
    AOB and OBs whose FVG was fully filled use the complete block and 50% threshold.
    """
    full_low, full_high = float(zone["full_low"]), float(zone["full_high"])
    use_mean = zone["kind"] == "AOB" or (
        first_fvg_fill_index is not None and first_fvg_fill_index < touch_index
    )
    if use_mean:
        return full_low, full_high, float(zone["mean_threshold"])
    return float(zone["low"]), float(zone["high"]), None


def _map_completed(source: list[dict], target: list[dict]) -> list[int]:
    closes = [int(x["close_t"]) for x in source]
    return [bisect_right(closes, int(c["close_t"])) - 1 for c in target]


def aggregate_calendar(daily: list[dict], period: str) -> list[dict]:
    """Aggregate completed daily bars into complete UTC weeks or months."""
    if period not in ("week", "month"):
        raise ValueError("period must be week or month")
    buckets = {}
    for bar in daily:
        dt = datetime.fromtimestamp(int(bar["t"]) / 1000, timezone.utc)
        if period == "week":
            day = dt.date() - timedelta(days=dt.weekday())
            start = datetime(day.year, day.month, day.day, tzinfo=timezone.utc)
            next_start = start + timedelta(days=7)
            expected = 7
        else:
            start = datetime(dt.year, dt.month, 1, tzinfo=timezone.utc)
            if dt.month == 12:
                next_start = datetime(dt.year + 1, 1, 1, tzinfo=timezone.utc)
            else:
                next_start = datetime(dt.year, dt.month + 1, 1, tzinfo=timezone.utc)
            expected = (next_start - start).days
        key = int(start.timestamp() * 1000)
        bucket = buckets.get(key)
        if bucket is None:
            bucket = {
                "t": key, "o": _v(bar, "o"), "h": _v(bar, "h"),
                "l": _v(bar, "l"), "c": _v(bar, "c"),
                "v": float(bar.get("v") or 0.0), "close_t": int(bar["close_t"]),
                "high_t": int(bar.get("high_t", bar["t"])),
                "low_t": int(bar.get("low_t", bar["t"])),
                "_count": 0, "_last_day": dt.date(),
            }
            buckets[key] = bucket
        else:
            if _v(bar, "h") > bucket["h"]:
                bucket["h"], bucket["high_t"] = _v(bar, "h"), int(bar.get("high_t", bar["t"]))
            if _v(bar, "l") < bucket["l"]:
                bucket["l"], bucket["low_t"] = _v(bar, "l"), int(bar.get("low_t", bar["t"]))
            bucket["c"] = _v(bar, "c")
            bucket["v"] += float(bar.get("v") or 0.0)
            bucket["close_t"] = int(bar["close_t"])
            bucket["_last_day"] = dt.date()
        bucket["_count"] += 1
    result = []
    for key, bucket in sorted(buckets.items()):
        start = datetime.fromtimestamp(key / 1000, timezone.utc)
        next_start = start + timedelta(days=7) if period == "week" else (
            datetime(start.year + 1, 1, 1, tzinfo=timezone.utc) if start.month == 12
            else datetime(start.year, start.month + 1, 1, tzinfo=timezone.utc)
        )
        if (bucket["_count"] == (7 if period == "week" else (next_start - start).days)
                and bucket["close_t"] == int(next_start.timestamp() * 1000) - 1):
            bucket.pop("_count")
            bucket.pop("_last_day")
            result.append(bucket)
    return result


def current_period_opens(candles: list[dict], period: str) -> list[float]:
    """Open price of the current UTC day, Monday-based week, or calendar month."""
    out = []
    current_key = None
    current_open = None
    for bar in candles:
        dt = datetime.fromtimestamp(int(bar["t"]) / 1000, timezone.utc)
        if period == "day":
            key = dt.date()
        elif period == "week":
            key = dt.date() - timedelta(days=dt.weekday())
        elif period == "month":
            key = (dt.year, dt.month)
        else:
            raise ValueError("unknown period")
        if key != current_key:
            current_key = key
            current_open = _v(bar, "o")
        out.append(float(current_open))
    return out


def _path_direction(bar: dict) -> int:
    """Daily candle OHLC/OLHC path; timestamps come from completed intraday bars."""
    high_t, low_t = bar.get("high_t"), bar.get("low_t")
    if high_t is not None and low_t is not None:
        if int(low_t) < int(high_t):
            return 1  # OLHC
        if int(high_t) < int(low_t):
            return -1  # OHLC
    return 1 if _v(bar, "c") > _v(bar, "o") else -1 if _v(bar, "c") < _v(bar, "o") else 0


def _active_dealing_range(structure: dict, index: int) -> tuple[float | None, float | None]:
    highs = [p for p in structure["highs"] if p["confirm_index"] <= index]
    lows = [p for p in structure["lows"] if p["confirm_index"] <= index]
    if not highs or not lows:
        return None, None
    high, low = highs[-1], lows[-1]
    # In a bullish leg, use the last confirmed low preceding the latest high.
    if high["index"] > low["index"]:
        prior_lows = [p for p in lows if p["index"] < high["index"]]
        if prior_lows:
            low = prior_lows[-1]
    else:
        prior_highs = [p for p in highs if p["index"] < low["index"]]
        if prior_highs:
            high = prior_highs[-1]
    if high["price"] <= low["price"]:
        return None, None
    return float(low["price"]), float(high["price"])


def _first_post_touch_mss(bars15: list[dict], structure15: dict, touch15: int,
                          side: str, max_wait: int = 48):
    """First confirmed post-touch 15m swing break; no later-pivot substitution."""
    wanted_pivots = structure15["highs"] if side == "LONG" else structure15["lows"]
    # Exclude the 15m candle containing the POI touch; the swing must form after it.
    pivot = next(
        (p for p in wanted_pivots
         if int(p["index"]) > touch15 and int(p["confirm_index"]) > touch15 + 1),
        None,
    )
    if pivot is None or pivot["confirm_index"] > touch15 + max_wait:
        return None
    end = min(len(bars15), int(pivot["confirm_index"]) + max_wait)
    for i in range(int(pivot["confirm_index"]) + 1, end):
        close = _v(bars15[i], "c")
        broken = close > float(pivot["price"]) if side == "LONG" else close < float(pivot["price"])
        if broken:
            return {"index": i, "swing_index": pivot["index"], "level": pivot["price"]}
    return None


def _first_post_touch_prior_swing_break(bars: list[dict], structure: dict,
                                        touch_index: int, side: str,
                                        max_wait: int = 48):
    """Break the latest still-unbroken confirmed swing that existed before POI touch.

    This avoids waiting for an entirely new post-touch pivot to form. A pivot is
    eligible only when confirmed strictly before the touch candle and not already
    broken by a completed close before the POI interaction.
    """
    pivots = structure["highs"] if side == "LONG" else structure["lows"]
    chosen = None
    for pivot in reversed(pivots):
        confirmed = int(pivot["confirm_index"])
        if confirmed >= touch_index:
            continue
        level = float(pivot["price"])
        broken_before_touch = any(
            (_v(bars[k], "c") > level if side == "LONG" else _v(bars[k], "c") < level)
            for k in range(confirmed + 1, touch_index + 1)
        )
        if not broken_before_touch:
            chosen = pivot
            break
    if chosen is None:
        return None
    level = float(chosen["price"])
    end = min(len(bars), touch_index + max_wait + 1)
    for i in range(touch_index + 1, end):
        close = _v(bars[i], "c")
        broken = close > level if side == "LONG" else close < level
        if broken:
            return {"index": i, "swing_index": int(chosen["index"]),
                    "level": level, "kind": "PRIOR_SWING_BREAK"}
    return None


def _first_post_touch_choch(bars15: list[dict], structure15: dict, touch15: int,
                            side: str, max_wait: int = 48):
    """Return the first completed 15m CHoCH in the reversal direction after a POI touch."""
    wanted = "CHOCH_UP" if side == "LONG" else "CHOCH_DOWN"
    # structure_map emits events in chronological order; no per-zone sorting required.
    for event in structure15.get("events", []):
        event_index = int(event["index"])
        if event.get("kind") == wanted and touch15 < event_index <= touch15 + max_wait:
            return {"index": event_index,
                    "swing_index": int(event.get("swing_index", event_index)),
                    "level": float(event["level"]), "kind": wanted}
    return None


def _is_1h_reversal_allowed(source_tf: str, four_hour_trend: str, side: str,
                            allow_reversal: bool, recent_sweep: bool) -> bool:
    """A 1H fallback may oppose 4H only when a recent liquidity raid is present."""
    expected = "BULLISH" if side == "LONG" else "BEARISH"
    return bool(allow_reversal and source_tf == "1H"
                and four_hour_trend in ("BULLISH", "BEARISH", "NEUTRAL")
                and four_hour_trend != expected and recent_sweep)


def _rvol(values: list[float], means: list[float | None], index: int) -> float | None:
    if index < 0 or index >= len(values) or means[index] in (None, 0):
        return None
    return values[index] / float(means[index])


def _taker_buy_ratio(candle: dict) -> float | None:
    """Binance taker-buy base volume / total base volume; venue-specific aggressor proxy."""
    total = float(candle.get("v") or 0.0)
    buy = float(candle.get("taker_buy_base") or 0.0)
    if total <= 0 or buy < 0 or buy > total * 1.000001:
        return None
    return min(1.0, max(0.0, buy / total))


def detect_liquidity_sweep_flags(candles5: list[dict], candles15: list[dict],
                                  structure15: dict, candles1d: list[dict],
                                  m15_to_5: list[int], d1_to_5: list[int]) -> tuple[list[bool], list[bool], list[str | None]]:
    """Causal wick-through/close-back of already-confirmed 15m swings or prior-day extremes."""
    n = len(candles5)
    long_flags, short_flags, sources = [False] * n, [False] * n, [None] * n
    high_pivots = structure15["highs"]
    low_pivots = structure15["lows"]
    high_pos = low_pos = 0
    known_highs, known_lows = [], []
    high_confirm_times = [
        int(candles15[int(p["confirm_index"])]["close_t"]) for p in high_pivots
    ]
    low_confirm_times = [
        int(candles15[int(p["confirm_index"])]["close_t"]) for p in low_pivots
    ]
    for i, bar in enumerate(candles5):
        m15i, d1i = m15_to_5[i], d1_to_5[i]
        if m15i < 0:
            continue
        # A swing is usable only if its right-hand 15m candle closed before
        # this 5m candle opened; this avoids using same-candle confirmation.
        while high_pos < len(high_pivots) and high_confirm_times[high_pos] < int(bar["t"]):
            known_highs.append(high_pivots[high_pos])
            high_pos += 1
        while low_pos < len(low_pivots) and low_confirm_times[low_pos] < int(bar["t"]):
            known_lows.append(low_pivots[low_pos])
            low_pos += 1
        close, high, low = _v(bar, "c"), _v(bar, "h"), _v(bar, "l")
        # Short-term internal liquidity.
        for pivot in reversed(known_lows[-16:]):
            if low < float(pivot["price"]) and close > float(pivot["price"]):
                long_flags[i], sources[i] = True, "15M_SSL_SWEEP"
                break
        for pivot in reversed(known_highs[-16:]):
            if high > float(pivot["price"]) and close < float(pivot["price"]):
                short_flags[i], sources[i] = True, "15M_BSL_SWEEP"
                break
        # External previous-day high/low liquidity.
        if 0 <= d1i < len(candles1d):
            previous = candles1d[d1i]
            if low < _v(previous, "l") and close > _v(previous, "l"):
                long_flags[i], sources[i] = True, "PDL_SWEEP_RECLAIM"
            if high > _v(previous, "h") and close < _v(previous, "h"):
                short_flags[i], sources[i] = True, "PDH_SWEEP_RECLAIM"
    return long_flags, short_flags, sources


def first_full_fvg_fill(candles: list[dict], fvg: dict, start_index: int,
                        max_bars: int | None = None) -> int | None:
    """First bar that fills the far boundary of an FVG; a partial touch is not mitigation."""
    stop = len(candles) if max_bars is None else min(len(candles), start_index + max_bars)
    for index in range(max(0, start_index), stop):
        bar = candles[index]
        filled = (
            _v(bar, "l") <= float(fvg["low"])
            if fvg["side"] == "LONG" else
            _v(bar, "h") >= float(fvg["high"])
        )
        if filled:
            return index
    return None


def detect_bprs(fvgs: list[dict]) -> list[dict]:
    """Balance Price Range: overlap between opposing directional FVGs."""
    bullish = [x for x in fvgs if x["side"] == "LONG"]
    bearish = [x for x in fvgs if x["side"] == "SHORT"]
    out = []
    for up in bullish:
        for down in bearish:
            overlap = _overlap(float(up["low"]), float(up["high"]),
                               float(down["low"]), float(down["high"]))
            if overlap:
                out.append({
                    "kind": "BPR", "low": overlap[0], "high": overlap[1],
                    "mid": (overlap[0] + overlap[1]) / 2,
                    "created_index": max(int(up["created_index"]), int(down["created_index"])),
                    "fvg_indices": [int(up["created_index"]), int(down["created_index"])],
                })
    return out


def _mss_direct_plan(side: str, reference_entry: float, poi_low: float,
                      poi_high: float, mss_level: float, atr: float,
                      target: float, min_rr: float = 1.5) -> dict | None:
    """Build a no-FVG-retest plan after a confirmed 15M MSS."""
    buffer = 0.10 * float(atr)
    if side == "LONG":
        stop = min(float(poi_low), float(mss_level)) - buffer
        risk = float(reference_entry) - stop
        reward = float(target) - float(reference_entry)
    elif side == "SHORT":
        stop = max(float(poi_high), float(mss_level)) + buffer
        risk = stop - float(reference_entry)
        reward = float(reference_entry) - float(target)
    else:
        return None
    if risk <= 0 or reward <= 0:
        return None
    rr = reward / risk
    if rr < float(min_rr):
        return None
    return {
        "stop": round(stop, 8),
        "target": round(float(target), 8),
        "risk": round(risk, 8),
        "reward": round(reward, 8),
        "planned_rr": round(rr, 4),
    }


def _fvg_retest_confirmation(candle: dict, side: str, midpoint: float) -> tuple[bool, bool]:
    """Return (midpoint_reclaimed, directional_body_confirmed) for first FVG retest."""
    close = _v(candle, "c")
    open_price = _v(candle, "o")
    if side == "LONG":
        midpoint_reclaimed = close > float(midpoint)
        directional_body = close > open_price
    else:
        midpoint_reclaimed = close < float(midpoint)
        directional_body = close < open_price
    return midpoint_reclaimed, midpoint_reclaimed and directional_body


def _full_block_mitigation_hit(candle: dict, zone: dict) -> bool:
    """A wick through the far edge consumes the entire OB/AOB block."""
    if zone["side"] == "LONG":
        return _v(candle, "l") <= float(zone["full_low"])
    return _v(candle, "h") >= float(zone["full_high"])


def _poi_post_touch_metrics(candles: list[dict], zone: dict, touch_index: int,
                             effective_low: float, effective_high: float,
                             horizon_bars: int = 288) -> dict:
    """Measure the first-touch response using only bars after the touch candle.

    OHLC cannot reveal intrabar sequencing, so the touch candle is excluded from
    MFE/MAE and reaction measurements. The 24h horizon is capped by available data.
    """
    side = zone["side"]
    full_low = float(zone["full_low"])
    full_high = float(zone["full_high"])
    start = touch_index + 1
    stop = min(len(candles), start + max(0, int(horizon_bars)))
    future = candles[start:stop]
    touch_close = _v(candles[touch_index], "c")
    width = max(effective_high - effective_low, 1e-12)
    if side == "LONG":
        favourable = max(((_v(x, "h") - touch_close) / touch_close * 100.0
                          for x in future), default=0.0)
        adverse = max(((touch_close - _v(x, "l")) / touch_close * 100.0
                       for x in future), default=0.0)
        full_fill = next((i for i in range(start, stop)
                          if _v(candles[i], "l") <= full_low), None)
        invalidation = next((i for i in range(start, stop)
                             if _v(candles[i], "c") < full_low), None)
        reaction = next((i for i in range(start, min(stop, touch_index + 1 + 144))
                         if _v(candles[i], "c") > effective_high), None)
        depth = (effective_high - max(effective_low, _v(candles[touch_index], "l"))) / width
    else:
        favourable = max(((touch_close - _v(x, "l")) / touch_close * 100.0
                          for x in future), default=0.0)
        adverse = max(((_v(x, "h") - touch_close) / touch_close * 100.0
                       for x in future), default=0.0)
        full_fill = next((i for i in range(start, stop)
                          if _v(candles[i], "h") >= full_high), None)
        invalidation = next((i for i in range(start, stop)
                             if _v(candles[i], "c") > full_high), None)
        reaction = next((i for i in range(start, min(stop, touch_index + 1 + 144))
                         if _v(candles[i], "c") < effective_low), None)
        depth = (min(effective_high, _v(candles[touch_index], "h")) - effective_low) / width
    return {
        "touch_depth_pct": round(min(1.0, max(0.0, depth)) * 100.0, 2),
        "post_touch_bars_observed": len(future),
        "post_touch_24h_max_favourable_pct": round(max(0.0, favourable), 4),
        "post_touch_24h_max_adverse_pct": round(max(0.0, adverse), 4),
        "first_reaction_within_12h_index": reaction,
        "full_mitigation_index": full_fill,
        "close_invalidation_index": invalidation,
        "fully_mitigated_within_24h": full_fill is not None,
        "close_invalidated_within_24h": invalidation is not None,
    }


def _sweep_zone_record(bars: list[dict], source_tf: str, index: int,
                       side: str, poi_path: str, anchor_index: int,
                       close5_times: list[int], event_kind: str | None = None) -> dict | None:
    """Create a causal IFSC/reclaim candle POI, available only after its source close."""
    bar = bars[index]
    available_at = int(bar["close_t"])
    first5 = bisect_right(close5_times, available_at)
    if first5 >= len(close5_times) - 2:
        return None
    low, high = _v(bar, "l"), _v(bar, "h")
    if high <= low:
        return None
    return {
        "kind": "SWEEP", "side": side,
        "low": low, "high": high, "full_low": low, "full_high": high,
        "mid": (low + high) / 2, "mean_threshold": (low + high) / 2,
        "created_index": index, "source_start_index": index,
        "source_indices": [index], "fvg_indices": [],
        "associated_fvg_index": None, "fvg_confluence": False,
        "idm_index": anchor_index, "idm_fvg_window_start": None,
        "idm_anchor_available": True, "event_kind": event_kind or poi_path,
        "source_tf": source_tf, "source_bar_index": index,
        "available_close_t": available_at, "first_5m_index": first5,
        "volume_imbalance_confluence": False, "bpr_confluence": False,
        "poi_path": poi_path, "poi_path_anchor_index": anchor_index,
    }


def detect_lecture6_sweep_pois(bars: list[dict], structure: dict, source_tf: str,
                               close5_times: list[int], event_sweep_window: int = 12) -> list[dict]:
    """Detect IDM IFSC, ITH/ITL IFSC and BOS/CHoCH reclaim POIs.

    A POI is a wick-through / close-back candle at a previously confirmed swing
    or break level. It is not a raw wick-only touch and is tradable only after
    the source candle closes.
    """
    out: list[dict] = []
    used_internal: set[tuple[str, int]] = set()
    used_intermediate: set[tuple[str, int]] = set()

    for i, snapshot in enumerate(structure["snapshots"]):
        trend = snapshot.get("trend", "NEUTRAL")
        bar = bars[i]
        low, high, close = _v(bar, "l"), _v(bar, "h"), _v(bar, "c")
        if trend == "BULLISH":
            pivot = snapshot.get("short_swing_low")
            side = "LONG"
            if pivot and int(pivot["confirm_index"]) < i:
                key = (side, int(pivot["index"]))
                if key not in used_internal and low < float(pivot["price"]) and close > float(pivot["price"]):
                    zone = _sweep_zone_record(bars, source_tf, i, side,
                                              "IDM_SWEEP_IFSC", int(pivot["index"]),
                                              close5_times, "IDM_SWEEP")
                    if zone:
                        out.append(zone); used_internal.add(key)
        elif trend == "BEARISH":
            pivot = snapshot.get("short_swing_high")
            side = "SHORT"
            if pivot and int(pivot["confirm_index"]) < i:
                key = (side, int(pivot["index"]))
                if key not in used_internal and high > float(pivot["price"]) and close < float(pivot["price"]):
                    zone = _sweep_zone_record(bars, source_tf, i, side,
                                              "IDM_SWEEP_IFSC", int(pivot["index"]),
                                              close5_times, "IDM_SWEEP")
                    if zone:
                        out.append(zone); used_internal.add(key)

        # Nested ITH/ITL is the three-candle intermediate swing / last defence.
        if trend == "BULLISH":
            pivot = snapshot.get("swing_low")
            side = "LONG"
            if pivot and int(pivot["confirm_index"]) < i:
                key = (side, int(pivot["index"]))
                if key not in used_intermediate and low < float(pivot["price"]) and close > float(pivot["price"]):
                    zone = _sweep_zone_record(bars, source_tf, i, side,
                                              "ITH_ITL_SWEEP_IFSC", int(pivot["index"]),
                                              close5_times, "PROTECTED_ITL_SWEEP")
                    if zone:
                        out.append(zone); used_intermediate.add(key)
        elif trend == "BEARISH":
            pivot = snapshot.get("swing_high")
            side = "SHORT"
            if pivot and int(pivot["confirm_index"]) < i:
                key = (side, int(pivot["index"]))
                if key not in used_intermediate and high > float(pivot["price"]) and close < float(pivot["price"]):
                    zone = _sweep_zone_record(bars, source_tf, i, side,
                                              "ITH_ITL_SWEEP_IFSC", int(pivot["index"]),
                                              close5_times, "PROTECTED_ITH_SWEEP")
                    if zone:
                        out.append(zone); used_intermediate.add(key)

    # A completed BOS/CHoCH level can become a separate sweep/reclaim POI.
    for event in structure.get("events", []):
        event_index = int(event["index"])
        side = event.get("side")
        level = float(event["level"])
        end = min(len(bars), event_index + max(2, int(event_sweep_window)) + 1)
        for i in range(event_index + 1, end):
            bar = bars[i]
            reclaimed = (
                _v(bar, "l") < level and _v(bar, "c") > level
                if side == "LONG" else
                _v(bar, "h") > level and _v(bar, "c") < level
            )
            if reclaimed:
                poi_path = ("BOS_SWEEP_IFSC" if event["kind"].startswith("BOS")
                            else "CHOCH_SWEEP_IFSC")
                zone = _sweep_zone_record(bars, source_tf, i, side, poi_path,
                                          event_index, close5_times, event["kind"])
                if zone:
                    zone["swept_structure_level"] = level
                    out.append(zone)
                break
    return out


def add_lecture6_ob_poi_routes(zones: list[dict], structure: dict,
                               source_tf: str) -> list[dict]:
    """Expose first OB after IDM and last OB before BOS/CHoCH as separate routes."""
    out: list[dict] = []
    for zone in zones:
        if zone.get("source_tf") != source_tf:
            continue
        event_kind = str(zone.get("event_kind", "BOS"))
        out.append({**zone, "poi_path": "BASE_OB_AOB"})
        last_route = ("LAST_OB_BEFORE_CHOCH" if event_kind.startswith("CHOCH")
                      else "LAST_OB_BEFORE_BOS")
        out.append({**zone, "poi_path": last_route})

    idm_by_event = idm_fvg_windows(structure)
    for event in structure.get("events", []):
        event_i = int(event["index"])
        event_side = event.get("side")
        idm = idm_by_event.get(event_i)
        if not idm:
            continue
        idm_i = int(idm["idm_index"])
        candidates = [
            z for z in zones
            if z.get("source_tf") == source_tf and z.get("side") == event_side
            and idm_i <= int(z["created_index"]) <= event_i
        ]
        if candidates:
            first_zone = min(candidates, key=lambda z: int(z["created_index"]))
            out.append({
                **first_zone, "poi_path": "FIRST_OB_AFTER_IDM",
                "poi_path_anchor_index": idm_i,
                "poi_path_terminal_event": event.get("kind"),
            })
    return out


def generate_signals(candles5: list[dict], min_rr: float = 1.5,
                     allow_1h_reversal: bool = False,
                     enable_topdown_matrix: bool = False) -> tuple[list[dict], dict]:
    """Generate 4H continuation signals plus an optional sweep-confirmed 1H reversal fallback."""
    if len(candles5) < 300:
        return [], {"status": "INSUFFICIENT_5M_HISTORY", "candles": len(candles5)}
    candles15 = aggregate_bars(candles5, 15)
    candles30m = aggregate_bars(candles5, 30)
    candles1h = aggregate_bars(candles5, 60)
    candles4h = aggregate_bars(candles5, 240)
    candles1d = aggregate_bars(candles5, 1440)
    candles1w = aggregate_calendar(candles1d, "week")
    candles1mo = aggregate_calendar(candles1d, "month")
    if min(len(candles15), len(candles30m), len(candles1h), len(candles4h), len(candles1d)) < 30:
        return [], {"status": "INSUFFICIENT_HTF_HISTORY"}

    structure15 = structure_map(candles15)
    structure30m = structure_map(candles30m)
    structure1h = structure_map(candles1h)
    structure1h_nested = structure_map(candles1h, nested=True)
    structure4h = structure_map(candles4h, nested=True)
    structure1d = structure_map(candles1d, nested=True) if enable_topdown_matrix else None
    structure5 = structure_map(candles5) if enable_topdown_matrix else None
    fvgs1h = detect_fvgs(candles1h)
    fvgs4h = detect_fvgs(candles4h)
    obs1h = detect_order_blocks(candles1h, structure1h, fvgs1h)
    obs4h = detect_order_blocks(candles4h, structure4h, fvgs4h)
    # Prefer 4H POIs; 1H POIs are admitted only when nested inside the active 4H dealing range.
    h4_to_5 = _map_completed(candles4h, candles5)
    h1_to_5 = _map_completed(candles1h, candles5)
    m30_to_5 = _map_completed(candles30m, candles5)
    m15_to_5 = _map_completed(candles15, candles5)
    d1_to_5 = _map_completed(candles1d, candles5)
    w1_to_5 = _map_completed(candles1w, candles5)
    mo_to_5 = _map_completed(candles1mo, candles5)
    day_open = current_period_opens(candles5, "day")
    week_open = current_period_opens(candles5, "week")
    month_open = current_period_opens(candles5, "month")
    day_start_index = []
    latest_day_start = 0
    previous_day_key = None
    for i, candle in enumerate(candles5):
        day_key = datetime.fromtimestamp(int(candle["t"]) / 1000, timezone.utc).date()
        if day_key != previous_day_key:
            latest_day_start = i
            previous_day_key = day_key
        day_start_index.append(latest_day_start)
    utc_hour = [
        datetime.fromtimestamp(int(candle["t"]) / 1000, timezone.utc).hour
        for candle in candles5
    ]
    h4_ema25 = ema_series([_v(x, "c") for x in candles4h], 25)
    h4_ema50 = ema_series([_v(x, "c") for x in candles4h], 50)
    h1_ema25 = ema_series([_v(x, "c") for x in candles1h], 25)
    h1_ema50 = ema_series([_v(x, "c") for x in candles1h], 50)
    v5 = [float(x.get("v") or 0.0) for x in candles5]
    v5_mean_including_current = rolling_mean(v5, 20)
    # A signal candle is compared with the 20 completed bars before it.
    v5_mean = [None] + v5_mean_including_current[:-1]
    atr5 = atr_series(candles5, 14)
    fvgs5 = detect_fvgs(candles5)
    vi1h, vi4h = detect_volume_imbalances(candles1h), detect_volume_imbalances(candles4h)
    bpr1h, bpr4h = detect_bprs(fvgs1h), detect_bprs(fvgs4h)
    long_sweep_flags, short_sweep_flags, sweep_sources = detect_liquidity_sweep_flags(
        candles5, candles15, structure15, candles1d, m15_to_5, d1_to_5
    )
    fvg5_at = defaultdict(list)
    for fvg in fvgs5:
        fvg5_at[int(fvg["created_index"])].append(fvg)

    close5_times = [int(x["close_t"]) for x in candles5]
    # First-touch cache prevents repeatedly rescanning all prior 5m candles for each POI.
    fvg_first_fill_4h, fvg_first_fill_1h = {}, {}
    for fvg in fvgs4h:
        first_after = bisect_right(close5_times, int(candles4h[int(fvg["created_index"])]["close_t"]))
        first_fill = first_full_fvg_fill(candles5, fvg, first_after, 12 * 24 * 12)
        fvg_first_fill_4h[int(fvg["created_index"])] = first_fill
    for fvg in fvgs1h:
        first_after = bisect_right(close5_times, int(candles1h[int(fvg["created_index"])]["close_t"]))
        first_fill = first_full_fvg_fill(candles5, fvg, first_after, 12 * 24 * 12)
        fvg_first_fill_1h[int(fvg["created_index"])] = first_fill
    close15_times = [int(x["close_t"]) for x in candles15]
    close30_times = [int(x["close_t"]) for x in candles30m]
    close1h_times = [int(x["close_t"]) for x in candles1h]
    close4h_times = [int(x["close_t"]) for x in candles4h]
    close1d_times = [int(x["close_t"]) for x in candles1d]
    weekly_direction = [_path_direction(x) for x in candles1w]
    monthly_direction = [_path_direction(x) for x in candles1mo]
    daily_direction = [_path_direction(x) for x in candles1d]
    zones = []
    for tf, bars, obs in (("4H", candles4h, obs4h), ("1H", candles1h, obs1h)):
        closes = [int(x["close_t"]) for x in bars]
        for zone in obs:
            created = int(zone["created_index"])
            available_at = closes[created]
            first5 = bisect_right(close5_times, available_at)
            if first5 >= len(candles5) - 2:
                continue
            vi_source = vi4h if tf == "4H" else vi1h
            bpr_source = bpr4h if tf == "4H" else bpr1h
            vi_overlap = any(
                v["side"] == zone["side"] and _overlap(
                    float(zone["full_low"]), float(zone["full_high"]),
                    float(v["low"]), float(v["high"])
                )
                for v in vi_source if int(v["created_index"]) <= created
            )
            bpr_overlap = any(
                _overlap(float(zone["full_low"]), float(zone["full_high"]),
                         float(v["low"]), float(v["high"]))
                for v in bpr_source if int(v["created_index"]) <= created
            )
            zones.append({
                **zone, "source_tf": tf, "source_bar_index": created,
                "available_close_t": available_at, "first_5m_index": first5,
                "volume_imbalance_confluence": vi_overlap,
                "bpr_confluence": bpr_overlap,
            })
    # Expand standard OB/AOB candidates into Lecture 6's separate POI routes.
    # The same price zone can have multiple route labels; the lifecycle key below
    # keeps those hypotheses separate for backtesting.
    base_zones = list(zones)
    lecture6_routes = []
    for tf, bars, obs_structure, sweep_structure in (
        ("4H", candles4h, structure4h, structure4h),
        ("1H", candles1h, structure1h, structure1h_nested),
    ):
        tf_zones = [z for z in base_zones if z.get("source_tf") == tf]
        lecture6_routes.extend(add_lecture6_ob_poi_routes(
            tf_zones, obs_structure, tf
        ))
        lecture6_routes.extend(detect_lecture6_sweep_pois(
            bars, sweep_structure, tf, close5_times,
            event_sweep_window=12 if tf == "4H" else 24,
        ))
    zones = lecture6_routes
    zones.sort(key=lambda z: (z["first_5m_index"], z.get("poi_path", "")))

    signals = []
    midpoint_close_signals = []
    mss_direct_signals = []
    topdown_matrix = defaultdict(list)
    diagnostics = defaultdict(int)
    seen_zone_keys = set()
    poi_journal = []
    max_poi_wait = 12 * 24 * 12  # 12 days of 5-minute candles
    for zone in zones:
        side = zone["side"]
        zone_key = (
            zone["source_tf"], zone["kind"], side, int(zone["created_index"]),
            round(float(zone["full_low"]), 2), round(float(zone["full_high"]), 2),
            zone.get("poi_path", "BASE"),
        )
        if zone_key in seen_zone_keys:
            diagnostics["duplicate_poi_zones_skipped"] += 1
            continue
        seen_zone_keys.add(zone_key)
        zone_id = "|".join(map(str, zone_key))
        audit = {
            "poi_id": zone_id, "source_tf": zone["source_tf"], "kind": zone["kind"],
            "poi_path": zone.get("poi_path", "BASE"),
            "side": side, "created_index": int(zone["created_index"]),
            "source_start_index": int(zone["source_start_index"]),
            "available_close_t": int(zone["available_close_t"]),
            "first_5m_index": int(zone["first_5m_index"]),
            "zone_low": round(float(zone["low"]), 2),
            "zone_high": round(float(zone["high"]), 2),
            "full_low": round(float(zone["full_low"]), 2),
            "full_high": round(float(zone["full_high"]), 2),
            "fvg_confluence": bool(zone.get("fvg_confluence")),
            "bpr_confluence": bool(zone.get("bpr_confluence")),
            "volume_imbalance_confluence": bool(zone.get("volume_imbalance_confluence")),
            "status": "PENDING", "touch_window_complete": False,
        }
        poi_journal.append(audit)
        start = int(zone["first_5m_index"])
        end = min(len(candles5) - 100, start + max_poi_wait)
        if end <= start:
            audit["touch_window_complete"] = False
            audit["status"] = "INSUFFICIENT_FORWARD_DATA"
            diagnostics["zones_considered"] += 1
            continue
        diagnostics["zones_considered"] += 1
        touch_index = None  # strict legacy-path touch (requires 4H bias/PD gates)
        matrix_touch_index = None  # independent top-down research touch (context gates tested separately)
        matrix_zone = None
        full_zone = (float(zone["full_low"]), float(zone["full_high"]))
        overlap_zone = (float(zone["low"]), float(zone["high"]))
        # An OB whose associated FVG was already mitigated uses the full block;
        # otherwise retain the FVG-overlap wick segment. AOB always uses full block.
        for i in range(start, end):
            bar = candles5[i]
            h4i, h1i = h4_to_5[i], h1_to_5[i]
            first_fill = None
            if zone["kind"] == "OB" and zone.get("associated_fvg_index") is not None:
                fvg_index = int(zone["associated_fvg_index"])
                # Convert source timeframe FVG index back to source bar and test full fill.
                first_fill = (
                    fvg_first_fill_4h.get(fvg_index) if zone["source_tf"] == "4H"
                    else fvg_first_fill_1h.get(fvg_index)
                )
            lo, hi, mean_threshold = _poi_retest_geometry(zone, first_fill, i)
            use_mean_threshold = mean_threshold is not None
            close = _v(bar, "c")
            # The full block's far edge can be wicked through before the
            # active OB/AOB retest geometry is accepted. Such a zone is spent,
            # even when it closes back inside the original block.
            if zone["kind"] in ("OB", "AOB") and _full_block_mitigation_hit(bar, zone):
                if use_mean_threshold:
                    threshold = float(mean_threshold)
                    touched = _v(bar, "l") <= threshold <= _v(bar, "h")
                else:
                    touched = _v(bar, "l") <= hi and _v(bar, "h") >= lo
                audit.update({
                    "full_mitigation_index": i,
                    "full_mitigation_time": int(bar["t"]),
                    "close_invalidated_at_full_mitigation": (
                        close < float(zone["full_low"]) if side == "LONG"
                        else close > float(zone["full_high"])
                    ),
                })
                if touched:
                    audit.update({
                        "status": "FULLY_MITIGATED_AT_FIRST_TOUCH",
                        "touch_window_complete": True,
                        "first_touch_index": i,
                        "first_touch_time": int(bar["t"]),
                        "first_touch_open": round(_v(bar, "o"), 2),
                        "first_touch_high": round(_v(bar, "h"), 2),
                        "first_touch_low": round(_v(bar, "l"), 2),
                        "first_touch_close": round(close, 2),
                        "bars_to_first_touch": i - start,
                        "touch_rule": "FULL_BLOCK_FAR_EDGE",
                        "effective_low": round(lo, 2),
                        "effective_high": round(hi, 2),
                        **_poi_post_touch_metrics(candles5, zone, i, lo, hi),
                        "full_mitigation_index": i,
                        "fully_mitigated_within_24h": True,
                        "full_mitigation_at_first_touch": True,
                    })
                    diagnostics["poi_first_touches"] += 1
                    diagnostics["poi_fully_mitigated_at_first_touch"] += 1
                else:
                    audit["status"] = "FULLY_MITIGATED_BEFORE_FIRST_TOUCH"
                    diagnostics["poi_fully_mitigated_before_touch"] += 1
                break
            invalid = close < lo if side == "LONG" else close > hi
            if invalid:
                audit.update({
                    "status": "INVALIDATED_BEFORE_FIRST_TOUCH",
                    "touch_window_complete": True,
                    "invalidated_index": i, "invalidated_close": round(close, 2),
                })
                break
            if use_mean_threshold:
                threshold = float(mean_threshold)
                touched = _v(bar, "l") <= threshold <= _v(bar, "h")
                # Main threshold is the 50% level of the complete grouped block.
                if (side == "LONG" and close < threshold) or (
                    side == "SHORT" and close > threshold
                ):
                    audit["status"] = (
                        "FIRST_TOUCH_CLOSED_THROUGH_MEAN"
                        if touched else "MEAN_THRESHOLD_CROSSED_WITHOUT_BAR_INTERSECTION"
                    )
                    if touched:
                        audit.update({
                            "touch_window_complete": True,
                            "first_touch_index": i,
                            "first_touch_time": int(bar["t"]),
                            "first_touch_open": round(_v(bar, "o"), 2),
                            "first_touch_high": round(_v(bar, "h"), 2),
                            "first_touch_low": round(_v(bar, "l"), 2),
                            "first_touch_close": round(close, 2),
                            "bars_to_first_touch": i - start,
                            "touch_rule": "50_PERCENT_MEAN_FAILED_CLOSE",
                            "effective_low": round(lo, 2),
                            "effective_high": round(hi, 2),
                            **_poi_post_touch_metrics(candles5, zone, i, lo, hi),
                        })
                        diagnostics["poi_first_touches"] += 1
                    break
            else:
                touched = _v(bar, "l") <= hi and _v(bar, "h") >= lo
            if not touched:
                continue
            if enable_topdown_matrix and matrix_touch_index is None:
                matrix_touch_index = i
                matrix_zone = {**zone, "effective_low": lo, "effective_high": hi}
            # The first geometric touch consumes this POI. Context failure must not
            # allow a later retest to be cherry-picked as a fresh setup.
            audit.update({
                "status": "FIRST_TOUCH_OBSERVED",
                "touch_window_complete": True,
                "first_touch_index": i,
                "first_touch_time": int(bar["t"]),
                "first_touch_open": round(_v(bar, "o"), 2),
                "first_touch_high": round(_v(bar, "h"), 2),
                "first_touch_low": round(_v(bar, "l"), 2),
                "first_touch_close": round(close, 2),
                "bars_to_first_touch": i - start,
                "touch_rule": "50_PERCENT_MEAN" if use_mean_threshold else "ZONE_OVERLAP",
                "effective_low": round(lo, 2), "effective_high": round(hi, 2),
                **_poi_post_touch_metrics(candles5, zone, i, lo, hi),
            })
            if h4i < 0 or h1i < 0:
                audit["status"] = "TOUCHED_WITHOUT_COMPLETED_HTF_CONTEXT"
                break
            h4ctx = structure4h["snapshots"][h4i]
            expected_trend = "BULLISH" if side == "LONG" else "BEARISH"
            sweep_flags = long_sweep_flags if side == "LONG" else short_sweep_flags
            sweep_window_start = max(0, i - 36)
            recent_sweep_at_touch = any(
                sweep_flags[k] for k in range(sweep_window_start, i + 1)
            )
            countertrend_1h = _is_1h_reversal_allowed(
                zone["source_tf"], h4ctx["trend"], side,
                allow_1h_reversal, recent_sweep_at_touch,
            )
            h4_aligned = h4ctx["trend"] == expected_trend
            if not h4_aligned and not countertrend_1h:
                diagnostics["first_touch_wrong_4h_bias"] += 1
                audit["status"] = "TOUCHED_WRONG_4H_BIAS"
                audit["four_hour_trend_at_touch"] = h4ctx["trend"]
                break

            # Continuation uses the 4H dealing range. A countertrend 1H fallback
            # uses its own 1H range and is allowed only after a recent liquidity sweep.
            if countertrend_1h:
                low_range, high_range = _active_dealing_range(structure1h, h1i)
                range_tf = "1H"
                if low_range is None or high_range is None:
                    audit["status"] = "REVERSAL_WITHOUT_ACTIVE_1H_RANGE"
                    break
                if not recent_sweep_at_touch:
                    diagnostics["one_hour_reversal_without_sweep"] += 1
                    audit["status"] = "TOUCHED_1H_REVERSAL_WITHOUT_SWEEP"
                    break
            else:
                low_range, high_range = _active_dealing_range(structure4h, h4i)
                range_tf = "4H"
                if low_range is None or high_range is None:
                    audit["status"] = "TOUCHED_WITHOUT_ACTIVE_4H_RANGE"
                    break
                if zone["source_tf"] == "1H":
                    poi_midpoint = (float(zone["full_low"]) + float(zone["full_high"])) / 2
                    if not low_range <= poi_midpoint <= high_range:
                        diagnostics["one_hour_poi_outside_4h_range"] += 1
                        audit["status"] = "TOUCHED_1H_POI_OUTSIDE_4H_RANGE"
                        break

            midpoint = (low_range + high_range) / 2
            in_pd = close <= midpoint if side == "LONG" else close >= midpoint
            if not in_pd:
                audit["status"] = "TOUCHED_OUTSIDE_PREMIUM_DISCOUNT_SIDE"
                audit["analysis_range_tf"] = range_tf
                audit["analysis_range_low"] = round(low_range, 2)
                audit["analysis_range_high"] = round(high_range, 2)
                break
            if not recent_sweep_at_touch:
                diagnostics["poi_touch_without_recent_sweep"] += 1
            touch_index = i
            audit["status"] = "POI_TOUCH_CONTEXT_CONFIRMED"
            audit["four_hour_trend_at_touch"] = h4ctx["trend"]
            audit["analysis_range_tf"] = range_tf
            audit["analysis_range_low"] = round(low_range, 2)
            audit["analysis_range_high"] = round(high_range, 2)
            audit["premium_discount_aligned"] = True
            audit["liquidity_sweep_seen_at_touch"] = recent_sweep_at_touch
            audit["countertrend_1h_fallback"] = countertrend_1h
            zone = {**zone, "effective_low": lo, "effective_high": hi,
                    "countertrend_1h": countertrend_1h, "analysis_range_tf": range_tf}
            diagnostics["poi_first_touches"] += 1
            break
        if touch_index is None and matrix_touch_index is None:
            if audit["status"] == "PENDING":
                audit["status"] = (
                    "UNTOUCHED_EXPIRED" if end >= start + max_poi_wait
                    else "UNTOUCHED_AT_DATA_END"
                )
                audit["touch_window_complete"] = end >= start + max_poi_wait
                audit["bars_observed_for_touch"] = max(0, end - start)
            continue
        if matrix_touch_index is None and touch_index is not None:
            matrix_touch_index = touch_index
            matrix_zone = {**zone, "effective_low": audit.get("effective_low", zone["low"]),
                           "effective_high": audit.get("effective_high", zone["high"])}

        # Independent top-down entry matrix: a POI touch is not discarded merely
        # because the legacy 15M -> 5M FVG-retest chain later fails. Daily/4H/1H
        # define context; 30M/15M/5M define three separately backtested entries.
        if enable_topdown_matrix and matrix_matrix_touch_index is not None:
            touch_h4i, touch_h1i, touch_d1i = (
                h4_to_5[matrix_touch_index], h1_to_5[matrix_touch_index], d1_to_5[matrix_touch_index]
            )
            if touch_h4i >= 0 and touch_h1i >= 0 and touch_d1i >= 0:
                h4_trend_touch = structure4h["snapshots"][touch_h4i]["trend"]
                h1_trend_touch = structure1h["snapshots"][touch_h1i]["trend"]
                expected = "BULLISH" if side == "LONG" else "BEARISH"
                countertrend = h4_trend_touch != expected
                sweep_flags_touch = long_sweep_flags if side == "LONG" else short_sweep_flags
                recent_sweep_touch = any(
                    sweep_flags_touch[k] for k in range(max(0, matrix_touch_index - 36), matrix_touch_index + 1)
                )
                h4_range_touch = _active_dealing_range(structure4h, touch_h4i)
                h1_range_touch = _active_dealing_range(structure1h, touch_h1i)
                range_touch = (
                    h1_range_touch
                    if matrix_zone["source_tf"] == "1H" and countertrend
                    else h4_range_touch
                )
                range_ok = range_touch[0] is not None and range_touch[1] is not None
                if matrix_zone["source_tf"] == "1H" and not countertrend and h4_range_touch[0] is not None:
                    poi_center = (float(matrix_zone["full_low"]) + float(matrix_zone["full_high"])) / 2
                    range_ok = range_ok and h4_range_touch[0] <= poi_center <= h4_range_touch[1]
                if range_ok and (not countertrend or recent_sweep_touch):
                    # The zone itself must be in the correct parent dealing-range
                    # half. We deliberately do NOT use the touch candle's close as
                    # the PD test; that wrongly rejects deep, valid mitigation taps.
                    source_mid = (float(range_touch[0]) + float(range_touch[1])) / 2
                    poi_center = (float(matrix_zone["full_low"]) + float(matrix_zone["full_high"])) / 2
                    location_aligned = poi_center <= source_mid if side == "LONG" else poi_center >= source_mid
                    touch15_idx = bisect_right(close15_times, int(candles5[matrix_touch_index]["close_t"])) - 1
                    touch30_idx = bisect_right(close30_times, int(candles5[matrix_touch_index]["close_t"])) - 1
                    touch5_idx = matrix_touch_index
                    reversal_shift_15 = (
                        _first_post_touch_prior_swing_break(candles15, structure15, touch15_idx, side, 48)
                        if countertrend and touch15_idx >= 0 else None
                    )
                    if not countertrend or reversal_shift_15 is not None:
                        # If Daily opposes but 4H/1H agree, do not kill a valid intraday
                        # continuation. Daily path is recorded as context, not a hard gate.
                        daily_dir_touch = daily_direction[touch_d1i]
                        daily_trend_touch = structure1d["snapshots"][touch_d1i]["trend"]
                        daily_aligned_touch = daily_trend_touch == expected
                        h1_aligned_touch = h1_trend_touch == expected
                        context_score = (
                            2 * int(h4_trend_touch == expected)
                            + int(h1_aligned_touch)
                            + int(daily_aligned_touch)
                        )
                        tf_specs = [
                            ("30M", candles30m, structure30m, touch30_idx, close30_times, 24),
                            ("15M", candles15, structure15, touch15_idx, close15_times, 48),
                            ("5M", candles5, structure5, touch5_idx, close5_times, 144),
                        ]
                        for entry_tf, tf_bars, tf_structure, tf_touch, tf_close_times, max_wait in tf_specs:
                            if tf_touch < 0:
                                continue
                            if countertrend and entry_tf == "15M":
                                confirmation = reversal_shift_15
                            else:
                                confirmation = _first_post_touch_prior_swing_break(
                                    tf_bars, tf_structure, tf_touch, side, max_wait
                                )
                            if confirmation is None:
                                continue
                            # For reversals, the lower-timeframe trigger must occur only
                            # after the 15M CHoCH; never enter before reversal confirmation.
                            if countertrend and entry_tf != "15M":
                                confirm_close_t = int(tf_bars[int(confirmation["index"])]["close_t"])
                                shift_close_t = int(candles15[int(reversal_shift_15["index"])]["close_t"])
                                if confirm_close_t <= shift_close_t:
                                    continue
                            confirm_idx = int(confirmation["index"])
                            signal_index = bisect_right(
                                close5_times, int(tf_bars[confirm_idx]["close_t"])
                            ) - 1
                            if signal_index <= matrix_touch_index or signal_index >= len(candles5) - 300:
                                continue
                            # Full-block mitigation at any later point consumes the POI.
                            full_low, full_high = float(matrix_zone["full_low"]), float(matrix_zone["full_high"])
                            if matrix_zone["kind"] in ("OB", "AOB") and any(
                                (_v(candles5[k], "l") <= full_low if side == "LONG"
                                 else _v(candles5[k], "h") >= full_high)
                                for k in range(matrix_touch_index + 1, signal_index + 1)
                            ):
                                continue
                            atr_value = atr5[signal_index]
                            if atr_value is None or atr_value <= 0:
                                continue
                            signal_entry_ref = _v(candles5[signal_index], "c")
                            stop = (
                                full_low - 0.12 * float(atr_value) if side == "LONG"
                                else full_high + 0.12 * float(atr_value)
                            )
                            risk = signal_entry_ref - stop if side == "LONG" else stop - signal_entry_ref
                            if risk <= 0 or risk / signal_entry_ref > 0.025:
                                continue
                            # Nearest confirmed, not-yet-swept HTF liquidity pool.
                            liquidity_candidates = []
                            source_sets = [
                                (candles4h, structure4h, touch_h4i),
                                (candles1h, structure1h, touch_h1i),
                            ]
                            for src_bars, src_structure, src_idx in source_sets:
                                pivots = (src_structure["highs"] if side == "LONG" else src_structure["lows"])[-48:]
                                for pivot in pivots:
                                    if int(pivot["confirm_index"]) > src_idx:
                                        continue
                                    level = float(pivot["price"])
                                    if (level <= signal_entry_ref if side == "LONG" else level >= signal_entry_ref):
                                        continue
                                    confirm_pivot = int(pivot["confirm_index"])
                                    is_swept = any(
                                        (_v(src_bars[q], "h") >= level if side == "LONG"
                                         else _v(src_bars[q], "l") <= level)
                                        for q in range(confirm_pivot + 1, src_idx + 1)
                                    )
                                    if not is_swept:
                                        liquidity_candidates.append(level)
                            previous_day = candles1d[touch_d1i]
                            daily_level = _v(previous_day, "h" if side == "LONG" else "l")
                            if (daily_level > signal_entry_ref if side == "LONG"
                                else daily_level < signal_entry_ref):
                                liquidity_candidates.append(daily_level)
                            if not liquidity_candidates:
                                continue
                            liq_target = (
                                min(liquidity_candidates) if side == "LONG"
                                else max(liquidity_candidates)
                            )
                            liq_reward = liq_target - signal_entry_ref if side == "LONG" else signal_entry_ref - liq_target
                            liq_rr = liq_reward / risk
                            if liq_rr < 1.0:
                                continue
                            for target_rr in (1.0, 1.25, 1.5):
                                if liq_rr + 1e-9 < target_rr:
                                    continue
                                target = (
                                    signal_entry_ref + target_rr * risk if side == "LONG"
                                    else signal_entry_ref - target_rr * risk
                                )
                                model = f"{entry_tf}_RR_{target_rr:.2f}"
                                signal_record = {
                                    "signal_index": signal_index, "side": side,
                                    "entry_tf": entry_tf, "setup_type": "SWEEP_PLUS_15M_PRIOR_SWING_SHIFT" if countertrend else "HTF_CONTINUATION_PRIOR_SWING_BREAK",
                                    "confirmation_rule": "15M prior swing break after sweep" if countertrend and entry_tf == "15M" else "prior confirmed swing break",
                                    "poi_tf": matrix_zone["source_tf"], "poi_module": matrix_zone["kind"],
                                    "poi_path": matrix_zone.get("poi_path", "BASE"),
                                    "poi_created_index": int(matrix_zone["created_index"]),
                                    "matrix_touch_index": int(matrix_touch_index),
                                    "confirmation_index": confirm_idx,
                                    "confirmation_level": float(confirmation["level"]),
                                    "entry_reference": signal_entry_ref,
                                    "stop": round(stop, 8), "target": round(target, 8),
                                    "planned_rr": target_rr,
                                    "target_liquidity": round(liq_target, 8),
                                    "daily_path_direction": int(daily_dir_touch),
                                    "daily_trend": daily_trend_touch,
                                    "daily_aligned": bool(daily_aligned_touch),
                                    "h4_trend": h4_trend_touch, "h1_trend": h1_trend_touch,
                                    "h4_aligned": h4_trend_touch == expected,
                                    "h1_aligned": h1_aligned_touch,
                                    "context_score": context_score,
                                    "countertrend": bool(countertrend),
                                    "recent_liquidity_sweep": bool(recent_sweep_touch),
                                    "poi_location_aligned": bool(location_aligned),
                                }
                                topdown_matrix[model].append(signal_record)
                                route_model = f"{model}__{matrix_zone.get('poi_path', 'BASE')}"
                                topdown_matrix[route_model].append(signal_record)

        # Legacy strategy still uses its stricter 4H continuation / gated reversal path.
        if touch_index is None:
            continue

        touch15 = bisect_right(
            [int(x["t"]) for x in candles15], int(candles5[touch_index]["t"])
        ) - 1  # exclude the 15m candle containing the POI tap from post-touch pivots
        if touch15 < 0:
            continue
        mss = (
            _first_post_touch_choch(candles15, structure15, touch15, side)
            if zone.get("countertrend_1h") else
            _first_post_touch_mss(candles15, structure15, touch15, side)
        )
        if mss is None:
            diagnostics["no_15m_mss"] += 1
            audit["status"] = "TOUCHED_NO_15M_MSS"
            continue
        effective_low = float(zone.get("effective_low", zone["low"]))
        effective_high = float(zone.get("effective_high", zone["high"]))
        mss15_close_t = int(candles15[mss["index"]]["close_t"])
        mss5_candidate = bisect_right(close5_times, mss15_close_t)
        invalid_before_mss = any(
            (_v(candles5[k], "c") < effective_low if side == "LONG"
             else _v(candles5[k], "c") > effective_high)
            for k in range(touch_index + 1, min(mss5_candidate + 1, len(candles5)))
        )
        if invalid_before_mss:
            diagnostics["poi_invalidated_before_mss"] += 1
            audit["status"] = "TOUCHED_INVALIDATED_BEFORE_MSS"
            continue
        mss5_index = bisect_right(close5_times, mss15_close_t)
        if mss5_index >= len(candles5) - 50:
            audit["status"] = "MSS_TOO_CLOSE_TO_DATA_END"
            continue
        audit["mss_15m_index"] = int(mss["index"])
        audit["mss_15m_swing_index"] = int(mss["swing_index"])
        audit["mss_15m_level"] = round(float(mss["level"]), 2)
        diagnostics["mss_confirmed"] += 1

        # Separate simple-entry ablation: a completed 15m MSS is sufficient;
        # execution is the next 5m open without waiting for a 5m FVG retest.
        direct_signal_index = mss5_index - 1
        if direct_signal_index >= 0 and atr5[direct_signal_index] is not None:
            direct_h4i = h4_to_5[direct_signal_index]
            direct_d1i = d1_to_5[direct_signal_index]
            direct_h1i = h1_to_5[direct_signal_index]
            direct_m30i = m30_to_5[direct_signal_index]
            direct_w1i = w1_to_5[direct_signal_index]
            direct_moi = mo_to_5[direct_signal_index]
            direct_h4_trend = (
                structure4h["snapshots"][direct_h4i]["trend"]
                if direct_h4i >= 0 else "NEUTRAL"
            )
            expected_trend = "BULLISH" if side == "LONG" else "BEARISH"
            direct_countertrend_1h = bool(
                zone.get("countertrend_1h") and direct_h4_trend != expected_trend
            )
            if direct_h4_trend != expected_trend and not direct_countertrend_1h:
                diagnostics["mss_direct_wrong_4h_bias"] += 1
            elif direct_d1i < 0:
                diagnostics["mss_direct_missing_daily_context"] += 1
            else:
                poi_low = (
                    float(zone["effective_low"]) if zone.get("effective_low") is not None
                    else float(zone["low"])
                )
                poi_high = (
                    float(zone["effective_high"]) if zone.get("effective_high") is not None
                    else float(zone["high"])
                )
                direct_entry = _v(candles5[direct_signal_index], "c")
                direct_targets = []
                if side == "LONG":
                    for pivot in structure4h["highs"]:
                        if pivot["confirm_index"] <= direct_h4i and pivot["price"] > direct_entry:
                            swept = any(
                                _v(candles4h[k], "h") >= pivot["price"]
                                for k in range(pivot["confirm_index"] + 1, direct_h4i + 1)
                            )
                            if not swept:
                                direct_targets.append(pivot["price"])
                    pdh = _v(candles1d[direct_d1i], "h")
                    pdh_swept = any(
                        _v(candles5[k], "h") >= pdh
                        for k in range(day_start_index[direct_signal_index], direct_signal_index + 1)
                    )
                    if pdh > direct_entry and not pdh_swept:
                        direct_targets.append(pdh)
                    direct_target = min(
                        (x for x in direct_targets if x > direct_entry), default=None
                    )
                else:
                    for pivot in structure4h["lows"]:
                        if pivot["confirm_index"] <= direct_h4i and pivot["price"] < direct_entry:
                            swept = any(
                                _v(candles4h[k], "l") <= pivot["price"]
                                for k in range(pivot["confirm_index"] + 1, direct_h4i + 1)
                            )
                            if not swept:
                                direct_targets.append(pivot["price"])
                    pdl = _v(candles1d[direct_d1i], "l")
                    pdl_swept = any(
                        _v(candles5[k], "l") <= pdl
                        for k in range(day_start_index[direct_signal_index], direct_signal_index + 1)
                    )
                    if pdl < direct_entry and not pdl_swept:
                        direct_targets.append(pdl)
                    direct_target = max(
                        (x for x in direct_targets if x < direct_entry), default=None
                    )

                if direct_target is None and direct_h1i >= 0:
                    if side == "LONG":
                        h1_targets = [
                            p["price"] for p in structure1h["highs"]
                            if p["confirm_index"] <= direct_h1i and p["price"] > direct_entry
                            and not any(_v(candles1h[k], "h") >= p["price"]
                                        for k in range(p["confirm_index"] + 1, direct_h1i + 1))
                        ]
                        direct_target = min(h1_targets, default=None)
                    else:
                        h1_targets = [
                            p["price"] for p in structure1h["lows"]
                            if p["confirm_index"] <= direct_h1i and p["price"] < direct_entry
                            and not any(_v(candles1h[k], "l") <= p["price"]
                                        for k in range(p["confirm_index"] + 1, direct_h1i + 1))
                        ]
                        direct_target = max(h1_targets, default=None)

                plan = (
                    _mss_direct_plan(
                        side, direct_entry, poi_low, poi_high, float(mss["level"]),
                        float(atr5[direct_signal_index]), float(direct_target), min_rr,
                    ) if direct_target is not None else None
                )
                if plan is None:
                    diagnostics["mss_direct_no_target_or_rr"] += 1
                else:
                    direct_h1_close = _v(candles1h[direct_h1i], "c") if direct_h1i >= 0 else None
                    direct_h4_close = _v(candles4h[direct_h4i], "c") if direct_h4i >= 0 else None
                    direct_ema_ready = (
                        direct_h1i >= 0 and direct_h4i >= 0
                        and h1_ema25[direct_h1i] is not None
                        and h1_ema50[direct_h1i] is not None
                        and h4_ema25[direct_h4i] is not None
                        and h4_ema50[direct_h4i] is not None
                    )
                    direct_ema_long = bool(
                        direct_ema_ready and h1_ema25[direct_h1i] > h1_ema50[direct_h1i]
                        and h4_ema25[direct_h4i] > h4_ema50[direct_h4i]
                    )
                    direct_ema_short = bool(
                        direct_ema_ready and h1_ema25[direct_h1i] < h1_ema50[direct_h1i]
                        and h4_ema25[direct_h4i] < h4_ema50[direct_h4i]
                    )
                    direct_ema_price_long = bool(
                        direct_ema_ready and direct_h1_close > h1_ema25[direct_h1i]
                        and direct_h4_close > h4_ema25[direct_h4i]
                    )
                    direct_ema_price_short = bool(
                        direct_ema_ready and direct_h1_close < h1_ema25[direct_h1i]
                        and direct_h4_close < h4_ema25[direct_h4i]
                    )
                    direct_rvol = _rvol(v5, v5_mean, direct_signal_index)
                    direct_taker_ratio = _taker_buy_ratio(candles5[direct_signal_index])
                    direct_taker_pressure = (
                        2.0 * direct_taker_ratio - 1.0
                        if direct_taker_ratio is not None else None
                    )
                    direct_recent_sweep = any(
                        sweep_flags[k]
                        for k in range(max(0, touch_index - 36), touch_index + 1)
                    )
                    direct_d1dir = daily_direction[direct_d1i]
                    direct_m30_trend = (
                        structure30m["snapshots"][direct_m30i]["trend"]
                        if direct_m30i >= 0 else "NEUTRAL"
                    )
                    direct_m30_aligned = direct_m30_trend == expected_trend
                    direct_w1dir = weekly_direction[direct_w1i] if direct_w1i >= 0 else 0
                    direct_modir = monthly_direction[direct_moi] if direct_moi >= 0 else 0
                    direct_day_open = day_open[direct_signal_index]
                    if side == "LONG":
                        direct_macro_aligned = (
                            direct_d1dir > 0 and direct_entry <= direct_day_open
                            and (direct_w1dir > 0 or direct_modir > 0)
                        )
                        direct_ote_low = high_range - 0.79 * (high_range - low_range)
                        direct_ote_high = high_range - 0.618 * (high_range - low_range)
                    else:
                        direct_macro_aligned = (
                            direct_d1dir < 0 and direct_entry >= direct_day_open
                            and (direct_w1dir < 0 or direct_modir < 0)
                        )
                        direct_ote_low = low_range + 0.618 * (high_range - low_range)
                        direct_ote_high = low_range + 0.79 * (high_range - low_range)
                    direct_ote_aligned = direct_ote_low <= direct_entry <= direct_ote_high
                    mss_direct_signals.append({
                        "signal_index": direct_signal_index, "side": side,
                        "entry_mode": "NEXT_5M_OPEN", "entry_reference": direct_entry,
                        "stop": plan["stop"], "target": plan["target"],
                        "planned_rr": plan["planned_rr"],
                        "poi_module": zone["kind"], "poi_tf": zone["source_tf"],
                        "countertrend_1h_fallback": direct_countertrend_1h,
                        "analysis_range_tf": zone.get("analysis_range_tf", "4H"),
                        "poi_zone": [poi_low, poi_high], "entry_zone": None,
                        "poi_created_index": zone["created_index"],
                        "poi_source_start_index": zone["source_start_index"],
                        "touch_index": touch_index, "mss_15m_index": mss["index"],
                        "mss_15m_swing_index": mss["swing_index"],
                        "mss_15m_level": mss["level"],
                        "retest_confirmation": (
                            "15M_CHOCH_1H_REVERSAL" if direct_countertrend_1h
                            else "15M_MSS_DIRECT_NO_5M_FVG"
                        ),
                        "countertrend_1h_fallback": direct_countertrend_1h,
                        "analysis_range_tf": zone.get("analysis_range_tf", "4H"),
                        "ema25_50_aligned": direct_ema_long if side == "LONG" else direct_ema_short,
                        "ema_stack_and_price_aligned": (
                            direct_ema_price_long if side == "LONG" else direct_ema_price_short
                        ),
                        "ema_1h_aligned": bool(
                            direct_h1i >= 0 and h1_ema25[direct_h1i] is not None
                            and h1_ema50[direct_h1i] is not None
                            and ((h1_ema25[direct_h1i] > h1_ema50[direct_h1i])
                                 if side == "LONG" else
                                 (h1_ema25[direct_h1i] < h1_ema50[direct_h1i]))
                        ),
                        "rvol_5m": round(direct_rvol, 4) if direct_rvol is not None else None,
                        "taker_buy_ratio": round(direct_taker_ratio, 4) if direct_taker_ratio is not None else None,
                        "taker_pressure": round(direct_taker_pressure, 4) if direct_taker_pressure is not None else None,
                        "taker_buy_pressure_aligned": (
                            direct_taker_pressure is not None and
                            (direct_taker_pressure >= 0.10 if side == "LONG"
                             else direct_taker_pressure <= -0.10)
                        ),
                        "recent_liquidity_sweep": direct_recent_sweep,
                        "volume_aligned": direct_rvol is not None and direct_rvol >= 1.2,
                        "volume_aligned_1_0": direct_rvol is not None and direct_rvol >= 1.0,
                        "volume_aligned_1_5": direct_rvol is not None and direct_rvol >= 1.5,
                        "volume_aligned_2_0": direct_rvol is not None and direct_rvol >= 2.0,
                        "liquidity_sweep_source": next(
                            (sweep_sources[k] for k in range(touch_index, max(-1, touch_index - 37), -1)
                             if sweep_sources[k] is not None), None
                        ),
                        "volume_imbalance_confluence": bool(zone.get("volume_imbalance_confluence")),
                        "bpr_confluence": bool(zone.get("bpr_confluence")),
                        "utc_hour": utc_hour[direct_signal_index],
                        "daily_path_direction": direct_d1dir,
                        "weekly_path_direction": direct_w1dir,
                        "monthly_path_direction": direct_modir,
                        "daily_aligned": direct_d1dir == (1 if side == "LONG" else -1),
                        "macro_time_price_aligned": direct_macro_aligned,
                        "current_daily_open": direct_day_open,
                        "current_weekly_open": week_open[direct_signal_index],
                        "current_monthly_open": month_open[direct_signal_index],
                        "ote_4h_range_aligned": direct_ote_aligned,
                        "ote_4h_range_low": round(direct_ote_low, 2),
                        "ote_4h_range_high": round(direct_ote_high, 2),
                        "h4_dealing_range_low": round(low_range, 2),
                        "h4_dealing_range_high": round(high_range, 2),
                        "h4_trend": direct_h4_trend,
                        "h1_trend": structure1h["snapshots"][direct_h1i]["trend"]
                        if direct_h1i >= 0 else "NEUTRAL",
                        "m30_trend": direct_m30_trend, "m30_aligned": direct_m30_aligned,
                    })
                    diagnostics["mss_direct_signals_created"] += 1

        # Find the first causal 5m FVG in the displacement direction after the 15m MSS.
        fvg = None
        for j in range(mss5_index, min(len(candles5), mss5_index + 48)):
            matches = [x for x in fvg5_at.get(j, []) if x["side"] == side]
            if matches:
                # Require a displacement candle and a volume observation, but do not gate
                # baseline on RVOL; volume filtering is a separate test variant.
                fvg = matches[0]
                break
        if fvg is None:
            diagnostics["no_post_mss_5m_fvg"] += 1
            audit["status"] = "MSS_WITHOUT_5M_FVG"
            continue
        fvg_index = int(fvg["created_index"])
        audit["fvg_5m_index"] = fvg_index
        audit["fvg_5m_low"] = round(float(fvg["low"]), 2)
        audit["fvg_5m_high"] = round(float(fvg["high"]), 2)
        diagnostics["causal_5m_fvg"] += 1
        entry_zone = (float(fvg["low"]), float(fvg["high"]))
        entry_mid = float(fvg["mid"])
        if zone.get("effective_low") is not None:
            poi_low, poi_high = float(zone["effective_low"]), float(zone["effective_high"])
        else:
            poi_low, poi_high = float(zone["low"]), float(zone["high"])
        # First FVG retest only. A failed or invalid first touch consumes it.
        diagnostics["fvg_waiting_for_retest"] += 1
        signal_added = False
        retest_window_end = min(len(candles5) - 2, fvg_index + 72)
        for i in range(fvg_index + 1, retest_window_end):
            bar = candles5[i]
            close = _v(bar, "c")
            if (close < entry_zone[0] if side == "LONG" else close > entry_zone[1]):
                diagnostics["fvg_invalidated_before_retest"] += 1
                audit["status"] = "FVG_INVALIDATED_BEFORE_RETEST"
                audit["fvg_invalidated_index"] = i
                break
            touched = _v(bar, "l") <= entry_zone[1] and _v(bar, "h") >= entry_zone[0]
            if not touched:
                continue
            diagnostics["fvg_first_retest_touch"] += 1
            midpoint_reclaimed, strict_rejection = _fvg_retest_confirmation(
                bar, side, entry_mid
            )
            if not midpoint_reclaimed:
                diagnostics["fvg_first_retest_no_midpoint_reclaim"] += 1
                audit["status"] = "FVG_FIRST_RETEST_NO_MIDPOINT_RECLAIM"
                audit["fvg_first_retest_index"] = i
                audit["fvg_first_retest_open"] = round(_v(bar, "o"), 2)
                audit["fvg_first_retest_close"] = round(close, 2)
                audit["fvg_midpoint"] = round(entry_mid, 2)
                break
            if not strict_rejection:
                diagnostics["fvg_first_retest_midpoint_only"] += 1
            if atr5[i] is None or atr5[i] <= 0:
                diagnostics["fvg_retest_missing_atr"] += 1
                audit["status"] = "FVG_RETEST_MISSING_ATR"
                audit["fvg_first_retest_index"] = i
                break
            buffer = 0.10 * float(atr5[i])
            if side == "LONG":
                stop = min(poi_low, float(mss["level"])) - buffer
            else:
                stop = max(poi_high, float(mss["level"])) + buffer
            h4i = h4_to_5[i]
            d1i = d1_to_5[i]
            if h4i < 0 or d1i < 0:
                break
            # Liquidity destination: nearest confirmed external swing / previous-day extreme.
            targets = []
            if side == "LONG":
                for pivot in structure4h["highs"]:
                    if pivot["confirm_index"] <= h4i and pivot["price"] > entry_mid:
                        already_swept = any(
                            _v(candles4h[k], "h") >= pivot["price"]
                            for k in range(pivot["confirm_index"] + 1, h4i + 1)
                        )
                        if not already_swept:
                            targets.append(pivot["price"])
                if d1i > 0:
                    pdh = _v(candles1d[d1i], "h")
                    pdh_swept_today = any(
                        _v(candles5[k], "h") >= pdh
                        for k in range(day_start_index[i], i + 1)
                    )
                    if pdh > entry_mid and not pdh_swept_today:
                        targets.append(pdh)
                target = min((x for x in targets if x > entry_mid), default=None)
                risk = entry_mid - stop
                reward = target - entry_mid if target is not None else 0.0
            else:
                for pivot in structure4h["lows"]:
                    if pivot["confirm_index"] <= h4i and pivot["price"] < entry_mid:
                        already_swept = any(
                            _v(candles4h[k], "l") <= pivot["price"]
                            for k in range(pivot["confirm_index"] + 1, h4i + 1)
                        )
                        if not already_swept:
                            targets.append(pivot["price"])
                if d1i > 0:
                    pdl = _v(candles1d[d1i], "l")
                    pdl_swept_today = any(
                        _v(candles5[k], "l") <= pdl
                        for k in range(day_start_index[i], i + 1)
                    )
                    if pdl < entry_mid and not pdl_swept_today:
                        targets.append(pdl)
                target = max((x for x in targets if x < entry_mid), default=None)
                risk = stop - entry_mid
                reward = entry_mid - target if target is not None else 0.0
            planned_rr = reward / risk if risk > 0 else 0.0
            if target is None or planned_rr < min_rr:
                diagnostics["retest_rr_rejected"] += 1
                audit["status"] = "FVG_RETEST_RR_REJECTED"
                audit["fvg_first_retest_index"] = i
                audit["planned_rr"] = round(planned_rr, 4)
                audit["target"] = round(float(target), 2) if target is not None else None
                audit["stop"] = round(float(stop), 2)
                break
            h1i = h1_to_5[i]
            h4i = h4_to_5[i]
            h1_close = _v(candles1h[h1i], "c") if h1i >= 0 else None
            h4_close = _v(candles4h[h4i], "c") if h4i >= 0 else None
            ema_ready = (
                h1i >= 0 and h4i >= 0
                and h1_ema25[h1i] is not None and h1_ema50[h1i] is not None
                and h4_ema25[h4i] is not None and h4_ema50[h4i] is not None
            )
            ema_long = bool(
                ema_ready and h1_ema25[h1i] > h1_ema50[h1i]
                and h4_ema25[h4i] > h4_ema50[h4i]
            )
            ema_short = bool(
                ema_ready and h1_ema25[h1i] < h1_ema50[h1i]
                and h4_ema25[h4i] < h4_ema50[h4i]
            )
            ema_price_long = bool(
                ema_ready and h1_close > h1_ema25[h1i]
                and h4_close > h4_ema25[h4i]
            )
            ema_price_short = bool(
                ema_ready and h1_close < h1_ema25[h1i]
                and h4_close < h4_ema25[h4i]
            )
            rvol = _rvol(v5, v5_mean, fvg_index)
            taker_buy_ratio = _taker_buy_ratio(candles5[fvg_index])
            taker_pressure = (
                2.0 * taker_buy_ratio - 1.0 if taker_buy_ratio is not None else None
            )
            recent_sweep = any(
                sweep_flags[k] for k in range(max(0, touch_index - 36), touch_index + 1)
            )
            d1dir = daily_direction[d1i]
            m30i = m30_to_5[i]
            m30_trend = structure30m["snapshots"][m30i]["trend"] if m30i >= 0 else "NEUTRAL"
            m30_aligned = m30_trend == ("BULLISH" if side == "LONG" else "BEARISH")
            w1i, moi = w1_to_5[i], mo_to_5[i]
            w1dir = weekly_direction[w1i] if w1i >= 0 else 0
            modir = monthly_direction[moi] if moi >= 0 else 0
            current_close = _v(candles5[i], "c")
            if side == "LONG":
                open_price_aligned = (
                    d1dir > 0 and current_close <= day_open[i]
                    and (w1dir > 0 or modir > 0)
                )
                ote_low = high_range - 0.79 * (high_range - low_range)
                ote_high = high_range - 0.618 * (high_range - low_range)
            else:
                open_price_aligned = (
                    d1dir < 0 and current_close >= day_open[i]
                    and (w1dir < 0 or modir < 0)
                )
                ote_low = low_range + 0.618 * (high_range - low_range)
                ote_high = low_range + 0.79 * (high_range - low_range)
            ote_aligned = ote_low <= current_close <= ote_high
            candidate_signal = {
                "signal_index": i, "side": side, "entry_mode": "NEXT_5M_OPEN",
                "entry_reference": entry_mid, "stop": stop, "target": float(target),
                "planned_rr": round(planned_rr, 4),
                "poi_module": zone["kind"], "poi_tf": zone["source_tf"],
                "countertrend_1h_fallback": bool(zone.get("countertrend_1h")),
                "analysis_range_tf": zone.get("analysis_range_tf", "4H"),
                "poi_zone": [poi_low, poi_high], "entry_zone": list(entry_zone),
                "poi_created_index": zone["created_index"],
                "poi_source_start_index": zone["source_start_index"],
                "touch_index": touch_index, "mss_15m_index": mss["index"],
                "mss_15m_swing_index": mss["swing_index"], "fvg_5m_index": fvg_index,
                "ema25_50_aligned": ema_long if side == "LONG" else ema_short,
                "ema_stack_and_price_aligned": (
                    ema_price_long if side == "LONG" else ema_price_short
                ),
                "ema_1h_aligned": (
                    h1_ema25[h1i] is not None and h1_ema50[h1i] is not None
                    and ((h1_ema25[h1i] > h1_ema50[h1i]) if side == "LONG"
                         else (h1_ema25[h1i] < h1_ema50[h1i]))
                ),
                "rvol_5m": round(rvol, 4) if rvol is not None else None,
                "taker_buy_ratio": round(taker_buy_ratio, 4) if taker_buy_ratio is not None else None,
                "taker_pressure": round(taker_pressure, 4) if taker_pressure is not None else None,
                "taker_buy_pressure_aligned": (
                    taker_pressure is not None and
                    (taker_pressure >= 0.10 if side == "LONG" else taker_pressure <= -0.10)
                ),
                "recent_liquidity_sweep": recent_sweep,
                "volume_aligned": rvol is not None and rvol >= 1.2,
                "volume_aligned_1_0": rvol is not None and rvol >= 1.0,
                "volume_aligned_1_5": rvol is not None and rvol >= 1.5,
                "volume_aligned_2_0": rvol is not None and rvol >= 2.0,
                "liquidity_sweep_source": next(
                    (sweep_sources[k] for k in range(touch_index, max(-1, touch_index - 37), -1)
                     if sweep_sources[k] is not None), None
                ),
                "volume_imbalance_confluence": bool(zone.get("volume_imbalance_confluence")),
                "bpr_confluence": bool(zone.get("bpr_confluence")),
                "utc_hour": utc_hour[i],
                "daily_path_direction": d1dir,
                "weekly_path_direction": w1dir,
                "monthly_path_direction": modir,
                "daily_aligned": d1dir == (1 if side == "LONG" else -1),
                "macro_time_price_aligned": open_price_aligned,
                "current_daily_open": day_open[i],
                "current_weekly_open": week_open[i],
                "current_monthly_open": month_open[i],
                "ote_4h_range_aligned": ote_aligned,
                "ote_4h_range_low": round(ote_low, 2),
                "ote_4h_range_high": round(ote_high, 2),
                "h4_dealing_range_low": round(low_range, 2),
                "h4_dealing_range_high": round(high_range, 2),
                "h4_trend": structure4h["snapshots"][h4i]["trend"],
                "h1_trend": structure1h["snapshots"][h1i]["trend"] if h1i >= 0 else "NEUTRAL",
                "m30_trend": m30_trend,
                "m30_aligned": m30_aligned,
            }
            midpoint_close_signals.append({
                **candidate_signal, "retest_confirmation": "MIDPOINT_CLOSE_ONLY"
            })
            if strict_rejection:
                signals.append({
                    **candidate_signal,
                    "retest_confirmation": "MIDPOINT_CLOSE_AND_DIRECTIONAL_BODY",
                })
                diagnostics["signals"] += 1
                signal_added = True
                audit["status"] = "TRADE_SIGNAL_CREATED"
            else:
                audit["status"] = "FVG_FIRST_RETEST_MIDPOINT_ONLY_CANDIDATE"
            audit["fvg_first_retest_index"] = i
            audit["fvg_first_retest_open"] = round(_v(bar, "o"), 2)
            audit["fvg_first_retest_close"] = round(close, 2)
            audit["fvg_midpoint"] = round(entry_mid, 2)
            audit["fvg_directional_body_confirmed"] = strict_rejection
            audit["planned_rr"] = round(planned_rr, 4)
            audit["entry_zone"] = [round(entry_zone[0], 2), round(entry_zone[1], 2)]
            audit["stop"] = round(float(stop), 2)
            audit["target"] = round(float(target), 2)
            break
        if not signal_added and audit["status"] == "POI_TOUCH_CONTEXT_CONFIRMED":
            audit["status"] = "FVG_RETEST_WINDOW_EXPIRED"

    diagnostics["midpoint_close_only_signals"] = midpoint_close_signals
    diagnostics["mss_direct_signals"] = mss_direct_signals
    diagnostics["poi_journal"] = poi_journal
    diagnostics["poi_status_counts"] = {
        status: sum(1 for item in poi_journal if item["status"] == status)
        for status in sorted({item["status"] for item in poi_journal})
    }
    diagnostics.update({
        "status": "COMPLETED",
        "candles_5m": len(candles5), "candles_15m": len(candles15),
        "candles_30m": len(candles30m), "candles_1h": len(candles1h),
        "candles_4h": len(candles4h),
        "candles_1d": len(candles1d), "candles_1w": len(candles1w),
        "candles_1mo": len(candles1mo),
        "zones_4h_1h": len(zones), "fvg_5m": len(fvgs5),
        "ob_1h": len(obs1h), "aob_1h": sum(x["kind"] == "AOB" for x in obs1h),
        "ob_4h": len(obs4h), "aob_4h": sum(x["kind"] == "AOB" for x in obs4h),
        "bpr_1h": len(bpr1h), "bpr_4h": len(bpr4h),
        "volume_imbalance_1h": len(vi1h), "volume_imbalance_4h": len(vi4h),
        "liquidity_sweeps_long": sum(long_sweep_flags),
        "liquidity_sweeps_short": sum(short_sweep_flags),
    })
    if enable_topdown_matrix:
        diagnostics["topdown_entry_matrix"] = {k: v for k, v in topdown_matrix.items()}
    return signals, dict(diagnostics)


def simulate(candles: list[dict], signals: list[dict], start: int, end: int,
             fee_bps: float = 5.0, slippage_bps: float = 2.0,
             max_hold: int = 288, min_rr: float = 1.5) -> list[dict]:
    """One-position simulator: signal at close, next-open entry, stop-first tie."""
    by_index = {}
    for signal in sorted(signals, key=lambda x: (-float(x["planned_rr"]), x["signal_index"])):
        by_index.setdefault(int(signal["signal_index"]), signal)
    cost_rate = 2.0 * (fee_bps + slippage_bps) / 10_000.0
    trades = []
    i = max(0, start)
    end = min(len(candles), end)
    while i < end - 2:
        signal = by_index.get(i)
        if not signal:
            i += 1
            continue
        entry_i = i + 1
        if entry_i + max_hold >= end:
            i += 1
            continue  # do not truncate a trade at a train/validation/test boundary
        side = signal["side"]
        entry = _v(candles[entry_i], "o")
        stop, target = float(signal["stop"]), float(signal["target"])
        risk = entry - stop if side == "LONG" else stop - entry
        reward = target - entry if side == "LONG" else entry - target
        if risk <= 0 or reward <= 0 or reward / risk < float(min_rr):
            i += 1
            continue
        exit_price, exit_i, outcome = _v(candles[min(end - 1, entry_i + max_hold)], "c"), min(
            end - 1, entry_i + max_hold
        ), "TIME"
        for j in range(entry_i, min(end, entry_i + max_hold + 1)):
            bar = candles[j]
            opening = _v(bar, "o")
            stop_hit = _v(bar, "l") <= stop if side == "LONG" else _v(bar, "h") >= stop
            target_hit = _v(bar, "h") >= target if side == "LONG" else _v(bar, "l") <= target
            if stop_hit:
                exit_price = min(opening, stop) if side == "LONG" else max(opening, stop)
                exit_i, outcome = j, "LOSS"
                break
            if target_hit:
                exit_price, exit_i, outcome = target, j, "WIN"
                break
        direction = 1 if side == "LONG" else -1
        gross_return = direction * (exit_price - entry) / entry
        net_return = gross_return - cost_rate
        net_r = (direction * (exit_price - entry) / risk) - (cost_rate * entry / risk)
        stop_distance_pct = risk / entry
        notional_for_100_risk = 100.0 / stop_distance_pct if stop_distance_pct > 0 else 0.0
        trades.append({
            **signal, "entry_i": entry_i, "exit_i": exit_i,
            "entry": entry, "exit": exit_price, "outcome": outcome,
            "gross_return_pct": gross_return * 100,
            "fees_slippage_pct": cost_rate * 100,
            "net_return_pct": net_return * 100,
            "gross_r": direction * (exit_price - entry) / risk,
            "net_r": net_r,
            "gross_pnl_1000": 1000 * gross_return,
            "costs_1000": 1000 * cost_rate,
            "net_pnl_1000": 1000 * net_return,
            "net_pnl_10000": 10000 * net_return,
            "risk_inr_at_1000_notional": 1000 * risk / entry,
            "stop_distance_pct": stop_distance_pct * 100.0,
            "position_notional_for_100_inr_risk": notional_for_100_risk,
            "net_pnl_for_100_inr_risk": notional_for_100_risk * net_return,
        })
        i = exit_i + 1
    return trades


def summarise(trades: list[dict], initial_equity: float = 1000.0) -> dict:
    wins = [t for t in trades if t["net_return_pct"] > 0]
    losses = [t for t in trades if t["net_return_pct"] <= 0]
    gross_profit = sum(t["net_pnl_1000"] for t in wins)
    gross_loss = abs(sum(t["net_pnl_1000"] for t in losses))
    pf = gross_profit / gross_loss if gross_loss else None
    equity = float(initial_equity)
    peak = equity
    max_dd = 0.0
    for trade in trades:
        equity *= max(0.0, 1 + trade["net_return_pct"] / 100.0)
        peak = max(peak, equity)
        if peak:
            max_dd = max(max_dd, (peak - equity) / peak)
    net = sum(t["net_pnl_1000"] for t in trades)
    costs = sum(t["costs_1000"] for t in trades)
    return {
        "trades": len(trades), "wins": len(wins), "losses": len(losses),
        "win_rate_pct": round(100 * len(wins) / len(trades), 2) if trades else 0.0,
        "profit_factor": round(pf, 4) if pf is not None else None,
        "expectancy_r": round(sum(t["net_r"] for t in trades) / len(trades), 4) if trades else None,
        "fixed_1000_gross_pnl_inr": round(sum(t["gross_pnl_1000"] for t in trades), 2),
        "fixed_1000_fees_slippage_inr": round(costs, 2),
        "risk_100_inr_sized_net_pnl_inr": round(sum(t.get("net_pnl_for_100_inr_risk", 0.0) for t in trades), 2),
        "fixed_1000_net_pnl_inr": round(net, 2),
        "fixed_10000_net_pnl_inr": round(10 * net, 2),
        "compounded_1000_start_inr": round(initial_equity, 2),
        "compounded_1000_end_inr": round(equity, 2),
        "compounded_1000_net_pnl_inr": round(equity - initial_equity, 2),
        "compounded_return_pct": round((equity / initial_equity - 1) * 100, 3) if initial_equity else 0,
        "max_drawdown_pct": round(max_dd * 100, 3),
        "return_method": "Fixed ₹1,000/₹10,000 position notionals are additive; ₹1,000 account is fully deployed unlevered per trade and compounds sequentially. Position notional is not capital-at-risk.",
    }




def _select_filter_variant_on_train(results: dict, minimum_trades: int = 30) -> dict:
    """Choose one predeclared filter using TRAIN only; never inspect validation/test."""
    eligible = []
    for name, data in results.items():
        train = data["segments"]["train"]
        pf = train["profit_factor"]
        expectancy = train["expectancy_r"]
        if (train["trades"] >= minimum_trades and pf is not None
                and pf > 1.0 and expectancy is not None and expectancy > 0):
            eligible.append((float(expectancy), float(pf), name))
    if not eligible:
        return {
            "selected_variant": None,
            "reason": "NO_TRAIN_VARIANT_PASSED_MINIMUM_SAMPLE_PF_AND_EXPECTANCY_GATES",
            "minimum_train_trades": minimum_trades,
        }
    expectancy, profit_factor, name = max(eligible)
    return {
        "selected_variant": name,
        "reason": "TRAIN_ONLY_EDGE_GATE_PASSED",
        "minimum_train_trades": minimum_trades,
        "train_expectancy_r": expectancy,
        "train_profit_factor": profit_factor,
    }


def _out_of_sample_edge_gate(metrics: dict | None, minimum_trades: int = 20) -> bool:
    """Conservative holdout gate; a green train result alone is never enough."""
    if not metrics:
        return False
    pf = metrics.get("profit_factor")
    expectancy = metrics.get("expectancy_r")
    drawdown = metrics.get("max_drawdown_pct")
    return (
        int(metrics.get("trades") or 0) >= int(minimum_trades)
        and pf is not None and float(pf) >= 1.05
        and expectancy is not None and float(expectancy) > 0
        and drawdown is not None and float(drawdown) <= 20.0
    )


def build_walk_forward_report(candles: list[dict], signals: list[dict],
                              fee_bps: float = 5.0, slippage_bps: float = 2.0) -> dict:
    """Fixed chronological 60/20/20 split; filters are declared before test."""
    n = len(candles)
    train_end, validation_end = int(n * .60), int(n * .80)
    segments = {
        "train": (0, train_end),
        "validation": (train_end, validation_end),
        "test": (validation_end, n),
    }
    variants = {
        "SMC_BASE": lambda s: True,
        "EMA_1H_25_50": lambda s: s.get("ema_1h_aligned") is True,
        "EMA_4H_AND_1H_25_50": lambda s: s.get("ema25_50_aligned") is True,
        "EMA_4H_1H_STACK_AND_PRICE": lambda s: s.get("ema_stack_and_price_aligned") is True,
        "RVOL_1_0": lambda s: s.get("volume_aligned_1_0") is True,
        "RVOL_1_2": lambda s: s.get("volume_aligned") is True,
        "RVOL_1_5": lambda s: s.get("volume_aligned_1_5") is True,
        "RVOL_2_0": lambda s: s.get("volume_aligned_2_0") is True,
        "TAKER_BUY_PRESSURE": lambda s: s.get("taker_buy_pressure_aligned") is True,
        "LIQUIDITY_SWEEP_AT_POI": lambda s: s.get("recent_liquidity_sweep") is True,
        "EMA_1H_PLUS_RVOL": lambda s: s.get("ema_1h_aligned") is True and s.get("volume_aligned") is True,
        "EMA_4H_1H_PLUS_RVOL": lambda s: s.get("ema25_50_aligned") is True and s.get("volume_aligned") is True,
        "EMA_STACK_PRICE_PLUS_RVOL": lambda s: (
            s.get("ema_stack_and_price_aligned") is True and s.get("volume_aligned") is True
        ),
        "M30_STRUCTURE_ALIGNED": lambda s: s.get("m30_aligned") is True,
        "DAILY_PATH_ALIGNMENT": lambda s: s.get("daily_aligned") is True,
        "TIME_PRICE_MACRO_ALIGNMENT": lambda s: s.get("macro_time_price_aligned") is True,
        "OTE_618_79_OF_ACTIVE_4H_RANGE": lambda s: s.get("ote_4h_range_aligned") is True,
        "EMA_PLUS_VOLUME_PLUS_TIME_PRICE": lambda s: (
            s.get("ema25_50_aligned") is True
            and s.get("volume_aligned") is True
            and s.get("macro_time_price_aligned") is True
        ),
        "EMA_RVOL_TAKER_PRESSURE": lambda s: (
            s.get("ema25_50_aligned") is True
            and s.get("volume_aligned") is True
            and s.get("taker_buy_pressure_aligned") is True
        ),
    }
    results = {}
    for name, predicate in variants.items():
        selected = [s for s in signals if predicate(s)]
        segment_metrics = {}
        for segment, (start, end) in segments.items():
            trades = simulate(candles, selected, start, end, fee_bps, slippage_bps)
            summary = summarise(trades)
            summary["trade_records"] = trades
            segment_metrics[segment] = summary
        results[name] = {
            "candidate_signals": len(selected),
            "segments": segment_metrics,
        }
    fee_sensitivity = {}
    for fee in (2.0, 5.0, 10.0):
        trades = simulate(candles, signals, *segments["test"], fee_bps=fee, slippage_bps=slippage_bps)
        fee_sensitivity[f"{fee:g}_bps_per_side"] = summarise(trades)
    # Select a single filter variant only on TRAIN. Validation and test remain untouched.
    selection = _select_filter_variant_on_train(results, minimum_trades=30)
    selected_variant = selection["selected_variant"]
    selection["validation"] = (
        results[selected_variant]["segments"]["validation"] if selected_variant else None
    )
    selection["test"] = (
        results[selected_variant]["segments"]["test"] if selected_variant else None
    )
    selection["validation_gate_pass"] = _out_of_sample_edge_gate(selection["validation"])
    selection["test_gate_pass"] = _out_of_sample_edge_gate(selection["test"])
    selection["paper_eligible"] = bool(
        selected_variant is not None
        and selection["validation_gate_pass"]
        and selection["test_gate_pass"]
    )
    selection["decision"] = (
        "PAPER_CANDIDATE_ONLY_REQUIRES_MANUAL_REVIEW"
        if selection["paper_eligible"]
        else "NOT_ELIGIBLE_NO_SUFFICIENT_POSITIVE_HOLDOUT_EDGE"
    )
    selection["holdout_gate_minimum_trades"] = 20
    test_start, test_end = segments["test"]
    base_test_trades = simulate(candles, signals, test_start, test_end, fee_bps, slippage_bps)
    hourly_profile = {}
    for hour in range(24):
        hour_trades = [trade for trade in base_test_trades if int(trade.get("utc_hour", -1)) == hour]
        hourly_profile[f"{hour:02d}:00_UTC"] = summarise(hour_trades)
    return {
        "engine": "chartlab_guardeer_lectures_1_11_v2_1",
        "symbol": "BTCUSDT", "timeframe": "5m",
        "candles": n, "start_utc_ms": int(candles[0]["t"]),
        "end_utc_ms": int(candles[-1]["close_t"]),
        "split": {k: {"start_index": v[0], "end_index": v[1]} for k, v in segments.items()},
        "assumptions": {
            "fees_bps_per_side": fee_bps, "slippage_bps_per_side": slippage_bps,
            "fixed_RR_gate": 1.5, "max_holding_bars": 288,
            "first_5m_fvg_retest_window_bars": 72,
            "timeframes": "Monthly/weekly/daily time-price context; 4H bias/dealing range and 4H/1H POI (1H POI midpoint must sit inside active 4H range); 30m structure is a separate ablation; 15m first post-touch MSS; 5m FVG retest; 1H and 4H EMA context",
            "volume_filter": "5m base volume / prior-20-bar mean >= 1.2; Binance taker-buy base volume ratio and signed taker pressure are separate venue-specific research filters, not lecture rules",
            "ema_filter": "completed 1H and 4H EMA25/EMA50 alignment; user-requested extension, not a lecture rule",
            "limitations": [
                "Binance taker-buy volume is a single-venue aggressor proxy; it is not cross-exchange order flow or resting order-book liquidity.",
                "OHLCV volume is not order-book data, participant identity, or true institutional order flow.",
                "The transcripts do not fully define the advanced mitigation/breaker/rejection/reclaim block mechanics; those are not used as standalone signals in v2.",
                "Lecture 7 transcript is truncated after its advanced-OB explanation; only rules visible in the supplied transcript are encoded.",
                "1m execution is unavailable in the fetched dataset; v2 uses 5m execution.",
                "OHLCV model uses candle-level fills and stop-first handling when stop and target are touched in the same bar.",
                "Short trades are linear exposure simulations and are not executable as ordinary spot buys; borrowing/perpetual funding, liquidation and borrow constraints are excluded.",
                "₹100 risk-budget sizing is theoretical from planned stop distance; gap-through stops can lose more than the planned budget.",
            ],
        },
        "signals": len(signals),
        "train_only_filter_selection": selection,
        "strategies": results,
        "test_fee_sensitivity": fee_sensitivity,
        "base_strategy_test_by_utc_hour": hourly_profile,
    }