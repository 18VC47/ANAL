"""Rule-based Guardeer-inspired SMC research engine.

Causality:
- A three-candle pivot is available only after its right candle closes.
- HTF bars are mapped only after the complete UTC period has closed.
- Signals use completed execution candles; fills occur at the next bar open.
- No optimisation or probability claims are embedded in this v1.
"""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from math import isfinite


def _v(c, key):
    value = float(c[key])
    if not isfinite(value):
        raise ValueError(f"Non-finite candle field: {key}")
    return value


def validate_candles(candles):
    if len(candles) < 5:
        raise ValueError("At least five candles are required")
    previous = None
    for c in candles:
        t = int(c["t"])
        o, h, l, close = (_v(c, k) for k in ("o", "h", "l", "c"))
        if not (l <= min(o, close) <= max(o, close) <= h):
            raise ValueError(f"Invalid OHLC range at {t}")
        if previous is not None and t <= previous:
            raise ValueError("Candles must be unique and sorted by open time")
        previous = t
    return True


def atr_series(candles, period=14):
    out = [None] * len(candles)
    if len(candles) < period:
        return out
    tr = []
    for i, c in enumerate(candles):
        if i == 0:
            tr.append(_v(c, "h") - _v(c, "l"))
        else:
            pc = _v(candles[i - 1], "c")
            tr.append(max(_v(c, "h") - _v(c, "l"),
                          abs(_v(c, "h") - pc), abs(_v(c, "l") - pc)))
    value = sum(tr[:period]) / period
    out[period - 1] = value
    for i in range(period, len(tr)):
        value = (value * (period - 1) + tr[i]) / period
        out[i] = value
    return out


def confirmed_swings(candles):
    """Three-candle STH/STL. Pivot at i is known only at close of i+1."""
    highs, lows = [], []
    for i in range(1, len(candles) - 1):
        left, mid, right = candles[i - 1], candles[i], candles[i + 1]
        if _v(mid, "h") > _v(left, "h") and _v(mid, "h") >= _v(right, "h"):
            highs.append({"kind": "STH", "index": i, "confirm_index": i + 1,
                          "price": _v(mid, "h"), "time": int(mid["t"])})
        if _v(mid, "l") < _v(left, "l") and _v(mid, "l") <= _v(right, "l"):
            lows.append({"kind": "STL", "index": i, "confirm_index": i + 1,
                         "price": _v(mid, "l"), "time": int(mid["t"])})
    return highs, lows


def intermediate_swings(short_highs, short_lows):
    """ITH/ITL from three consecutive confirmed short-term pivots."""
    highs, lows = [], []
    for seq, kind, out in ((short_highs, "ITH", highs), (short_lows, "ITL", lows)):
        for j in range(1, len(seq) - 1):
            a, b, c = seq[j - 1], seq[j], seq[j + 1]
            extreme = (b["price"] > a["price"] and b["price"] > c["price"]) if kind == "ITH" else (
                b["price"] < a["price"] and b["price"] < c["price"])
            if extreme:
                out.append({**b, "kind": kind,
                            "confirm_index": max(b["confirm_index"], c["confirm_index"]),
                            "left_swing_index": a["index"], "right_swing_index": c["index"]})
    return highs, lows


def _trend_from_swings(highs, lows):
    if len(highs) < 2 or len(lows) < 2:
        return "NEUTRAL"
    hh = highs[-1]["price"] > highs[-2]["price"]
    hl = lows[-1]["price"] > lows[-2]["price"]
    lh = highs[-1]["price"] < highs[-2]["price"]
    ll = lows[-1]["price"] < lows[-2]["price"]
    if hh and hl:
        return "BULLISH"
    if lh and ll:
        return "BEARISH"
    return "NEUTRAL"


def _classify_structure_break(trend, close, latest_high=None, latest_low=None,
                                protected_high=None, protected_low=None,
                                bar_high=None, bar_low=None, pending_breaks=None):
    """Classify body-close BOS/CHoCH; a rejected wick becomes the next close threshold."""
    pending = pending_breaks if pending_breaks is not None else {}

    def confirmed(reference, kind, side, reference_kind, protected):
        if reference is None:
            return None
        swing_index = int(reference["index"])
        key = (kind, swing_index)
        price = float(reference["price"])
        direction_up = side == "LONG"
        existing = pending.get(key)

        if existing is not None:
            wick_level = float(existing["wick_level"])
            if direction_up:
                current_wick = float(bar_high) if bar_high is not None else float(close)
                has_rejection_wick = current_wick > float(close)
                if has_rejection_wick:
                    existing["wick_level"] = max(wick_level, current_wick)
                    return None
                if close > wick_level:
                    pending.pop(key, None)
                    return {
                        "kind": kind, "side": side, "level": wick_level,
                        "swing_index": swing_index,
                        "reference_kind": reference_kind, "protected": protected,
                        "wick_confirmed": True,
                    }
            else:
                current_wick = float(bar_low) if bar_low is not None else float(close)
                has_rejection_wick = current_wick < float(close)
                if has_rejection_wick:
                    existing["wick_level"] = min(wick_level, current_wick)
                    return None
                if close < wick_level:
                    pending.pop(key, None)
                    return {
                        "kind": kind, "side": side, "level": wick_level,
                        "swing_index": swing_index,
                        "reference_kind": reference_kind, "protected": protected,
                        "wick_confirmed": True,
                    }
            return None

        # A break candle that leaves a wick beyond the swing does not confirm
        # BOS/CHoCH, even when its body closes beyond the old swing price.
        # Confirmation is deferred until a later candle closes beyond the
        # entire wick, as shown in Lecture 3.
        if direction_up:
            wick_level = float(bar_high) if bar_high is not None else float(price)
            has_rejection_wick = wick_level > float(close) and wick_level > price
            if has_rejection_wick:
                pending[key] = {"wick_level": wick_level, "swing_index": swing_index}
                return None
            if close > price:
                return {
                    "kind": kind, "side": side, "level": price,
                    "swing_index": swing_index,
                    "reference_kind": reference_kind, "protected": protected,
                    "wick_confirmed": False,
                }
        else:
            wick_level = float(bar_low) if bar_low is not None else float(price)
            has_rejection_wick = wick_level < float(close) and wick_level < price
            if has_rejection_wick:
                pending[key] = {"wick_level": wick_level, "swing_index": swing_index}
                return None
            if close < price:
                return {
                    "kind": kind, "side": side, "level": price,
                    "swing_index": swing_index,
                    "reference_kind": reference_kind, "protected": protected,
                    "wick_confirmed": False,
                }
        return None

    if trend == "BULLISH":
        event = confirmed(protected_low, "CHOCH_DOWN", "SHORT", "ITL", True)
        if event:
            return event
        event = confirmed(latest_high, "BOS_UP", "LONG", "STH", False)
        if event:
            return event
    elif trend == "BEARISH":
        event = confirmed(protected_high, "CHOCH_UP", "LONG", "ITH", True)
        if event:
            return event
        event = confirmed(latest_low, "BOS_DOWN", "SHORT", "STL", False)
        if event:
            return event
    else:
        # Bootstrap BOS labels while the intermediate hierarchy is forming.
        event = confirmed(latest_high, "BOS_UP", "LONG", "STH", False)
        if event:
            return event
        event = confirmed(latest_low, "BOS_DOWN", "SHORT", "STL", False)
        if event:
            return event
    return None


def map_structure(candles):
    """Causal structure events plus first confirmed counter-swing IDM candidates."""
    highs, lows = confirmed_swings(candles)
    iths, itls = intermediate_swings(highs, lows)
    high_at, low_at = defaultdict(list), defaultdict(list)
    ith_at, itl_at = defaultdict(list), defaultdict(list)
    for p in highs: high_at[p["confirm_index"]].append(dict(p))
    for p in lows: low_at[p["confirm_index"]].append(dict(p))
    for p in iths: ith_at[p["confirm_index"]].append(dict(p))
    for p in itls: itl_at[p["confirm_index"]].append(dict(p))

    active_highs, active_lows = [], []
    events, events_at, snapshots = [], defaultdict(list), []
    used_levels = set()
    latest_ith = latest_itl = None
    awaiting_idm = None
    last_break_direction = None
    pending_breaks = {}

    for i, bar in enumerate(candles):
        active_highs.extend(high_at.get(i, []))
        active_lows.extend(low_at.get(i, []))
        if ith_at.get(i): latest_ith = ith_at[i][-1]
        if itl_at.get(i): latest_itl = itl_at[i][-1]
        trend = _trend_from_swings(active_highs, active_lows)
        close = _v(bar, "c")

        candidate = _classify_structure_break(
            trend, close,
            latest_high=active_highs[-1] if active_highs else None,
            latest_low=active_lows[-1] if active_lows else None,
            protected_high=latest_ith,
            protected_low=latest_itl,
            bar_high=_v(bar, "h"), bar_low=_v(bar, "l"),
            pending_breaks=pending_breaks,
        )
        if candidate:
            event_key = (candidate["kind"], candidate["swing_index"])
            if event_key not in used_levels:
                event = {
                    "kind": candidate["kind"], "index": i, "level": candidate["level"],
                    "swing_index": candidate["swing_index"], "side": candidate["side"],
                    "reference_kind": candidate["reference_kind"],
                    "protected": candidate["protected"],
                }
                events.append(event)
                events_at[i].append(event)
                used_levels.add(event_key)
                awaiting_idm = "LOW" if candidate["side"] == "LONG" else "HIGH"
                last_break_direction = candidate["side"]

        if awaiting_idm == "LOW" and low_at.get(i):
            p = low_at[i][-1]
            event = {"kind": "IDM_LOW", "index": i, "swing_index": p["index"],
                     "level": p["price"], "side": "LONG"}
            events.append(event); events_at[i].append(event); awaiting_idm = None
        elif awaiting_idm == "HIGH" and high_at.get(i):
            p = high_at[i][-1]
            event = {"kind": "IDM_HIGH", "index": i, "swing_index": p["index"],
                     "level": p["price"], "side": "SHORT"}
            events.append(event); events_at[i].append(event); awaiting_idm = None

        snapshots.append({
            "index": i, "trend": trend,
            "swing_high": active_highs[-1] if active_highs else None,
            "swing_low": active_lows[-1] if active_lows else None,
            "ith": latest_ith, "itl": latest_itl,
            "protected_level": (
                latest_itl["price"] if trend == "BULLISH" and latest_itl else
                latest_ith["price"] if trend == "BEARISH" and latest_ith else None),
            "events": list(events_at.get(i, [])),
            "last_break_direction": last_break_direction,
        })
    return {
        "short_highs": highs, "short_lows": lows,
        "intermediate_highs": iths, "intermediate_lows": itls,
        "events": events, "events_at": dict(events_at), "snapshots": snapshots,
    }


def _compress_inside_bars(candles):
    """Inside candles are grouped with their mother candle for FVG counting."""
    units = []
    for i, c in enumerate(candles):
        item = {"o": _v(c, "o"), "h": _v(c, "h"), "l": _v(c, "l"),
                "c": _v(c, "c"), "start_index": i, "end_index": i}
        if units and item["h"] <= units[-1]["h"] and item["l"] >= units[-1]["l"]:
            units[-1]["end_index"] = i
            continue
        units.append(item)
    return units


def detect_fvgs(candles):
    """Bullish: C3 low > C1 high. Bearish: C3 high < C1 low."""
    units, zones = _compress_inside_bars(candles), []
    for i in range(2, len(units)):
        a, c = units[i - 2], units[i]
        if c["l"] > a["h"]:
            zones.append({"kind": "FVG", "side": "LONG", "low": a["h"], "high": c["l"],
                          "created_index": c["end_index"], "first_index": a["start_index"],
                          "third_index": c["end_index"], "mid": (a["h"] + c["l"]) / 2})
        if c["h"] < a["l"]:
            zones.append({"kind": "FVG", "side": "SHORT", "low": c["h"], "high": a["l"],
                          "created_index": c["end_index"], "first_index": a["start_index"],
                          "third_index": c["end_index"], "mid": (c["h"] + a["l"]) / 2})
    return zones


def _overlap(a, b):
    low, high = max(a["low"], b["low"]), min(a["high"], b["high"])
    return (low, high) if low < high else None


def detect_order_blocks_filtered(candles, structure=None, fvg_zones=None, atr_period=14):
    """Displacement-origin OB; AOB candidate retained when FVG confluence is absent."""
    structure = structure or map_structure(candles)
    fvg_zones = fvg_zones if fvg_zones is not None else detect_fvgs(candles)
    fvg_at, atr = defaultdict(list), atr_series(candles, atr_period)
    for z in fvg_zones: fvg_at[z["created_index"]].append(z)
    zones = []
    for event in structure["events"]:
        if event["kind"] not in ("BOS_UP", "BOS_DOWN", "CHOCH_UP", "CHOCH_DOWN"):
            continue
        i = event["index"]
        if i < 2 or atr[i] is None or atr[i] <= 0:
            continue
        bar = candles[i]
        rng = _v(bar, "h") - _v(bar, "l")
        body = abs(_v(bar, "c") - _v(bar, "o"))
        if rng <= 0 or body / rng < 0.55 or rng < atr[i]:
            continue
        side = "LONG" if event["kind"].endswith("_UP") else "SHORT"
        opposing = None
        for j in range(i - 1, max(-1, i - 6), -1):
            opposite = _v(candles[j], "c") < _v(candles[j], "o") if side == "LONG" else (
                _v(candles[j], "c") > _v(candles[j], "o"))
            if opposite:
                opposing = j, candles[j]
                break
        if opposing is None:
            continue
        j, source = opposing
        ob = {"low": _v(source, "l"), "high": _v(source, "h")}
        related = [f for k in range(max(0, i - 3), i + 1) for f in fvg_at.get(k, [])
                   if f["side"] == side and _overlap(ob, f)]
        zones.append({
            "kind": "OB" if related else "AOB", "side": side,
            "low": ob["low"], "high": ob["high"], "mid": (ob["low"] + ob["high"]) / 2,
            "created_index": i, "source_index": j, "structure_event": event["kind"],
            "fvg_confluence": bool(related), "fvg_zones": related,
        })
    return zones


def detect_order_blocks(candles, structure=None, fvg_zones=None, atr_period=14):
    """Source-faithful opposing-candle OB/AOB after a confirmed BOS/CHoCH.

    Unlike the old filtered detector, this does not impose an invented
    5-bar lookback, 0.55 body/range threshold or 1x ATR displacement filter.
    The structural break is the confirmation event. Inside bars are grouped
    with their mother candle; adjacent opposing candles form one block.
    """
    structure = structure or map_structure(candles)
    fvg_zones = fvg_zones if fvg_zones is not None else detect_fvgs(candles)
    units = _compress_inside_bars(candles)
    unit_ends = [int(unit["end_index"]) for unit in units]
    fvg_at = defaultdict(list)
    for zone in fvg_zones:
        fvg_at[int(zone["created_index"])].append(zone)

    zones = []
    seen = set()
    for event in structure["events"]:
        kind = event.get("kind")
        if kind not in ("BOS_UP", "BOS_DOWN", "CHOCH_UP", "CHOCH_DOWN"):
            continue
        event_index = int(event["index"])
        side = "LONG" if kind.endswith("_UP") else "SHORT"

        # Find the latest opposing candle group to the left of the confirmed
        # structure break; the POI becomes actionable only at event_index.
        position = bisect_right(unit_ends, event_index) - 1
        # If the CHoCH candle is an inside bar, it belongs to the existing
        # mother-candle group (Lecture 7); otherwise exclude the event candle
        # itself from the opposing source search.
        if position >= 0 and int(units[position]["start_index"]) == event_index:
            position -= 1
        opposing_position = None
        while position >= 0:
            unit = units[position]
            is_opposing = (
                float(unit["c"]) < float(unit["o"])
                if side == "LONG"
                else float(unit["c"]) > float(unit["o"])
            )
            if is_opposing:
                opposing_position = position
                break
            position -= 1
        if opposing_position is None:
            continue

        group_positions = [opposing_position]
        group_cursor = opposing_position - 1
        while group_cursor >= 0:
            unit = units[group_cursor]
            is_opposing = (
                float(unit["c"]) < float(unit["o"])
                if side == "LONG"
                else float(unit["c"]) > float(unit["o"])
            )
            if not is_opposing:
                break
            group_positions.insert(0, group_cursor)
            group_cursor -= 1

        group = [units[p] for p in group_positions]
        low = min(float(unit["l"]) for unit in group)
        high = max(float(unit["h"]) for unit in group)
        source_start = int(group[0]["start_index"])
        source_end = int(group[-1]["end_index"])
        if high <= low:
            continue

        related = []
        for candle_index in range(source_start, event_index + 1):
            for fvg in fvg_at.get(candle_index, []):
                if fvg["side"] == side and _overlap(
                    {"low": low, "high": high}, fvg
                ):
                    related.append(fvg)

        # Lecture 7 distinguishes an unmitigated FVG/OB wick overlap from an
        # already-filled FVG. Refine entries only while the FVG remains fresh.
        active_related = [
            fvg for fvg in related
            if _zone_fresh_through(candles, fvg, side, event_index - 1)
        ]
        if active_related:
            refined_fvg = max(active_related, key=lambda x: int(x["created_index"]))
            entry_overlap = _overlap({"low": low, "high": high}, refined_fvg)
            entry_low, entry_high = entry_overlap
            fvg_state = "UNMITIGATED_OVERLAP"
        else:
            entry_low, entry_high = low, high
            fvg_state = "MITIGATED_OR_ABSENT" if related else "ABSENT"

        key = (side, event_index, source_start, source_end)
        if key in seen:
            continue
        seen.add(key)
        zones.append({
            "kind": "OB" if related else "AOB",
            "side": side, "low": low, "high": high,
            "block_mid": (low + high) / 2,
            "entry_low": entry_low, "entry_high": entry_high,
            "mid": (entry_low + entry_high) / 2,
            "created_index": event_index,
            "available_index": event_index,
            "source_index": source_start,
            "source_end_index": source_end,
            "source_indices": list(range(source_start, source_end + 1)),
            "structure_event": kind,
            "fvg_confluence": bool(related),
            "fvg_active_overlap": bool(active_related),
            "fvg_state": fvg_state,
            "fvg_zones": related,
            "rule_status": "LAST_OPPOSING_GROUP_BEFORE_CONFIRMED_STRUCTURE_BREAK",
        })
    return zones


def detect_breaker_candidates(candles, order_blocks, liquidity_sweeps=None, max_wait=512):
    """Breaker candidates require the lecture's two-sided sweep sequence before retest."""
    liquidity_sweeps = liquidity_sweeps or []
    sweeps_by_index = defaultdict(list)
    for sweep in liquidity_sweeps:
        sweeps_by_index[int(sweep["index"])].append(sweep)

    results = []
    for ob in order_blocks:
        invalid_index = None
        for i in range(ob["created_index"] + 1, min(len(candles), ob["created_index"] + max_wait + 1)):
            close = _v(candles[i], "c")
            broken = close > ob["high"] if ob["side"] == "SHORT" else close < ob["low"]
            if broken:
                invalid_index = i
                break
        if invalid_index is None:
            continue

        side = "LONG" if ob["side"] == "SHORT" else "SHORT"
        required = ("SSL", "BSL") if side == "LONG" else ("BSL", "SSL")
        sequence = []
        for i in range(ob["created_index"] + 1, invalid_index + 1):
            sequence.extend(x["pool"] for x in sweeps_by_index.get(i, []))
        matched = False
        cursor = 0
        for pool in sequence:
            if pool == required[cursor]:
                cursor += 1
                if cursor == 2:
                    matched = True
                    break
        if not matched:
            continue

        for i in range(invalid_index + 1, min(len(candles), invalid_index + max_wait + 1)):
            c = candles[i]
            touched = _v(c, "l") <= ob["high"] and _v(c, "h") >= ob["low"]
            held = _v(c, "c") > ob["high"] if side == "LONG" else _v(c, "c") < ob["low"]
            if touched and held:
                results.append({
                    "kind": "BREAKER", "side": side, "low": ob["low"], "high": ob["high"],
                    "mid": ob["mid"], "created_index": i, "source_index": ob["source_index"],
                    "invalidated_index": invalid_index, "liquidity_sequence": list(required),
                    "rule_status": "two_sided_liquidity_sequence_confirmed",
                })
                break
    return results


def detect_mitigation_candidates(candles, structure=None, order_blocks=None):
    """Swing-failure continuation candidates, using indexed lookups for long histories."""
    structure = structure or map_structure(candles)
    order_blocks = order_blocks if order_blocks is not None else detect_order_blocks(candles, structure)
    events = structure["events"]
    event_by_kind = {
        "LONG": [e for e in events if e["kind"] in ("BOS_UP", "CHOCH_UP")],
        "SHORT": [e for e in events if e["kind"] in ("BOS_DOWN", "CHOCH_DOWN")],
    }
    event_indices = {side: [e["index"] for e in seq] for side, seq in event_by_kind.items()}
    obs_by_side = {
        side: sorted([o for o in order_blocks if o["side"] == side], key=lambda x: x["created_index"])
        for side in ("LONG", "SHORT")
    }
    ob_indices = {side: [o["created_index"] for o in seq] for side, seq in obs_by_side.items()}
    results = []

    for pivot, side in (
        *((p, "LONG") for p in structure["short_lows"]),
        *((p, "SHORT") for p in structure["short_highs"]),
    ):
        seq = event_by_kind[side]
        pos = bisect_right(event_indices[side], pivot["confirm_index"])
        if pos >= len(seq):
            continue
        event = seq[pos]
        if side == "LONG":
            failed = any(_v(candles[k], "c") < pivot["price"]
                         for k in range(pivot["confirm_index"], event["index"]))
        else:
            failed = any(_v(candles[k], "c") > pivot["price"]
                         for k in range(pivot["confirm_index"], event["index"]))
        if failed:
            continue
        blocks = obs_by_side[side]
        left = bisect_right(ob_indices[side], pivot["confirm_index"])
        right = bisect_right(ob_indices[side], event["index"])
        candidates = blocks[left:right]
        if candidates:
            ob = candidates[-1]
            results.append({
                **ob, "kind": "MITIGATION", "created_index": event["index"],
                "failed_swing_index": pivot["index"], "rule_status": "mechanical_candidate",
            })
    return results


def detect_rejection_blocks(candles, structure=None, wick_body_ratio=1.5,
                            minimum_wicks=2, cluster_bars=10):
    """Wick-based rejection zones; LTF requires repeated wick evidence by default."""
    structure = structure or map_structure(candles)
    atr = atr_series(candles)
    raw = []
    for pivot in structure["short_highs"] + structure["short_lows"]:
        i, c = pivot["index"], candles[pivot["index"]]
        body = max(abs(_v(c, "c") - _v(c, "o")), 1e-12)
        upper = _v(c, "h") - max(_v(c, "o"), _v(c, "c"))
        lower = min(_v(c, "o"), _v(c, "c")) - _v(c, "l")
        if pivot["kind"] == "STH" and upper >= wick_body_ratio * body and (
                atr[i] is None or upper >= 0.15 * atr[i]):
            lo = max(_v(c, "o"), _v(c, "c"))
            raw.append({"side": "SHORT", "low": lo, "high": _v(c, "h"),
                        "index": i, "confirm_index": pivot["confirm_index"],
                        "wick_ratio": upper / body})
        elif pivot["kind"] == "STL" and lower >= wick_body_ratio * body and (
                atr[i] is None or lower >= 0.15 * atr[i]):
            hi = min(_v(c, "o"), _v(c, "c"))
            raw.append({"side": "LONG", "low": _v(c, "l"), "high": hi,
                        "index": i, "confirm_index": pivot["confirm_index"],
                        "wick_ratio": lower / body})

    zones, consumed = [], set()
    raw.sort(key=lambda x: x["index"])
    raw_indices = [x["index"] for x in raw]
    for item in raw:
        if item["index"] in consumed:
            continue
        tolerance = max(0.0015 * ((item["low"] + item["high"]) / 2),
                        0.25 * (atr[item["index"]] or 0))
        left = bisect_right(raw_indices, item["index"] - cluster_bars - 1)
        right = bisect_right(raw_indices, item["index"] + cluster_bars)
        nearby = raw[left:right]
        cluster = [
            x for x in nearby
            if x["side"] == item["side"]
            and abs(((x["low"] + x["high"]) / 2) -
                    ((item["low"] + item["high"]) / 2)) <= tolerance
        ]
        if len(cluster) < minimum_wicks:
            continue
        for x in cluster:
            consumed.add(x["index"])
        low = min(x["low"] for x in cluster)
        high = max(x["high"] for x in cluster)
        created = max(x["confirm_index"] for x in cluster)
        zones.append({
            "kind": "REJECTION", "side": item["side"], "low": low, "high": high,
            "mid": (low + high) / 2, "created_index": created,
            "source_indices": sorted(x["index"] for x in cluster),
            "wick_count": len(cluster),
            "wick_ratio_min": round(min(x["wick_ratio"] for x in cluster), 3),
        })
    return zones


def _period_start(timestamp_ms, timeframe):
    dt = datetime.fromtimestamp(timestamp_ms / 1000, timezone.utc)
    if timeframe == "4h":
        return (timestamp_ms // (4 * 3600 * 1000)) * (4 * 3600 * 1000)
    dt = dt.replace(hour=0, minute=0, second=0, microsecond=0)
    if timeframe == "1d":
        pass
    elif timeframe == "1w":
        dt -= timedelta(days=dt.weekday())
    elif timeframe == "1mo":
        dt = dt.replace(day=1)
    else:
        raise ValueError(f"Unsupported timeframe: {timeframe}")
    return int(dt.timestamp() * 1000)


def aggregate_periods(candles, timeframe, base_minutes=15):
    """Aggregate complete UTC 4H/D/W/M bars; discard partial periods and gaps."""
    base_minutes = int(base_minutes)
    if base_minutes <= 0 or 240 % base_minutes:
        raise ValueError("base_minutes must divide a 4-hour period exactly")
    width = base_minutes * 60 * 1000
    buckets = {}
    for c in candles:
        key = _period_start(int(c["t"]), timeframe)
        b = buckets.get(key)
        if b is None:
            b = {"t": key, "o": _v(c, "o"), "h": _v(c, "h"), "l": _v(c, "l"),
                 "c": _v(c, "c"), "v": float(c.get("v") or 0),
                 "close_t": int(c["close_t"]), "high_t": int(c["t"]), "low_t": int(c["t"]),
                 "_count": 0, "_first_t": int(c["t"])}
            buckets[key] = b
        else:
            if _v(c, "h") > b["h"]:
                b["h"], b["high_t"] = _v(c, "h"), int(c["t"])
            if _v(c, "l") < b["l"]:
                b["l"], b["low_t"] = _v(c, "l"), int(c["t"])
            b["c"], b["close_t"] = _v(c, "c"), int(c["close_t"])
            b["v"] += float(c.get("v") or 0)
        b["_count"] += 1

    out = []
    for key in sorted(buckets):
        b = buckets[key]
        start = datetime.fromtimestamp(key / 1000, timezone.utc)
        if timeframe == "4h":
            expected, end = (4 * 60) // base_minutes, key + 4 * 3600 * 1000
        elif timeframe == "1d":
            expected, end = (24 * 60) // base_minutes, key + 24 * 3600 * 1000
        elif timeframe == "1w":
            expected, end = (7 * 24 * 60) // base_minutes, key + 7 * 24 * 3600 * 1000
        else:
            nxt = start.replace(year=start.year + (start.month == 12),
                                month=1 if start.month == 12 else start.month + 1)
            end = int(nxt.timestamp() * 1000)
            expected = int((end - key) // width)
        if b["_first_t"] == key and b["_count"] == expected and b["close_t"] == end - 1:
            b.pop("_count"); b.pop("_first_t")
            out.append(b)
    return out


def aggregate_intraday(candles, target_minutes, base_minutes=None):
    """Aggregate contiguous UTC-aligned intraday bars (for 15m POIs from 5m data)."""
    if base_minutes is None:
        if len(candles) < 2:
            raise ValueError("At least two candles are required to infer timeframe")
        base_minutes = int(round((int(candles[1]["t"]) - int(candles[0]["t"])) / 60000))
    target_minutes, base_minutes = int(target_minutes), int(base_minutes)
    if base_minutes <= 0 or target_minutes < base_minutes or target_minutes % base_minutes:
        raise ValueError("target_minutes must be an integer multiple of base_minutes")
    ratio = target_minutes // base_minutes
    source_width = base_minutes * 60 * 1000
    target_width = target_minutes * 60 * 1000
    buckets = {}
    for candle in candles:
        key = (int(candle["t"]) // target_width) * target_width
        bucket = buckets.get(key)
        if bucket is None:
            bucket = {
                "t": key, "o": _v(candle, "o"), "h": _v(candle, "h"),
                "l": _v(candle, "l"), "c": _v(candle, "c"),
                "v": float(candle.get("v") or 0), "close_t": int(candle["close_t"]),
                "_count": 1, "_first_t": int(candle["t"]),
                "_last_t": int(candle["t"]),
            }
            buckets[key] = bucket
        else:
            if int(candle["t"]) != bucket["_last_t"] + source_width:
                bucket["_contiguous"] = False
            bucket["h"] = max(bucket["h"], _v(candle, "h"))
            bucket["l"] = min(bucket["l"], _v(candle, "l"))
            bucket["c"] = _v(candle, "c")
            bucket["v"] += float(candle.get("v") or 0)
            bucket["close_t"] = int(candle["close_t"])
            bucket["_count"] += 1
            bucket["_last_t"] = int(candle["t"])

    result = []
    for key, bucket in sorted(buckets.items()):
        complete = (
            bucket["_count"] == ratio
            and bucket.get("_contiguous", True)
            and int(bucket["_first_t"]) == key
            and int(bucket["close_t"]) == key + target_width - 1
        )
        for field in ("_count", "_first_t", "_last_t", "_contiguous"):
            bucket.pop(field, None)
        if complete:
            result.append(bucket)
    return result


def _mapped(source, target):
    times = [int(c["close_t"]) for c in source]
    return [bisect_right(times, int(c["close_t"])) - 1 for c in target]


def _direction(bar):
    return 1 if _v(bar, "c") > _v(bar, "o") else -1 if _v(bar, "c") < _v(bar, "o") else 0


def _price_path_direction(bar):
    if bar.get("high_t") is not None and bar.get("low_t") is not None:
        if int(bar["low_t"]) < int(bar["high_t"]):
            return 1, "OLHC"
        if int(bar["high_t"]) < int(bar["low_t"]):
            return -1, "OHLC"
    return _direction(bar), "BODY"


def _daily_direction(daily, i):
    bar = daily[i]
    if i > 0:
        prev = daily[i - 1]
        if _v(bar, "l") < _v(prev, "l") and _v(bar, "c") > _v(prev, "l"):
            return 1, "PDL_SWEEP_RECLAIM"
        if _v(bar, "h") > _v(prev, "h") and _v(bar, "c") < _v(prev, "h"):
            return -1, "PDH_SWEEP_RECLAIM"
    return _price_path_direction(bar)


def _developing_period_series(candles, timeframe):
    """Causal OHLC/time-path snapshots for the currently forming UTC period.

    Completed-period aggregation is useful for confirmed HTF structure, but
    the Lecture 9 open/high/low/close narrative evolves inside the current
    daily, weekly and monthly candle. This series only uses bars available
    up to each execution candle; it never reads the eventual period close.
    """
    if timeframe not in ("1d", "1w", "1mo"):
        raise ValueError(f"Unsupported developing timeframe: {timeframe}")
    result = []
    current_key = None
    current = None
    previous = None

    for candle in candles:
        key = _period_start(int(candle["t"]), timeframe)
        bar_time = int(candle["t"])
        high_time = int(candle.get("high_t", bar_time))
        low_time = int(candle.get("low_t", bar_time))
        if key != current_key:
            if current is not None:
                previous = dict(current)
            current_key = key
            current = {
                "t": key, "period_start": key,
                "o": _v(candle, "o"), "h": _v(candle, "h"),
                "l": _v(candle, "l"), "c": _v(candle, "c"),
                "v": float(candle.get("v") or 0),
                "close_t": int(candle["close_t"]),
                "high_t": high_time, "low_t": low_time,
            }
        else:
            high = _v(candle, "h")
            low = _v(candle, "l")
            if high > current["h"]:
                current["h"], current["high_t"] = high, high_time
            if low < current["l"]:
                current["l"], current["low_t"] = low, low_time
            current["c"] = _v(candle, "c")
            current["v"] += float(candle.get("v") or 0)
            current["close_t"] = int(candle["close_t"])

        snapshot = dict(current)
        if timeframe == "1d" and previous is not None:
            direction, pattern = _daily_direction([previous, snapshot], 1)
        else:
            direction, pattern = _price_path_direction(snapshot)
        result.append({
            **snapshot,
            "direction": direction,
            "pattern": pattern,
            "previous_high": previous["h"] if previous is not None else None,
            "previous_low": previous["l"] if previous is not None else None,
        })
    return result



def _index_daily_zone_first_touches(daily, zones):
    """Precompute each daily PDA's first post-creation touch once (linear per zone)."""
    indexed = []
    for zone in zones:
        created = int(zone["created_index"])
        low, high = float(zone["low"]), float(zone["high"])
        first_touch = None
        for index in range(created + 1, len(daily)):
            bar = daily[index]
            if _v(bar, "l") <= high and _v(bar, "h") >= low:
                first_touch = index
                break
        indexed.append((zone, first_touch))
    return indexed


def _hierarchical_context_tags(parent_bias, frame_trends, daily_narrative_side):
    """Describe parent/child timeframe alignment without treating frames as equal votes.

    The lecture describes higher-timeframe bias as the parent context. Lower-timeframe
    counter-trend structure is recorded as a possible pullback/liquidity-building phase,
    not as an automatic reversal of the parent direction.
    """
    child_labels = ("1h", "30m", "15m", "5m")
    expected = parent_bias if parent_bias in ("BULLISH", "BEARISH") else None
    opposite = "BEARISH" if expected == "BULLISH" else "BULLISH"
    child_trends = {
        label: frame_trends.get(label)
        for label in child_labels
        if frame_trends.get(label) in ("BULLISH", "BEARISH", "NEUTRAL")
    }
    countertrend = [label for label, trend in child_trends.items() if trend == opposite]
    aligned = [label for label, trend in child_trends.items() if trend == expected]

    h4_trend = frame_trends.get("4h")
    if expected is None:
        parent_aligned = False
        state = "NO_DIRECTIONAL_PARENT"
    elif daily_narrative_side != expected:
        parent_aligned = False
        state = "DAILY_NARRATIVE_CONFLICT"
    elif h4_trend not in (None, "UNAVAILABLE", "NEUTRAL", expected):
        parent_aligned = False
        state = "4H_STRUCTURE_CONFLICT"
    else:
        parent_aligned = True
        if countertrend:
            state = "PARENT_ALIGNED_LTF_COUNTERTREND"
        elif aligned:
            state = "PARENT_ALIGNED_LTF_ALIGNED"
        else:
            state = "PARENT_ALIGNED_LTF_NEUTRAL_OR_UNAVAILABLE"

    signature_order = ("1mo", "1w", "1d", "4h", "1h", "30m", "15m", "5m")
    signature = "|".join(
        f"{label}:{frame_trends[label]}"
        for label in signature_order
        if frame_trends.get(label) in ("BULLISH", "BEARISH", "NEUTRAL")
    )
    return {
        "hierarchy_parent_bias": expected or "NEUTRAL",
        "parent_timeframe_context_aligned": parent_aligned,
        "hierarchical_context_state": state,
        "hierarchy_countertrend_frames": "|".join(countertrend),
        "hierarchy_aligned_frames": "|".join(aligned),
        "hierarchy_lower_frames_available": len(child_trends),
        "timeframe_hierarchy_signature": signature,
    }


def _daily_narrative_destination(daily, daily_index, side, structure, indexed_zones):
    """Nearest known unmitigated daily liquidity/imbalance destination; no nested history scan."""
    close = _v(daily[daily_index], "c")
    candidates = []
    if side == "LONG":
        for pivot in structure.get("short_highs", []):
            if pivot["confirm_index"] <= daily_index and pivot["price"] > close:
                candidates.append((pivot["price"] - close, "SWING_BSL", pivot["price"], None))
    elif side == "SHORT":
        for pivot in structure.get("short_lows", []):
            if pivot["confirm_index"] <= daily_index and pivot["price"] < close:
                candidates.append((close - pivot["price"], "SWING_SSL", pivot["price"], None))
    else:
        return {"kind": None, "level": None, "zone": None}

    for zone, first_touch in indexed_zones:
        created = int(zone["created_index"])
        if created > daily_index or (first_touch is not None and first_touch <= daily_index):
            continue
        # A zone already traded during the current (possibly developing) day
        # is no longer an untouched destination.
        current_bar = daily[daily_index]
        if _v(current_bar, "l") <= float(zone["high"]) and _v(current_bar, "h") >= float(zone["low"]):
            continue
        if side == "LONG":
            if float(zone["low"]) <= close:
                continue
            level = float(zone["low"])
            distance = level - close
        else:
            if float(zone["high"]) >= close:
                continue
            level = float(zone["high"])
            distance = close - level
        candidates.append((distance, str(zone.get("kind", "FVG")), level,
                           [zone["low"], zone["high"]]))

    if not candidates:
        return {"kind": None, "level": None, "zone": None}
    _, kind, level, zone_range = min(candidates, key=lambda item: (item[0], item[1]))
    return {"kind": kind, "level": level, "zone": zone_range}


def build_bias_context(candles, base_minutes=None, execution_structure=None):
    """Lecture 1-11 context: completed HTF bias, nested fractal structure, daily narrative and PD/OTE."""
    if base_minutes is None:
        if len(candles) < 2:
            raise ValueError("At least two candles are required to infer timeframe")
        base_minutes = int(round((int(candles[1]["t"]) - int(candles[0]["t"])) / 60000))

    h4 = aggregate_periods(candles, "4h", base_minutes=base_minutes)
    daily = aggregate_periods(candles, "1d", base_minutes=base_minutes)
    weekly = aggregate_periods(candles, "1w", base_minutes=base_minutes)
    monthly = aggregate_periods(candles, "1mo", base_minutes=base_minutes)
    maps = {name: _mapped(src, candles) for name, src in
            (("h4", h4), ("daily", daily), ("weekly", weekly), ("monthly", monthly))}
    h4_structure = map_structure(h4) if len(h4) >= 5 else None
    daily_structure = map_structure(daily) if len(daily) >= 5 else {
        "short_highs": [], "short_lows": [], "events": [], "snapshots": []
    }
    daily_fvgs = detect_fvgs(daily) if len(daily) >= 5 else []
    daily_obs = detect_order_blocks(daily, daily_structure, daily_fvgs) if len(daily) >= 20 else []
    daily_zone_states = _index_daily_zone_first_touches(daily, daily_fvgs + daily_obs)
    developing = {
        "1d": _developing_period_series(candles, "1d"),
        "1w": _developing_period_series(candles, "1w"),
        "1mo": _developing_period_series(candles, "1mo"),
    }
    daily_narratives = {}
    for daily_index in range(len(daily)):
        daily_direction, daily_reason = _daily_direction(daily, daily_index)
        daily_side = "BULLISH" if daily_direction > 0 else "BEARISH" if daily_direction < 0 else "NEUTRAL"
        daily_narratives[daily_index] = {
            "side": daily_side,
            "reason": daily_reason,
            "destination": _daily_narrative_destination(
                daily, daily_index, daily_side, daily_structure, daily_zone_states
            ),
        }

    fractal_frames = {"4h": h4, "1d": daily, "1w": weekly, "1mo": monthly}
    for minutes, label in ((15, "15m"), (30, "30m"), (60, "1h")):
        if minutes >= base_minutes and minutes % base_minutes == 0:
            fractal_frames[label] = (
                candles if minutes == base_minutes
                else aggregate_intraday(candles, minutes, base_minutes=base_minutes)
            )
    execution_label = f"{base_minutes}m"
    if execution_label in ("5m", "15m"):
        fractal_frames[execution_label] = candles

    # Keep only per-execution-bar trend labels. Retaining full pivot/snapshot
    # objects for every timeframe at once is wasteful on multi-year 5m history.
    fractal_trend_series = {}
    for label, frame in fractal_frames.items():
        if len(frame) < 5:
            continue
        if frame is candles and execution_structure is not None:
            frame_structure = execution_structure
            frame_indices = range(len(candles))
        elif label == "4h" and h4_structure is not None:
            frame_structure = h4_structure
            frame_indices = _mapped(frame, candles)
        elif label == "1d" and daily_structure.get("snapshots"):
            frame_structure = daily_structure
            frame_indices = _mapped(frame, candles)
        else:
            frame_structure = map_structure(frame)
            frame_indices = _mapped(frame, candles)
        snapshots = frame_structure["snapshots"]
        fractal_trend_series[label] = [
            snapshots[index]["trend"] if index >= 0 else None
            for index in frame_indices
        ]
        del frame_structure, snapshots

    weights = {"1d": 2, "4h": 2, "1h": 1, "30m": 1, "15m": 1}
    contexts = []
    for i, c in enumerate(candles):
        di, wi, mi, hi = maps["daily"][i], maps["weekly"][i], maps["monthly"][i], maps["h4"][i]
        if min(di, wi, mi, hi) < 0:
            contexts.append({"bias": "NEUTRAL", "reason": "HTF_WARMUP",
                             "fractal_alignment_score": 0, "fractal_frames_available": 0})
            continue

        # Keep the completed-period reading as a diagnostic, but base active
        # bias on the developing M/W/D candle visible at this exact bar close.
        # This prevents the intraday engine from trading yesterday's daily
        # narrative or last week's/month's candle as if it were current.
        current_day = developing["1d"][i]
        current_week = developing["1w"][i]
        current_month = developing["1mo"][i]
        md, monthly_pattern = int(current_month["direction"]), current_month["pattern"]
        wd, weekly_pattern = int(current_week["direction"]), current_week["pattern"]
        dd, daily_reason = int(current_day["direction"]), current_day["pattern"]
        daily_side = "BULLISH" if dd > 0 else "BEARISH" if dd < 0 else "NEUTRAL"
        score = 2 * md + 2 * wd + dd
        bias = "BULLISH" if score >= 2 else "BEARISH" if score <= -2 else "NEUTRAL"

        completed_monthly_direction, completed_monthly_pattern = _price_path_direction(monthly[mi])
        completed_weekly_direction, completed_weekly_pattern = _price_path_direction(weekly[wi])
        completed_daily_story = daily_narratives[di]
        completed_daily_direction = (
            1 if completed_daily_story["side"] == "BULLISH"
            else -1 if completed_daily_story["side"] == "BEARISH" else 0
        )
        completed_score = (
            2 * completed_monthly_direction
            + 2 * completed_weekly_direction
            + completed_daily_direction
        )
        completed_bias = (
            "BULLISH" if completed_score >= 2
            else "BEARISH" if completed_score <= -2 else "NEUTRAL"
        )

        current_day_is_completed = int(daily[di]["t"]) == int(current_day["period_start"])
        if current_day_is_completed:
            destination = completed_daily_story["destination"]
            range_sample = daily[max(0, di - 19):di + 1]
            previous_day_high = _v(daily[di - 1], "h") if di > 0 else current_day["h"]
            previous_day_low = _v(daily[di - 1], "l") if di > 0 else current_day["l"]
        else:
            # Destination search is precomputed once per completed day. Reuse it
            # only when its direction still matches the developing daily story;
            # otherwise do not carry a stale opposite-side target forward.
            destination = (
                completed_daily_story["destination"]
                if completed_daily_story["side"] == daily_side
                else {"kind": None, "level": None, "zone": None}
            )
            range_sample = daily[max(0, di - 18):di + 1] + [current_day]
            previous_day_high = current_day["previous_high"]
            previous_day_low = current_day["previous_low"]
        range_high = max(_v(x, "h") for x in range_sample)
        range_low = min(_v(x, "l") for x in range_sample)
        eq = (range_high + range_low) / 2
        close = _v(c, "c")
        location = "DISCOUNT" if close < eq else "PREMIUM" if close > eq else "EQUILIBRIUM"
        h4_trend = h4_structure["snapshots"][hi]["trend"] if h4_structure else "NEUTRAL"

        # Retain the complete timeframe hierarchy for context. The weighted score below
        # remains a diagnostic ablation only; it does not let lower frames overrule parents.
        frame_trends = {
            label: trends[i]
            for label, trends in fractal_trend_series.items()
            if trends[i] is not None
        }
        fractal_score = 0
        frame_count = 0
        for label, weight in weights.items():
            trend = frame_trends.get(label)
            if trend is None:
                continue
            frame_count += 1
            fractal_score += weight * (1 if trend == "BULLISH" else -1 if trend == "BEARISH" else 0)

        hierarchy = _hierarchical_context_tags(bias, frame_trends, daily_side)
        dr_width = max(0.0, range_high - range_low)
        long_ote_low = range_high - 0.79 * dr_width
        long_ote_high = range_high - 0.618 * dr_width
        short_ote_low = range_low + 0.618 * dr_width
        short_ote_high = range_low + 0.79 * dr_width

        contexts.append({
            "bias": bias, "score": score, "bias_basis": "DEVELOPING_MONTHLY_WEEKLY_DAILY_OHLC",
            "monthly_direction": md, "weekly_direction": wd,
            "daily_direction": dd, "daily_reason": daily_reason,
            "completed_period_bias": completed_bias,
            "completed_period_score": completed_score,
            "completed_monthly_direction": completed_monthly_direction,
            "completed_weekly_direction": completed_weekly_direction,
            "completed_daily_direction": completed_daily_direction,
            "completed_monthly_pattern": completed_monthly_pattern,
            "completed_weekly_pattern": completed_weekly_pattern,
            "daily_narrative_side": daily_side,
            "daily_narrative_destination_type": destination["kind"],
            "daily_narrative_destination_level": destination["level"],
            "daily_narrative_destination_zone": destination["zone"],
            "monthly_open": _v(current_month, "o"), "weekly_open": _v(current_week, "o"),
            "daily_open": _v(current_day, "o"), "monthly_pattern": monthly_pattern,
            "weekly_pattern": weekly_pattern,
            "pdh": previous_day_high, "pdl": previous_day_low,
            "dealing_range_high": range_high,
            "dealing_range_low": range_low, "equilibrium": eq,
            "premium_discount": location, "h4_structure": h4_trend,
            "fractal_trend_1mo": frame_trends.get("1mo", "UNAVAILABLE"),
            "fractal_trend_1w": frame_trends.get("1w", "UNAVAILABLE"),
            "fractal_trend_1d": frame_trends.get("1d", "UNAVAILABLE"),
            "fractal_trend_4h": frame_trends.get("4h", "UNAVAILABLE"),
            "fractal_trend_1h": frame_trends.get("1h", "UNAVAILABLE"),
            "fractal_trend_30m": frame_trends.get("30m", "UNAVAILABLE"),
            "fractal_trend_15m": frame_trends.get("15m", "UNAVAILABLE"),
            "fractal_trend_5m": frame_trends.get("5m", "UNAVAILABLE"),
            "fractal_trend_signature": "|".join(
                f"{label}:{frame_trends[label]}"
                for label in ("1d", "4h", "1h", "30m", "15m") if label in frame_trends
            ),
            "fractal_alignment_score": fractal_score,
            "fractal_frames_available": frame_count,
            "fractal_aligned_long": frame_count >= 2 and fractal_score >= 2,
            "fractal_aligned_short": frame_count >= 2 and fractal_score <= -2,
            **hierarchy,
            "long_ote_proxy_low": long_ote_low, "long_ote_proxy_high": long_ote_high,
            "short_ote_proxy_low": short_ote_low, "short_ote_proxy_high": short_ote_high,
            "ote_proxy_aligned_long": long_ote_low <= close <= long_ote_high,
            "ote_proxy_aligned_short": short_ote_low <= close <= short_ote_high,
            "ote_proxy_source": "20_COMPLETED_DAY_RANGE_NOT_IMPULSE_LEG",
        })

    return {
        "contexts": contexts,
        "timeframes": {
            "4h": h4, "1d": daily, "1w": weekly, "1mo": monthly,
            **{k: v for k, v in fractal_frames.items() if k not in ("4h", "1d", "1w", "1mo")},
        },
    }
def detect_equal_liquidity_pools(candles, structure, tolerance_bps=5.0, max_separation=256):
    """Detect confirmed EQH/EQL pairs from two independently confirmed swings."""
    tolerance_bps = float(tolerance_bps)
    if tolerance_bps <= 0:
        raise ValueError("tolerance_bps must be positive")
    pools = []
    for kind, pivots, source in (
        ("EQH", structure["short_highs"], "EQUAL_HIGH"),
        ("EQL", structure["short_lows"], "EQUAL_LOW"),
    ):
        ordered = sorted(pivots, key=lambda p: p["index"])
        seen = set()
        for left_pos, left in enumerate(ordered):
            # Index range avoids allocating a long tail slice for every pivot.
            last_pos = min(len(ordered), left_pos + 1 + max_separation)
            for right_pos in range(left_pos + 1, last_pos):
                right = ordered[right_pos]
                if right["index"] - left["index"] > max_separation:
                    break
                mean_price = (float(left["price"]) + float(right["price"])) / 2
                if abs(float(left["price"]) - float(right["price"])) > mean_price * tolerance_bps / 10000.0:
                    continue
                pair = (int(left["index"]), int(right["index"]))
                if pair in seen:
                    continue
                seen.add(pair)
                confirmed = max(int(left["confirm_index"]), int(right["confirm_index"]))
                pools.append({"kind": kind, "source": source, "pool": "BSL" if kind == "EQH" else "SSL",
                              "level": mean_price, "price": mean_price, "pivot_indices": list(pair),
                              "confirm_index": confirmed, "created_index": confirmed})
    return sorted(pools, key=lambda p: (p["confirm_index"], p["kind"], p["level"]))


def _first_swing_break_after_pivot(candles, pivot, side, start_index, end_index,
                                  invalidation_zone=None):
    """First causal body-close break of a swing, including the full wick rule."""
    pivot_price = float(pivot["price"])
    pending_wick = None
    start = max(0, int(start_index))
    end = min(len(candles) - 1, int(end_index))
    for index in range(start, end + 1):
        bar = candles[index]
        close, high, low = _v(bar, "c"), _v(bar, "h"), _v(bar, "l")
        if invalidation_zone is not None:
            zone_low, zone_high = float(invalidation_zone["low"]), float(invalidation_zone["high"])
            invalid = close < zone_low if side == "LONG" else close > zone_high
            if invalid:
                return None, "parent_poi_invalidated"

        if side == "LONG":
            if pending_wick is not None:
                if high > close:
                    pending_wick = max(pending_wick, high)
                    continue
                if close > pending_wick:
                    return {"index": index, "level": pending_wick, "wick_confirmed": True}, None
                continue
            if high > pivot_price and high > close:
                pending_wick = high
                continue
            if close > pivot_price:
                return {"index": index, "level": pivot_price, "wick_confirmed": False}, None
        else:
            if pending_wick is not None:
                if low < close:
                    pending_wick = min(pending_wick, low)
                    continue
                if close < pending_wick:
                    return {"index": index, "level": pending_wick, "wick_confirmed": True}, None
                continue
            if low < pivot_price and low < close:
                pending_wick = low
                continue
            if close < pivot_price:
                return {"index": index, "level": pivot_price, "wick_confirmed": False}, None

    return None, "first_swing_not_body_closed_beyond_level"


def _first_external_sweep_choch(candles, structure, sweep, max_wait=32):
    """Lecture-5 exception: external liquidity sweep then break of first post-sweep LTF swing."""
    if sweep.get("source") not in ("PDH", "PDL", "ITH", "ITL", "EQUAL_HIGH", "EQUAL_LOW"):
        return None
    side = sweep["side"]
    # confirmed_swings returns pivots in chronological order. Use binary
    # search rather than sorting/scanning the entire pivot list for each sweep.
    pivots = structure["short_highs"] if side == "LONG" else structure["short_lows"]
    sweep_index = int(sweep["index"])
    pivot_pos = bisect_right(pivots, sweep_index, key=lambda p: int(p["index"]))
    if pivot_pos >= len(pivots):
        return None
    first = pivots[pivot_pos]
    if int(first["confirm_index"]) <= sweep_index or int(first["confirm_index"]) > sweep_index + max_wait:
        return None
    pending_wick = None
    for i in range(int(first["confirm_index"]) + 1, min(len(candles), int(sweep["index"]) + max_wait + 1)):
        bar = candles[i]
        close, high, low = _v(bar, "c"), _v(bar, "h"), _v(bar, "l")
        if side == "LONG":
            if pending_wick is not None:
                if high > close:
                    pending_wick = max(pending_wick, high)
                    continue
                if close > pending_wick:
                    return {
                        "kind": "EXTERNAL_CHOCH_UP", "index": i,
                        "level": pending_wick, "swing_index": int(first["index"]),
                        "reference_kind": first["kind"], "protected": False,
                        "wick_confirmed": True,
                    }
                continue
            if high > float(first["price"]) and high > close:
                pending_wick = high
                continue
            if close > float(first["price"]):
                return {
                    "kind": "EXTERNAL_CHOCH_UP", "index": i,
                    "level": float(first["price"]), "swing_index": int(first["index"]),
                    "reference_kind": first["kind"], "protected": False,
                    "wick_confirmed": False,
                }
        else:
            if pending_wick is not None:
                if low < close:
                    pending_wick = min(pending_wick, low)
                    continue
                if close < pending_wick:
                    return {
                        "kind": "EXTERNAL_CHOCH_DOWN", "index": i,
                        "level": pending_wick, "swing_index": int(first["index"]),
                        "reference_kind": first["kind"], "protected": False,
                        "wick_confirmed": True,
                    }
                continue
            if low < float(first["price"]) and low < close:
                pending_wick = low
                continue
            if close < float(first["price"]):
                return {
                    "kind": "EXTERNAL_CHOCH_DOWN", "index": i,
                    "level": float(first["price"]), "swing_index": int(first["index"]),
                    "reference_kind": first["kind"], "protected": False,
                    "wick_confirmed": False,
                }
    return None

def _external_sweep_poi_block(candles, sweep, mss, fvgs):
    """Lecture-5/7 POI after external sweep and first-swing CHoCH.

    Build a local, causal candle window from the liquidity sweep through the
    MSS close, then reuse the shared opposing-candle/inside-bar/OB-FVG detector.
    No arbitrary 8-candle lookback is imposed.
    """
    start = int(sweep["index"])
    end = int(mss["index"])
    if start < 0 or end <= start or end >= len(candles):
        return None

    window = candles[start:end + 1]
    event_kind = "CHOCH_UP" if sweep["side"] == "LONG" else "CHOCH_DOWN"
    event = {
        "kind": event_kind, "index": len(window) - 1,
        "side": sweep["side"], "level": float(mss["level"]),
        "swing_index": int(mss["swing_index"]), "protected": False,
    }
    window_fvgs = []
    for fvg in fvgs:
        created = int(fvg["created_index"])
        if start <= created <= end and fvg["side"] == sweep["side"]:
            adjusted = dict(fvg)
            adjusted["created_index"] = created - start
            for key in ("first_index", "third_index"):
                if adjusted.get(key) is not None:
                    adjusted[key] = int(adjusted[key]) - start
            window_fvgs.append(adjusted)

    blocks = detect_order_blocks(window, {"events": [event]}, window_fvgs)
    if not blocks:
        return None
    block = max(blocks, key=lambda x: int(x.get("source_index", -1)))

    def absolute_fvg(fvg):
        adjusted = dict(fvg)
        adjusted["created_index"] = int(adjusted["created_index"]) + start
        for key in ("first_index", "third_index"):
            if adjusted.get(key) is not None:
                adjusted[key] = int(adjusted[key]) + start
        return adjusted

    result = dict(block)
    result["created_index"] = end
    result["available_index"] = end
    result["source_index"] = int(block["source_index"]) + start
    result["source_end_index"] = int(block.get("source_end_index", block["source_index"])) + start
    result["source_start_index"] = result["source_index"]
    result["source_indices"] = [
        int(index) + start for index in block.get(
            "source_indices", range(block["source_index"], block.get("source_end_index", block["source_index"]) + 1)
        )
    ]
    result["fvg_zones"] = [absolute_fvg(fvg) for fvg in block.get("fvg_zones", [])]
    result["liquidity_source"] = sweep["source"]
    result["liquidity_level"] = float(sweep["level"])
    result["external_sweep_index"] = start
    result["mss_index"] = end
    result["mss_swing_index"] = int(mss["swing_index"])
    result["rule_status"] = "EXTERNAL_SWEEP_FIRST_SWING_CHOCH_SOURCE_FAITHFUL_POI"
    return result


def detect_liquidity_sweeps(candles, structure, bias_context, include_countertrend=False):
    """Wick-through + close-back sweeps of PDH/PDL, swing and EQH/EQL pools."""
    events = []
    high_at, low_at, ith_at, itl_at, equal_at = (
        defaultdict(list), defaultdict(list), defaultdict(list),
        defaultdict(list), defaultdict(list)
    )
    for p in structure["short_highs"]:
        high_at[p["confirm_index"]].append(p)
    for p in structure["short_lows"]:
        low_at[p["confirm_index"]].append(p)
    for p in structure.get("intermediate_highs", []):
        ith_at[p["confirm_index"]].append(p)
    for p in structure.get("intermediate_lows", []):
        itl_at[p["confirm_index"]].append(p)
    equal_pools = detect_equal_liquidity_pools(candles, structure)
    for pool in equal_pools: equal_at[pool["confirm_index"]].append(pool)
    known_highs, known_lows, known_ith, known_itl, known_equal = [], [], [], [], []
    for i, c in enumerate(candles):
        known_highs.extend(high_at.get(i, []))
        known_lows.extend(low_at.get(i, []))
        known_ith.extend(ith_at.get(i, []))
        known_itl.extend(itl_at.get(i, []))
        known_equal.extend(equal_at.get(i, []))
        ctx = bias_context["contexts"][i]
        if ctx.get("bias") == "NEUTRAL":
            continue
        candidates = []
        if ctx.get("pdh") is not None and _v(c, "h") > ctx["pdh"] and _v(c, "c") < ctx["pdh"]:
            candidates.append(("BSL", ctx["pdh"], "PDH", None, []))
        if ctx.get("pdl") is not None and _v(c, "l") < ctx["pdl"] and _v(c, "c") > ctx["pdl"]:
            candidates.append(("SSL", ctx["pdl"], "PDL", None, []))
        for p in reversed(known_highs[-12:]):
            if p["confirm_index"] < i and _v(c, "h") > p["price"] and _v(c, "c") < p["price"]:
                candidates.append(("BSL", p["price"], "SWING_HIGH", p["index"], [p["index"]]))
                break
        for p in reversed(known_lows[-12:]):
            if p["confirm_index"] < i and _v(c, "l") < p["price"] and _v(c, "c") > p["price"]:
                candidates.append(("SSL", p["price"], "SWING_LOW", p["index"], [p["index"]]))
                break
        # Intermediate-term highs/lows are the larger external swing pools;
        # short-term swings remain available as internal liquidity.
        for p in reversed(known_ith[-12:]):
            if p["confirm_index"] < i and _v(c, "h") > p["price"] and _v(c, "c") < p["price"]:
                candidates.append(("BSL", p["price"], "ITH", p["index"], [p["index"]]))
                break
        for p in reversed(known_itl[-12:]):
            if p["confirm_index"] < i and _v(c, "l") < p["price"] and _v(c, "c") > p["price"]:
                candidates.append(("SSL", p["price"], "ITL", p["index"], [p["index"]]))
                break
        for pool in reversed(known_equal[-24:]):
            if pool["confirm_index"] >= i:
                continue
            if pool["kind"] == "EQH" and _v(c, "h") > pool["level"] and _v(c, "c") < pool["level"]:
                candidates.append(("BSL", pool["level"], pool["source"], None, pool["pivot_indices"]))
                break
            if pool["kind"] == "EQL" and _v(c, "l") < pool["level"] and _v(c, "c") > pool["level"]:
                candidates.append(("SSL", pool["level"], pool["source"], None, pool["pivot_indices"]))
                break
        for pool, level, source, swing_index, pivot_indices in candidates:
            side = "LONG" if pool == "SSL" else "SHORT"
            aligned = (side == "LONG" and ctx["bias"] == "BULLISH") or (side == "SHORT" and ctx["bias"] == "BEARISH")
            external = source in ("PDH", "PDL", "ITH", "ITL", "EQUAL_HIGH", "EQUAL_LOW")
            if aligned or (include_countertrend and external):
                events.append({
                    "index": i, "side": side, "pool": pool, "level": level,
                    "source": source, "swing_index": swing_index,
                    "pivot_indices": pivot_indices, "external": external,
                    "aligned": aligned, "countertrend": not aligned,
                    "macro_bias": ctx.get("bias"),
                    "extreme": _v(c, "l") if side == "LONG" else _v(c, "h"),
                })
    return events


def _metrics(trades):
    """Report additive fixed-notional P&L; do not compound per-trade notional returns."""
    wins = [t for t in trades if t["net_r"] > 0]
    losses = [t for t in trades if t["net_r"] <= 0]
    win_sum = sum(t["net_r"] for t in wins)
    loss_sum = abs(sum(t["net_r"] for t in losses))
    fixed_1000_gross = sum(t.get("fixed_1000_inr", {}).get("gross_pnl_inr", 0.0) for t in trades)
    fixed_1000_fees = sum(t.get("fixed_1000_inr", {}).get("fees_slippage_inr", 0.0) for t in trades)
    fixed_1000_net = sum(t.get("fixed_1000_inr", {}).get("net_pnl_inr", 0.0) for t in trades)
    fixed_net = sum(t["fixed_10000_inr"]["net_pnl_inr"] for t in trades)
    risk_model_net = sum(t["risk_100_inr_model"]["net_pnl_inr"] for t in trades)
    equity = peak = 10000.0
    max_dd = 0.0
    for trade in trades:
        equity += trade["fixed_10000_inr"]["net_pnl_inr"]
        peak = max(peak, equity)
        if peak > 0:
            max_dd = max(max_dd, (peak - equity) / peak)
    pf = round(win_sum / loss_sum, 3) if loss_sum > 0 else None
    return {
        "trades": len(trades), "wins": len(wins), "losses": len(losses),
        "win_rate_pct": round(100 * len(wins) / len(trades), 2) if trades else 0.0,
        "profit_factor": pf,
        "profit_factor_status": "DEFINED" if loss_sum > 0 else (
            "NO_TRADES" if not trades else "NO_LOSSES_IN_SAMPLE"),
        "expectancy_r": round(sum(t["net_r"] for t in trades) / len(trades), 4) if trades else 0.0,
        "total_net_r": round(sum(t["net_r"] for t in trades), 3),
        "fixed_1000_inr_gross_pnl": round(fixed_1000_gross, 2),
        "fixed_1000_inr_fees_slippage": round(fixed_1000_fees, 2),
        "fixed_1000_inr_net_pnl": round(fixed_1000_net, 2),
        "fixed_10000_inr_net_pnl": round(fixed_net, 2),
        "risk_100_inr_model_net_pnl": round(risk_model_net, 2),
        "net_return_pct": round(fixed_net / 10000.0 * 100, 2),
        "max_drawdown_pct": round(max_dd * 100, 2),
        "return_method": "additive fixed ₹1,000 and ₹10,000 position notionals per trade; no compounding; position notional is not capital-at-risk",
    }



def detect_bprs(fvg_zones):
    """Balance Price Range candidates from overlapping opposing FVGs."""
    bullish = [z for z in fvg_zones if z["side"] == "LONG"]
    bearish = [z for z in fvg_zones if z["side"] == "SHORT"]
    results = []
    bearish.sort(key=lambda z: z["created_index"])
    bearish_indices = [z["created_index"] for z in bearish]
    for up in bullish:
        left = bisect_right(bearish_indices, up["created_index"] - 97)
        right = bisect_right(bearish_indices, up["created_index"] + 96)
        for down in bearish[left:right]:
            overlap = _overlap(up, down)
            if overlap:
                results.append({
                    "kind": "BPR", "side": "BOTH", "low": overlap[0], "high": overlap[1],
                    "mid": sum(overlap) / 2,
                    "created_index": max(up["created_index"], down["created_index"]),
                    "bullish_fvg_index": up["created_index"],
                    "bearish_fvg_index": down["created_index"],
                })
    return results


def _pd_location_aligned(context, side):
    location = context.get("premium_discount")
    return location == ("DISCOUNT" if side == "LONG" else "PREMIUM")


def _zone_confluences(zone, bprs, existing=None, available_at=None):
    """Return only confluences knowable by the supplied bar index."""
    tags = list(existing or [])
    for bpr in bprs:
        if available_at is not None and bpr["created_index"] > available_at:
            continue
        if _overlap(zone, bpr):
            tags.append("BPR")
            break
    return sorted(set(tags))


def _fenwick_prefix(tree, count):
    total = 0
    while count > 0:
        total += tree[count]
        count -= count & -count
    return total


def _fenwick_add(tree, position, amount=1):
    index = position + 1
    while index < len(tree):
        tree[index] += amount
        index += index & -index


def _fenwick_kth(tree, order):
    """Zero-based position of the order-th active item (order is 1-based)."""
    size = len(tree) - 1
    index = 0
    step = 1 << (size.bit_length() - 1) if size else 0
    while step:
        candidate = index + step
        if candidate <= size and tree[candidate] < order:
            index = candidate
            order -= tree[candidate]
        step >>= 1
    return index


def _nearest_confirmed_price_by_bar(candles, pivots, direction):
    """Exact nearest active pivot-price lookup for every bar in O(n log n)."""
    prices = sorted({float(p["price"]) for p in pivots})
    if not prices:
        return [None] * len(candles)
    price_index = {price: i for i, price in enumerate(prices)}
    by_confirmation = defaultdict(list)
    for pivot in pivots:
        by_confirmation[int(pivot["confirm_index"])].append(
            price_index[float(pivot["price"])]
        )
    tree = [0] * (len(prices) + 1)
    results = [None] * len(candles)
    total = 0
    for i, candle in enumerate(candles):
        # Strictly earlier confirmation matches the engine's existing target rule.
        for position in by_confirmation.get(i - 1, []):
            _fenwick_add(tree, position)
            total += 1
        if not total:
            continue
        entry = _v(candle, "c")
        if direction == "ABOVE":
            start = bisect_right(prices, entry)
            before = _fenwick_prefix(tree, start)
            if before < total:
                results[i] = prices[_fenwick_kth(tree, before + 1)]
        else:
            before = _fenwick_prefix(tree, bisect_left(prices, entry))
            if before:
                results[i] = prices[_fenwick_kth(tree, before)]
    return results


def _prepare_nearest_liquidity_targets(candles, structure):
    """Pre-index nearest confirmed swing liquidity without future pivots."""
    structure["_nearest_high_target"] = _nearest_confirmed_price_by_bar(
        candles, structure["short_highs"], "ABOVE"
    )
    structure["_nearest_low_target"] = _nearest_confirmed_price_by_bar(
        candles, structure["short_lows"], "BELOW"
    )
    return structure


def _nearest_internal_liquidity_target(candles, structure, context, index, side, entry,
                                        zones=None):
    """Countertrend target: nearest internal swing or fresh internal POI only.

    Excludes PDH/PDL, equal external pools and dealing-range extremes, so an
    against-bias scalp cannot accidentally target the full opposing daily
    external liquidity level.
    """
    candidates = []
    if side == "LONG":
        for pivot in structure["short_highs"]:
            if int(pivot["confirm_index"]) < int(index) and float(pivot["price"]) > float(entry):
                candidates.append((float(pivot["price"]) - float(entry), float(pivot["price"]), "INTERNAL_SWING_HIGH"))
        target_side = "SHORT"
        for zone in zones or []:
            if (zone.get("side") == target_side
                    and int(zone.get("created_index", index)) < int(index)
                    and float(zone["low"]) > float(entry)
                    and _zone_fresh_through(candles, zone, target_side, index - 1)):
                level = float(zone["low"])
                candidates.append((level - float(entry), level, "INTERNAL_OPPOSING_POI"))
    else:
        for pivot in structure["short_lows"]:
            if int(pivot["confirm_index"]) < int(index) and float(pivot["price"]) < float(entry):
                candidates.append((float(entry) - float(pivot["price"]), float(pivot["price"]), "INTERNAL_SWING_LOW"))
        target_side = "LONG"
        for zone in zones or []:
            if (zone.get("side") == target_side
                    and int(zone.get("created_index", index)) < int(index)
                    and float(zone["high"]) < float(entry)
                    and _zone_fresh_through(candles, zone, target_side, index - 1)):
                level = float(zone["high"])
                candidates.append((float(entry) - level, level, "INTERNAL_OPPOSING_POI"))
    if not candidates:
        return None, None
    _, target, source = min(candidates, key=lambda item: (item[0], item[2]))
    return target, source


def _nearest_liquidity_target(candles, structure, context, index, side, entry):
    candidates = []
    if side == "LONG":
        candidates.extend(x for x in (
            context.get("pdh"), context.get("dealing_range_high"),
            context.get("daily_narrative_destination_level"),
        ) if x is not None and x > entry)
        indexed = structure.get("_nearest_high_target")
        close_entry = _v(candles[index], "c") if 0 <= index < len(candles) else None
        if (indexed is not None and 0 <= index < len(indexed)
                and close_entry is not None and abs(entry - close_entry) <= 1e-10):
            pivot_target = indexed[index]
        else:
            known = [p["price"] for p in structure["short_highs"]
                     if p["confirm_index"] < index and p["price"] > entry]
            pivot_target = min(known) if known else None
        if pivot_target is not None:
            candidates.append(pivot_target)
        return min(candidates) if candidates else None
    candidates.extend(x for x in (
        context.get("pdl"), context.get("dealing_range_low"),
        context.get("daily_narrative_destination_level"),
    ) if x is not None and x < entry)
    indexed = structure.get("_nearest_low_target")
    close_entry = _v(candles[index], "c") if 0 <= index < len(candles) else None
    if (indexed is not None and 0 <= index < len(indexed)
            and close_entry is not None and abs(entry - close_entry) <= 1e-10):
        pivot_target = indexed[index]
    else:
        known = [p["price"] for p in structure["short_lows"]
                 if p["confirm_index"] < index and p["price"] < entry]
        pivot_target = max(known) if known else None
    if pivot_target is not None:
        candidates.append(pivot_target)
    return max(candidates) if candidates else None


def _nearest_parent_liquidity_target(
    candles, index, side, entry, context,
    h1, h1_structure, h1_zones,
    h4, h4_structure, h4_zones,
):
    """Target the nearest confirmed 1H/4H swing or fresh opposing HTF POI.

    Execution-time mapping is causal: only fully closed 1H/4H bars and pivots
    confirmed before the 5m entry decision can contribute. The 5m local pivot
    target is deliberately not used as the primary target.
    """
    if not 0 <= int(index) < len(candles):
        return None, None
    decision_time = int(candles[index]["close_t"])
    h1_idx = bisect_right([int(x["close_t"]) for x in h1], decision_time) - 1
    h4_idx = bisect_right([int(x["close_t"]) for x in h4], decision_time) - 1
    candidates = []

    def add(level, source):
        if level is None:
            return
        level = float(level)
        if side == "LONG" and level > float(entry):
            candidates.append((level - float(entry), level, source))
        elif side == "SHORT" and level < float(entry):
            candidates.append((float(entry) - level, level, source))

    if side == "LONG":
        if h1_idx >= 0:
            for pivot in h1_structure.get("short_highs", []):
                if int(pivot["confirm_index"]) <= h1_idx:
                    add(pivot["price"], "1H_BSL")
        if h4_idx >= 0:
            for pivot in h4_structure.get("short_highs", []):
                if int(pivot["confirm_index"]) <= h4_idx:
                    add(pivot["price"], "4H_BSL")
        for zone in h1_zones:
            if (zone.get("side") == "SHORT"
                    and int(zone["created_index"]) <= h1_idx
                    and float(zone["low"]) > float(entry)
                    and _zone_fresh_through(h1, zone, "SHORT", h1_idx)):
                add(zone["low"], "1H_OPPOSING_POI")
        for zone in h4_zones:
            if (zone.get("side") == "SHORT"
                    and int(zone["created_index"]) <= h4_idx
                    and float(zone["low"]) > float(entry)
                    and _zone_fresh_through(h4, zone, "SHORT", h4_idx)):
                add(zone["low"], "4H_OPPOSING_POI")
    else:
        if h1_idx >= 0:
            for pivot in h1_structure.get("short_lows", []):
                if int(pivot["confirm_index"]) <= h1_idx:
                    add(pivot["price"], "1H_SSL")
        if h4_idx >= 0:
            for pivot in h4_structure.get("short_lows", []):
                if int(pivot["confirm_index"]) <= h4_idx:
                    add(pivot["price"], "4H_SSL")
        for zone in h1_zones:
            if (zone.get("side") == "LONG"
                    and int(zone["created_index"]) <= h1_idx
                    and float(zone["high"]) < float(entry)
                    and _zone_fresh_through(h1, zone, "LONG", h1_idx)):
                add(zone["high"], "1H_OPPOSING_POI")
        for zone in h4_zones:
            if (zone.get("side") == "LONG"
                    and int(zone["created_index"]) <= h4_idx
                    and float(zone["high"]) < float(entry)
                    and _zone_fresh_through(h4, zone, "LONG", h4_idx)):
                add(zone["high"], "4H_OPPOSING_POI")

    add(context.get("daily_narrative_destination_level"), "DAILY_NARRATIVE")
    if candidates:
        _, level, source = min(candidates, key=lambda item: (item[0], item[2]))
        return level, source
    return None, None




def _signal_context_tags(context, side):
    """Compact, auditable Lecture 10/11 context tags attached to every signal."""
    is_long = side == "LONG"
    expected = "BULLISH" if is_long else "BEARISH"
    parent_aligned = context.get("parent_timeframe_context_aligned", False)
    return {
        "daily_narrative_side": context.get("daily_narrative_side"),
        "daily_narrative_reason": context.get("daily_reason"),
        "narrative_aligned": context.get("daily_narrative_side") == expected,
        "narrative_destination_type": context.get("daily_narrative_destination_type"),
        "narrative_destination_level": context.get("daily_narrative_destination_level"),
        "fractal_alignment_score": context.get("fractal_alignment_score", 0),
        "fractal_frames_available": context.get("fractal_frames_available", 0),
        "fractal_trend_signature": context.get("fractal_trend_signature", ""),
        "fractal_aligned": context.get(
            "fractal_aligned_long" if is_long else "fractal_aligned_short", False
        ),
        "parent_timeframe_context_aligned": parent_aligned and context.get("bias") == expected,
        "hierarchical_context_state": context.get("hierarchical_context_state", "UNAVAILABLE"),
        "hierarchy_countertrend_frames": context.get("hierarchy_countertrend_frames", ""),
        "hierarchy_aligned_frames": context.get("hierarchy_aligned_frames", ""),
        "timeframe_hierarchy_signature": context.get("timeframe_hierarchy_signature", ""),
        "ote_aligned": context.get(
            "ote_proxy_aligned_long" if is_long else "ote_proxy_aligned_short", False
        ),
        "ote_proxy_source": context.get("ote_proxy_source"),
        # Lecture 11 is parent/child hierarchy, not an equal-vote weighted timeframe score.
        "lecture_1_11_context_aligned": parent_aligned and context.get("bias") == expected,
    }


def _market_sweep_signal(candles, structure, bias, index, side, stop_extreme,
                         module, setup, source, level, min_rr=1.5):
    """Market-style sweep entry at next bar open; no same-candle close fill."""
    if index + 1 >= len(candles):
        return None
    ctx = bias["contexts"][index]
    if ctx.get("bias") != ("BULLISH" if side == "LONG" else "BEARISH"):
        return None
    if ctx.get("h4_structure") not in ("NEUTRAL", ctx.get("bias")):
        return None
    atr = atr_series(candles[max(0, index - 30):index + 1])[-1]
    if atr is None or atr <= 0:
        return None
    close = _v(candles[index], "c")
    buffer = 0.10 * atr
    stop = stop_extreme - buffer if side == "LONG" else stop_extreme + buffer
    target = _nearest_liquidity_target(candles, structure, ctx, index, side, close)
    risk = close - stop if side == "LONG" else stop - close
    reward = target - close if side == "LONG" and target is not None else (
        close - target if side == "SHORT" and target is not None else 0)
    if target is None or risk <= 0 or reward / risk < min_rr:
        return None
    return {
        "signal_index": index, "side": side, "entry_mode": "NEXT_OPEN",
        "entry_reference": close, "stop": stop, "target": target,
        "planned_rr": round(reward / risk, 3), "poi_module": module,
        "setup": setup, "liquidity_source": source, "liquidity_level": level,
        "bias": ctx["bias"], "block_type": None,
        "premium_discount": ctx.get("premium_discount"),
        "pd_aligned": _pd_location_aligned(ctx, side),
        **_signal_context_tags(ctx, side),
    }


def _preavailability_zone_consumption(candles, zone, side, entry_low=None, entry_high=None):
    """Return a lifecycle rejection only after price departed and then retouched.

    The displacement that creates an OB/CHoCH can overlap its source candle
    group. That is not a retest. A POI is consumed before confirmation only
    when price first closes completely beyond the full block and a later
    candle revisits its actionable entry region.
    """
    available = int(zone.get("available_index", zone.get("created_index", 0)))
    origin = int(zone.get("source_end_index", zone.get("source_index", zone.get("created_index", 0))))
    low, high = float(zone["low"]), float(zone["high"])
    touch_low = float(entry_low if entry_low is not None else zone.get("entry_low", low))
    touch_high = float(entry_high if entry_high is not None else zone.get("entry_high", high))
    departed = False

    for index in range(origin + 1, available):
        bar = candles[index]
        close = _v(bar, "c")
        invalid = close < low if side == "LONG" else close > high
        if invalid:
            return "consumed_invalid_before_availability"

        touched = _v(bar, "l") <= touch_high and _v(bar, "h") >= touch_low
        if departed and touched:
            return "consumed_touch_before_availability"

        # Require a full close outside the block. The candle which first
        # closes away may still have its wick overlapping the block; only a
        # subsequent revisit is treated as a consumed retest.
        if side == "LONG" and close > high:
            departed = True
        elif side == "SHORT" and close < low:
            departed = True
    return None


def _first_limit_retest_signal(candles, structure, bias, zone, side, module,
                                setup, start_index=None, max_wait=32,
                                stop_extreme=None, min_rr=1.5, confluences=None,
                                reject_counts=None, countertrend=False,
                                internal_target_zones=None):
    """Find the first fresh POI touch with a directional rejection close.

    A zone is not reusable after it has already been touched or invalidated.
    Entry remains the next bar open because the rejection is only knowable at
    the confirming candle's close. Optional reject_counts records why a
    candidate was rejected without changing the signal rules.
    """
    def reject(reason):
        if reject_counts is not None:
            key = f"htf_retest_reject_{reason}"
            reject_counts[key] = reject_counts.get(key, 0) + 1
        return None

    created = int(zone["created_index"])
    available = int(zone.get("available_index", created))
    origin = int(zone.get("source_end_index", zone.get("source_index", created)))
    start = max(available + 1, start_index or 0)
    end = min(len(candles) - 1, start + max_wait)
    zone_low, zone_high = float(zone["low"]), float(zone["high"])
    entry_low = float(zone.get("entry_low", zone_low))
    entry_high = float(zone.get("entry_high", zone_high))
    entry = float(zone.get("mid", (entry_low + entry_high) / 2))

    # Source-to-confirmation displacement may still overlap the originating
    # candle group. Count only a real return after a complete departure.
    preavailability_reject = _preavailability_zone_consumption(
        candles, zone, side, entry_low, entry_high
    )
    if preavailability_reject:
        return reject(preavailability_reject)

    # Also reject an early touch after availability but before the permitted
    # retest window (for example, before an IDM failure confirms POI2).
    for k in range(available + 1, start):
        prior = candles[k]
        close = _v(prior, "c")
        invalid = close < zone_low if side == "LONG" else close > zone_high
        if invalid:
            return reject("consumed_invalid_before_window")
        touched_before = _v(prior, "l") <= entry_high and _v(prior, "h") >= entry_low
        if touched_before:
            return reject("consumed_touch_before_window")

    for i in range(start, end + 1):
        ctx = bias["contexts"][i]
        bar = candles[i]
        close = _v(bar, "c")
        invalid = close < zone_low if side == "LONG" else close > zone_high
        if invalid:
            return reject("invalidated_before_first_touch")
        touched = _v(bar, "l") <= entry_high and _v(bar, "h") >= entry_low
        if not touched:
            continue
        rejection = (close > entry and close > _v(bar, "o")) if side == "LONG" else (
            close < entry and close < _v(bar, "o"))
        # Use only the first touch. A later revisit after a failed first test
        # must not be cherry-picked as a fresh POI reaction.
        if not rejection:
            return reject("first_touch_no_rejection")
        side_bias = "BULLISH" if side == "LONG" else "BEARISH"
        if countertrend:
            if ctx.get("bias") != ("BEARISH" if side_bias == "BULLISH" else "BULLISH"):
                return reject("countertrend_parent_bias_mismatch_at_retest")
            if ctx.get("h4_structure") not in ("NEUTRAL", ctx.get("bias")):
                return reject("countertrend_h4_structure_conflict_at_retest")
        else:
            if ctx.get("bias") != side_bias:
                return reject("bias_mismatch_at_retest")
            if ctx.get("h4_structure") not in ("NEUTRAL", ctx.get("bias")):
                return reject("h4_structure_conflict_at_retest")
        atr = atr_series(candles[max(0, i - 30):i + 1])[-1]
        if atr is None or atr <= 0:
            return reject("atr_unavailable_at_retest")
        buffer = 0.10 * atr
        if side == "LONG":
            stop = min(zone_low, stop_extreme) - buffer if stop_extreme is not None else zone_low - buffer
        else:
            stop = max(zone_high, stop_extreme) + buffer if stop_extreme is not None else zone_high + buffer
        if countertrend:
            target, target_source = _nearest_internal_liquidity_target(
                candles, structure, ctx, i, side, entry,
                zones=internal_target_zones,
            )
            if target is None:
                return reject("no_internal_liquidity_target")
        else:
            target = _nearest_liquidity_target(candles, structure, ctx, i, side, entry)
            target_source = "EXTERNAL_OR_NEAREST_LIQUIDITY" if target is not None else None
        risk = entry - stop if side == "LONG" else stop - entry
        reward = target - entry if side == "LONG" and target is not None else (
            entry - target if side == "SHORT" and target is not None else 0)
        if target is None:
            return reject("no_liquidity_target")
        if risk <= 0:
            return reject("non_positive_risk")
        if reward / risk < min_rr:
            return reject("rr_below_minimum")
        if reject_counts is not None:
            reject_counts["htf_retest_signal_created"] = reject_counts.get(
                "htf_retest_signal_created", 0
            ) + 1
        return {
            "signal_index": i, "side": side, "entry_mode": "NEXT_OPEN_AFTER_REJECTION",
            "entry_reference": entry, "stop": stop, "target": target,
            "confirmation_close": close,
            "planned_rr": round(reward / risk, 3), "zone": [zone_low, zone_high],
            "entry_zone": [entry_low, entry_high],
            "poi_module": module, "setup": setup,
            "liquidity_source": zone.get("liquidity_source", "POI_RETEST"),
            "liquidity_level": zone.get("liquidity_level"),
            "bias": ctx["bias"], "block_type": zone.get("kind"),
            "countertrend": bool(countertrend),
            "liquidity_target_source": target_source,
            "premium_discount": ctx.get("premium_discount"),
            "pd_aligned": _pd_location_aligned(ctx, side),
            **_signal_context_tags(ctx, side),
            "confluences": confluences or [],
            "zone_created_index": created,
            "zone_source_index": zone.get("source_index"),
        }
    return reject("no_touch_in_retest_window")


def _find_htf_ltf_mss_fvg_signals(candles, structure, bias, ltf_fvgs,
                                      min_rr=1.5, sweep_wait=72,
                                      retest_wait=96, poi_wait=288):
    """15m POI tap -> first 5m swing break -> 5m FVG retest entry."""
    if len(candles) < 2:
        return [], {"htf_ltf_status": "INSUFFICIENT_DATA"}
    base_minutes = int(round((int(candles[1]["t"]) - int(candles[0]["t"])) / 60000))
    if base_minutes >= 15 or 15 % base_minutes:
        return [], {
            "htf_ltf_status": "REQUIRES_5M_EXECUTION",
            "htf_poi_zones": 0, "htf_poi_touches": 0,
            "htf_ltf_mss": 0, "htf_fvg_candidates": 0,
            "htf_ltf_signals": 0,
        }

    htf = aggregate_intraday(candles, 15, base_minutes=base_minutes)
    if len(htf) < 20:
        return [], {"htf_ltf_status": "INSUFFICIENT_15M_HISTORY"}
    htf_structure = map_structure(htf)
    htf_fvgs = detect_fvgs(htf)
    htf_obs = detect_order_blocks(htf, htf_structure, htf_fvgs)

    zones = []
    for block in htf_obs:
        zones.append({
            "kind": "HTF_" + str(block["kind"]),
            "side": block["side"], "low": float(block["low"]),
            "high": float(block["high"]), "mid": float(block["mid"]),
            "entry_low": float(block.get("entry_low", block["low"])),
            "entry_high": float(block.get("entry_high", block["high"])),
            "created_index": int(block["created_index"]),
            "source_index": int(block.get("source_index", block["created_index"])),
            "source_end_index": int(block.get("source_end_index", block.get("source_index", block["created_index"]))),
            "available_index": int(block.get("available_index", block["created_index"])),
        })
    for fvg in htf_fvgs:
        zones.append({
            "kind": "HTF_FVG",
            "side": fvg["side"], "low": float(fvg["low"]),
            "high": float(fvg["high"]), "mid": float(fvg["mid"]),
            "created_index": int(fvg["created_index"]),
            "source_index": int(fvg["created_index"]),
        })
    zones.sort(key=lambda z: (z["created_index"], z["kind"], z["low"]))
    diagnostics = defaultdict(int)
    for zone in zones:
        diagnostics[f"htf_poi_zone_{zone['kind'].lower()}"] += 1

    base_close_times = [int(c["close_t"]) for c in candles]
    short_highs = structure["short_highs"]
    short_lows = structure["short_lows"]
    high_pos = [int(p["index"]) for p in short_highs]
    low_pos = [int(p["index"]) for p in short_lows]
    signals = []
    touched_count = mss_count = fvg_count = 0

    for zone in zones:
        created = int(zone["created_index"])
        if created < 0 or created >= len(htf):
            continue
        # A 15m POI is actionable only after its creation candle has closed.
        first_ltf = bisect_right(base_close_times, int(htf[created]["close_t"]))
        if first_ltf >= len(candles):
            diagnostics["htf_poi_no_ltf_bar_after_creation"] += 1
            continue
        side = zone["side"]
        expected_bias = "BULLISH" if side == "LONG" else "BEARISH"
        touch_index = None
        touch_failure = "htf_poi_no_touch_within_wait"
        search_end = min(len(candles) - 1, first_ltf + poi_wait)
        for i in range(first_ltf, search_end + 1):
            bar = candles[i]
            close = _v(bar, "c")
            invalid = close < zone["low"] if side == "LONG" else close > zone["high"]
            if invalid:
                touch_failure = "htf_poi_invalidated_before_touch"
                break
            touched = _v(bar, "l") <= zone.get("entry_high", zone["high"]) and _v(bar, "h") >= zone.get("entry_low", zone["low"])
            if not touched:
                continue
            ctx = bias["contexts"][i]
            if ctx.get("bias") != expected_bias:
                touch_failure = "htf_poi_touch_bias_conflict"
                break
            if ctx.get("h4_structure") not in ("NEUTRAL", expected_bias):
                touch_failure = "htf_poi_touch_4h_conflict"
                break
            touch_index = i
            touched_count += 1
            break
        if touch_index is None:
            diagnostics[touch_failure] += 1
            continue

        # Guardeer's LTF entry refinement: first post-touch swing, then its
        # body-close break (MSS/CHoCH). Do not substitute an arbitrary later pivot.
        pivots = short_highs if side == "LONG" else short_lows
        pivot_indices = high_pos if side == "LONG" else low_pos
        pivot_pos = bisect_right(pivot_indices, touch_index)
        if pivot_pos >= len(pivots):
            diagnostics["htf_ltf_no_post_touch_swing"] += 1
            continue
        pivot = pivots[pivot_pos]
        if int(pivot["confirm_index"]) <= touch_index:
            diagnostics["htf_ltf_post_touch_swing_not_confirmed_after_touch"] += 1
            continue
        if int(pivot["confirm_index"]) > touch_index + sweep_wait:
            diagnostics["htf_ltf_post_touch_swing_confirmation_too_late"] += 1
            continue

        mss_index = None
        mss_failure = "htf_ltf_mss_not_found_within_wait"
        for i in range(int(pivot["confirm_index"]) + 1,
                       min(len(candles), touch_index + sweep_wait + 1)):
            bar = candles[i]
            close = _v(bar, "c")
            invalid = close < zone["low"] if side == "LONG" else close > zone["high"]
            if invalid:
                mss_failure = "htf_ltf_poi_invalidated_before_mss"
                break
            broken = close > float(pivot["price"]) if side == "LONG" else close < float(pivot["price"])
            if broken:
                ctx = bias["contexts"][i]
                if ctx.get("bias") != expected_bias:
                    mss_failure = "htf_ltf_mss_bias_conflict"
                elif ctx.get("h4_structure") not in ("NEUTRAL", expected_bias):
                    mss_failure = "htf_ltf_mss_4h_conflict"
                else:
                    mss_index = i
                    mss_failure = None
                break
        if mss_index is None:
            diagnostics[mss_failure] += 1
            continue
        mss_count += 1

        candidates = [
            f for f in ltf_fvgs
            if f["side"] == side and touch_index < int(f["created_index"]) <= mss_index
        ]
        if not candidates:
            diagnostics["htf_ltf_no_fvg_between_touch_and_mss"] += 1
            continue
        diagnostics["htf_ltf_fvg_candidates_for_retest"] += len(candidates)
        # Select the latest causal FVG that formed during the displacement.
        fvg = max(candidates, key=lambda x: int(x["created_index"]))
        fvg_count += 1
        fvg_zone = {
            **fvg,
            "liquidity_source": "HTF_POI_LTF_MSS",
            "liquidity_level": zone["mid"],
        }
        signal = _first_limit_retest_signal(
            candles, structure, bias, fvg_zone, side,
            "POI_HTF_LTF_MSS_FVG",
            "HTF_POI_TAP_FIRST_LTF_SWING_MSS_FVG_RETEST",
            mss_index + 1, retest_wait,
            stop_extreme=zone["low"] if side == "LONG" else zone["high"],
            min_rr=min_rr,
            confluences=["HTF_POI_" + zone["kind"], "LTF_MSS", "LTF_FVG"],
            reject_counts=diagnostics,
        )
        if signal:
            signal.update({
                "htf_poi_type": zone["kind"],
                "htf_poi_created_index": created,
                "htf_poi_source_index": zone["source_index"],
                "htf_poi_touch_index": touch_index,
                "ltf_mss_index": mss_index,
                "ltf_mss_swing_index": int(pivot["index"]),
                "ltf_fvg_created_index": int(fvg["created_index"]),
            })
            signals.append(signal)

    return signals, {
        "htf_ltf_status": "COMPLETED",
        "htf_poi_zones": len(zones),
        "htf_poi_touches": touched_count,
        "htf_ltf_mss": mss_count,
        "htf_fvg_candidates": fvg_count,
        "htf_ltf_signals": len(signals),
        **dict(diagnostics),
    }



def _first_zone_rejection(candles, zone, side, start_index, max_wait):
    """Return the first fresh touch that actually rejects from an HTF POI.

    A touch without a directional close consumes the POI. This models the
    Lecture 6 sequence: the higher-timeframe candle must reject first; only
    then may the lower-timeframe MSS search begin.
    """
    end = min(len(candles) - 1, int(start_index) + int(max_wait))
    midpoint = float(zone["mid"])
    low, high = float(zone["low"]), float(zone["high"])
    entry_low = float(zone.get("entry_low", low))
    entry_high = float(zone.get("entry_high", high))
    origin = int(zone.get("source_end_index", zone.get("source_index", zone.get("created_index", start_index))))
    available = int(zone.get("available_index", zone.get("created_index", start_index)))
    for k in range(origin + 1, available):
        prior = candles[k]
        prior_close = _v(prior, "c")
        invalid_before = prior_close < low if side == "LONG" else prior_close > high
        if invalid_before:
            return None, "invalidated_before_availability"
        touched_before = _v(prior, "l") <= entry_high and _v(prior, "h") >= entry_low
        if touched_before:
            return None, "consumed_touch_before_availability"
    for i in range(int(start_index), end + 1):
        candle = candles[i]
        close = _v(candle, "c")
        invalid = close < low if side == "LONG" else close > high
        if invalid:
            return None, "invalidated_before_first_touch"
        touched = _v(candle, "l") <= entry_high and _v(candle, "h") >= entry_low
        if not touched:
            continue
        rejected = (
            close > midpoint and close > _v(candle, "o")
            if side == "LONG"
            else close < midpoint and close < _v(candle, "o")
        )
        if not rejected:
            return None, "first_touch_no_rejection"
        return i, None
    return None, "no_touch_within_wait"


def _find_1h_rejection_5m_mss_fvg_limit_signals(
    candles, structure, bias, ltf_fvgs,
    min_rr=1.5, mss_wait=72, retest_wait=96, poi_wait_hours=24,
):
    """BTC hierarchy ablation: 4H direction -> 1H POI rejection -> 5M MSS -> FVG midpoint limit.

    The prior 15m->5m touch-only path remains a diagnostic proxy. This path
    follows Lecture 8's BTC 4H/1H mapping and Lecture 6's requirement that
    the parent POI candle reject before the lower-timeframe first-swing MSS.
    The midpoint limit is an explicit execution assumption for "entry on FVG".
    """
    diagnostics = defaultdict(int)
    if len(candles) < 2:
        return [], {"h1_ltf_status": "INSUFFICIENT_DATA"}
    base_minutes = int(round((int(candles[1]["t"]) - int(candles[0]["t"])) / 60000))
    if base_minutes != 5:
        return [], {
            "h1_ltf_status": "REQUIRES_5M_EXECUTION",
            "h1_poi_zones": 0, "h1_parent_rejections": 0,
            "h1_ltf_mss": 0, "h1_ltf_fvg_candidates": 0,
            "h1_ltf_limit_signals": 0,
        }

    h1 = aggregate_intraday(candles, 60, base_minutes=base_minutes)
    if len(h1) < 20:
        return [], {"h1_ltf_status": "INSUFFICIENT_1H_HISTORY"}

    h1_structure = map_structure(h1)
    h1_fvgs = detect_fvgs(h1)
    h1_obs = detect_order_blocks(h1, h1_structure, h1_fvgs)
    h4 = aggregate_periods(candles, "4h", base_minutes=base_minutes)
    h4_structure = map_structure(h4) if len(h4) >= 5 else {
        "short_highs": [], "short_lows": [], "events": [], "snapshots": []
    }
    h4_fvgs = detect_fvgs(h4) if len(h4) >= 3 else []
    h4_obs = detect_order_blocks(h4, h4_structure, h4_fvgs) if len(h4) >= 5 else []
    h1_target_zones = h1_fvgs + h1_obs
    h4_target_zones = h4_fvgs + h4_obs
    zones = []
    for block in h1_obs:
        zones.append({
            "kind": "H1_" + str(block["kind"]),
            "side": block["side"], "low": float(block["low"]),
            "high": float(block["high"]), "mid": float(block["mid"]),
            "entry_low": float(block.get("entry_low", block["low"])),
            "entry_high": float(block.get("entry_high", block["high"])),
            "created_index": int(block["created_index"]),
            "source_index": int(block.get("source_index", block["created_index"])),
            "source_end_index": int(block.get("source_end_index", block.get("source_index", block["created_index"]))),
            "available_index": int(block.get("available_index", block["created_index"])),
        })
    for fvg in h1_fvgs:
        zones.append({
            "kind": "H1_FVG",
            "side": fvg["side"], "low": float(fvg["low"]),
            "high": float(fvg["high"]), "mid": float(fvg["mid"]),
            "created_index": int(fvg["created_index"]),
            "source_index": int(fvg["created_index"]),
        })
    zones.sort(key=lambda z: (z["created_index"], z["kind"], z["low"]))
    diagnostics["h1_poi_zones"] = len(zones)
    for zone in zones:
        diagnostics[f"h1_poi_zone_{zone['kind'].lower()}"] += 1

    base_close_times = [int(c["close_t"]) for c in candles]
    short_highs = structure["short_highs"]
    short_lows = structure["short_lows"]
    high_indices = [int(p["index"]) for p in short_highs]
    low_indices = [int(p["index"]) for p in short_lows]
    fvgs_by_side = {
        side: [f for f in ltf_fvgs if f["side"] == side]
        for side in ("LONG", "SHORT")
    }
    fvg_indices_by_side = {
        side: [int(f["created_index"]) for f in items]
        for side, items in fvgs_by_side.items()
    }
    signals = []
    wait_h1_bars = max(1, int(poi_wait_hours))

    for zone in zones:
        created = int(zone["created_index"])
        if created < 0 or created >= len(h1):
            diagnostics["h1_poi_bad_creation_index"] += 1
            continue
        side = zone["side"]
        expected = "BULLISH" if side == "LONG" else "BEARISH"

        parent_rejection_index, rejection_failure = _first_zone_rejection(
            h1, zone, side, created + 1, wait_h1_bars
        )
        if parent_rejection_index is None:
            diagnostics[f"h1_parent_{rejection_failure}"] += 1
            continue
        diagnostics["h1_parent_rejections"] += 1

        # Begin LTF mapping only after the complete 1H rejection candle closes.
        first_ltf = bisect_right(
            base_close_times, int(h1[parent_rejection_index]["close_t"])
        )
        if first_ltf >= len(candles):
            diagnostics["h1_parent_no_ltf_bar_after_rejection"] += 1
            continue

        parent_context = bias["contexts"][first_ltf]
        if parent_context.get("bias") != expected:
            diagnostics["h1_parent_macro_bias_conflict"] += 1
            continue
        if parent_context.get("h4_structure") != expected:
            diagnostics["h1_parent_4h_direction_conflict"] += 1
            continue

        # The very first post-rejection short-term swing is the MSS reference.
        pivots = short_highs if side == "LONG" else short_lows
        pivot_indices = high_indices if side == "LONG" else low_indices
        pivot_pos = bisect_right(pivot_indices, first_ltf)
        if pivot_pos >= len(pivots):
            diagnostics["h1_ltf_no_first_post_rejection_swing"] += 1
            continue
        pivot = pivots[pivot_pos]
        if int(pivot["confirm_index"]) <= first_ltf:
            diagnostics["h1_ltf_first_swing_not_confirmed_after_rejection"] += 1
            continue
        if int(pivot["confirm_index"]) > first_ltf + mss_wait:
            diagnostics["h1_ltf_first_swing_confirmation_too_late"] += 1
            continue

        mss_event, mss_failure = _first_swing_break_after_pivot(
            candles, pivot, side,
            int(pivot["confirm_index"]) + 1,
            min(len(candles) - 1, first_ltf + mss_wait),
            invalidation_zone=zone,
        )
        mss_index = int(mss_event["index"]) if mss_event else None
        if mss_index is not None:
            ctx = bias["contexts"][mss_index]
            if ctx.get("bias") != expected:
                mss_failure = "h1_ltf_macro_bias_conflict_at_mss"
            elif ctx.get("h4_structure") != expected:
                mss_failure = "h1_ltf_4h_direction_conflict_at_mss"
            else:
                mss_failure = None
        if mss_index is None:
            diagnostics[
                "h1_ltf_parent_poi_invalidated_before_mss"
                if mss_failure == "parent_poi_invalidated"
                else "h1_ltf_first_swing_not_broken"
                if mss_failure == "first_swing_not_body_closed_beyond_level"
                else mss_failure
            ] += 1
            continue
        diagnostics["h1_ltf_mss"] += 1

        fvg_sequence = fvgs_by_side[side]
        fvg_indices = fvg_indices_by_side[side]
        fvg_left = bisect_right(fvg_indices, first_ltf)
        fvg_right = bisect_right(fvg_indices, mss_index)
        candidates = fvg_sequence[fvg_left:fvg_right]
        if not candidates:
            diagnostics["h1_ltf_no_fvg_after_rejection_before_mss"] += 1
            continue
        diagnostics["h1_ltf_fvg_candidate_total"] += len(candidates)
        fvg = max(candidates, key=lambda x: int(x["created_index"]))
        diagnostics["h1_ltf_fvg_candidate_selected"] += 1
        entry_limit = float(fvg["mid"])

        # A midpoint already traded before MSS is consumed; do not reuse it.
        pre_mss_touch = any(
            _v(candles[k], "l") <= entry_limit <= _v(candles[k], "h")
            for k in range(int(fvg["created_index"]) + 1, mss_index + 1)
        )
        if pre_mss_touch:
            diagnostics["h1_ltf_fvg_midpoint_consumed_before_mss"] += 1
            continue

        retest_end = min(len(candles) - 1, mss_index + retest_wait)
        limit_bar = None
        retest_failure = "h1_ltf_fvg_midpoint_not_retested"
        for i in range(mss_index + 1, retest_end + 1):
            bar = candles[i]
            close = _v(bar, "c")
            poi_invalid = close < zone["low"] if side == "LONG" else close > zone["high"]
            if poi_invalid:
                retest_failure = "h1_ltf_parent_poi_invalidated_before_fvg_retest"
                break
            fvg_invalid = close < float(fvg["low"]) if side == "LONG" else close > float(fvg["high"])
            if fvg_invalid:
                retest_failure = "h1_ltf_fvg_invalidated_before_midpoint_retest"
                break
            if _v(bar, "l") <= entry_limit <= _v(bar, "h"):
                limit_bar = i
                break
        if limit_bar is None:
            diagnostics[retest_failure] += 1
            continue

        ctx = bias["contexts"][limit_bar]
        if ctx.get("bias") != expected:
            diagnostics["h1_ltf_macro_bias_conflict_at_fvg_retest"] += 1
            continue
        if ctx.get("h4_structure") != expected:
            diagnostics["h1_ltf_4h_direction_conflict_at_fvg_retest"] += 1
            continue
        atr = atr_series(candles[max(0, limit_bar - 30):limit_bar + 1])[-1]
        if atr is None or atr <= 0:
            diagnostics["h1_ltf_atr_unavailable"] += 1
            continue
        buffer = 0.10 * atr
        stop = (
            float(zone["low"]) - buffer
            if side == "LONG"
            else float(zone["high"]) + buffer
        )
        target, target_source = _nearest_parent_liquidity_target(
            candles, limit_bar, side, entry_limit, ctx,
            h1, h1_structure, h1_target_zones,
            h4, h4_structure, h4_target_zones,
        )
        if target is None:
            target = _nearest_liquidity_target(
                candles, structure, ctx, limit_bar, side, entry_limit
            )
            target_source = "LTF_FALLBACK" if target is not None else None
            diagnostics["h1_ltf_target_fallback"] += 1
        else:
            diagnostics[f"h1_ltf_target_{target_source.lower()}"] += 1
        risk = entry_limit - stop if side == "LONG" else stop - entry_limit
        reward = (
            target - entry_limit if side == "LONG" and target is not None
            else entry_limit - target if side == "SHORT" and target is not None
            else 0.0
        )
        if target is None:
            diagnostics["h1_ltf_no_liquidity_target"] += 1
            continue
        if risk <= 0:
            diagnostics["h1_ltf_non_positive_risk"] += 1
            continue
        if reward / risk < min_rr:
            diagnostics["h1_ltf_rr_below_minimum"] += 1
            continue

        signal = {
            "signal_index": limit_bar, "side": side,
            "entry_mode": "LIMIT_POI_MID", "entry_limit": entry_limit,
            "entry_reference": entry_limit, "stop": stop, "target": target,
            "planned_rr": round(reward / risk, 3),
            "poi_module": "POI_1H_REJECTION_5M_MSS_FVG_LIMIT",
            "setup": "1H_POI_REJECTION_5M_FIRST_SWING_MSS_FVG_MIDPOINT_LIMIT",
            "liquidity_source": "1H_POI_REJECTION",
            "liquidity_level": zone["mid"], "bias": ctx.get("bias"),
            "liquidity_target_source": target_source,
            "block_type": zone["kind"],
            "premium_discount": ctx.get("premium_discount"),
            "pd_aligned": _pd_location_aligned(ctx, side),
            **_signal_context_tags(ctx, side),
            "confluences": ["4H_DIRECTION", "1H_POI_REJECTION",
                            "5M_FIRST_SWING_MSS", "5M_FVG_MIDPOINT"],
            "htf_poi_type": zone["kind"],
            "htf_poi_created_index": created,
            "htf_poi_source_index": zone.get("source_index"),
            "htf_poi_rejection_index": parent_rejection_index,
            "ltf_mss_index": mss_index,
            "ltf_mss_swing_index": int(pivot["index"]),
            "ltf_fvg_created_index": int(fvg["created_index"]),
            "macro_bias_aligned": ctx.get("bias") == expected,
        }
        signals.append(signal)
        diagnostics["h1_ltf_limit_signals"] += 1

    return signals, {
        "h1_ltf_status": "COMPLETED",
        **dict(diagnostics),
    }


def _zone_fresh_through(candles, zone, side, end_index):
    """True only when a zone has not been touched or closed through by end_index."""
    created = int(zone["created_index"])
    available = int(zone.get("available_index", created))
    origin = int(zone.get("source_end_index", zone.get("source_index", created)))
    low, high = float(zone["low"]), float(zone["high"])
    # Pre-confirmation interactions matter for source-candle blocks; skip the
    # structural confirmation candle because the POI only becomes actionable
    # after that bar closes.
    # Before structural confirmation, an apparent touch during the initial
    # displacement does not consume the POI; require departure then return.
    if _preavailability_zone_consumption(candles, zone, side):
        return False

    # After availability, any touch or invalidating close consumes the zone.
    for index in range(available + 1, int(end_index) + 1):
        bar = candles[index]
        close = _v(bar, "c")
        if (close < low if side == "LONG" else close > high):
            return False
        if _v(bar, "l") <= high and _v(bar, "h") >= low:
            return False
    return True


def _select_first_fresh_ob_beyond_idm(candles, order_blocks, side, level,
                                      idm_index, failed_at):
    """Choose the nearest still-fresh OB/AOB beyond IDM at the failure close.

    Previously formed blocks are eligible when they remain untouched. If no
    such block exists at failure, use the first later-created block beyond IDM.
    """
    # The caller supplies creation-time-sorted blocks. The common case checks
    # only the nearest candidates first instead of scanning every zone's
    # entire history before selecting the closest fresh block.
    created_indices = [int(block["created_index"]) for block in order_blocks]
    split = bisect_right(created_indices, int(failed_at))
    before = []
    after = None
    for block in order_blocks[:split]:
        if block.get("side") != side:
            continue
        beyond = (float(block["high"]) < float(level) if side == "LONG"
                  else float(block["low"]) > float(level))
        if beyond:
            before.append(block)
    if before:
        if side == "LONG":
            before.sort(key=lambda b: (float(b["high"]), int(b["created_index"])), reverse=True)
        else:
            before.sort(key=lambda b: (float(b["low"]), -int(b["created_index"])))
        for block in before:
            if _zone_fresh_through(candles, block, side, failed_at):
                return block

    for block in order_blocks[split:]:
        if block.get("side") != side:
            continue
        beyond = (float(block["high"]) < float(level) if side == "LONG"
                  else float(block["low"]) > float(level))
        if beyond:
            after = block
            break
    if after is not None:
        return after
    return None


def _has_fresh_poi_beyond_idm(candles, zones, side, idm_level, at_index):
    """Lecture 6 clear-path check: is any same-side OB/AOB/FVG still unmitigated beyond IDM?"""
    for zone in zones:
        if zone.get("side") != side or int(zone.get("created_index", at_index)) >= int(at_index):
            continue
        beyond = (
            float(zone["high"]) < float(idm_level)
            if side == "LONG"
            else float(zone["low"]) > float(idm_level)
        )
        if beyond and _zone_fresh_through(candles, zone, side, at_index):
            return True
    return False


def _last_opposing_block_before_choch(candles, event, fvg_zones, max_lookback=None):
    """Lecture-6 POI3: last opposing candle/group before confirmed CHoCH."""
    event_index = int(event["index"])
    if event_index <= 0:
        return None
    available_fvgs = [
        fvg for fvg in fvg_zones
        if int(fvg["created_index"]) <= event_index
    ]
    # Reuse the source-faithful OB detector: opposing candle groups, inside-bar
    # consolidation, OB/AOB distinction and Lecture-7 FVG-overlap refinement.
    blocks = detect_order_blocks(
        candles[:event_index + 1],
        {"events": [event]},
        available_fvgs,
    )
    if not blocks:
        return None
    block = max(blocks, key=lambda x: int(x.get("source_index", -1)))
    block["rule_status"] = "LAST_OPPOSING_GROUP_BEFORE_CHOCH"
    return block


def detect_reclaim_candidates(candles, structure, order_blocks, bias_context,
                               max_anchor_age=96):
    """Mechanical reclaim candidates: completed daily sweep/reclaim + LTF MSS + left-side OB."""
    anchors = []
    previous_reason = None
    for i, ctx in enumerate(bias_context["contexts"]):
        reason = ctx.get("daily_reason")
        if reason != previous_reason and reason in ("PDL_SWEEP_RECLAIM", "PDH_SWEEP_RECLAIM"):
            side = "LONG" if reason == "PDL_SWEEP_RECLAIM" else "SHORT"
            anchors.append({"index": i, "side": side, "reason": reason})
        previous_reason = reason

    results = []
    choch_events = [e for e in structure["events"] if e["kind"] in ("CHOCH_UP", "CHOCH_DOWN")]
    for anchor in anchors:
        side = anchor["side"]
        next_events = [e for e in choch_events
                       if e["side"] == side and anchor["index"] < e["index"] <= anchor["index"] + max_anchor_age]
        if not next_events:
            continue
        event = next_events[0]
        candidates = [o for o in order_blocks
                      if o["side"] == side and o["created_index"] == event["index"]
                      and o["source_index"] >= anchor["index"]]
        if not candidates:
            continue
        # Last valid left-side swing block preceding the confirming structure shift.
        block = max(candidates, key=lambda x: x["source_index"])
        results.append({
            **block, "kind": "RECLAIM", "created_index": event["index"],
            "anchor_index": anchor["index"], "mss_index": event["index"],
            "anchor_reason": anchor["reason"],
            "rule_status": "mechanical_reclaim_candidate",
        })
    return results


def find_poi_module_signals(candles, min_rr=1.5, sweep_wait=24, retest_wait=32):
    """Build separate signals for Guardeer's four POIs and advanced block modules."""
    validate_candles(candles)
    structure = map_structure(candles)
    _prepare_nearest_liquidity_targets(candles, structure)
    bias = build_bias_context(candles, execution_structure=structure)
    fvgs = detect_fvgs(candles)
    bprs = detect_bprs(fvgs)
    obs = detect_order_blocks(candles, structure, fvgs)
    all_sweeps = detect_liquidity_sweeps(
        candles, structure, bias, include_countertrend=True
    )
    sweeps = [sweep for sweep in all_sweeps if sweep.get("aligned")]
    countertrend_external_sweeps = [
        sweep for sweep in all_sweeps
        if sweep.get("external") and sweep.get("countertrend")
    ]
    signals = []
    module_counts = defaultdict(int)
    module_rejections = defaultdict(lambda: defaultdict(int))
    stage_counts = defaultdict(int)

    def add(signal):
        if signal:
            signals.append(signal)
            module_counts[signal["poi_module"]] += 1

    # POI 1: IDM sweep/reclaim. The sweep candle confirms; execution is next bar open.
    idm_events = [e for e in structure["events"] if e["kind"] in ("IDM_LOW", "IDM_HIGH")]
    idm_swings = {e["swing_index"]: e for e in idm_events}
    used_idm = set()
    poi1_poi_zones = obs + fvgs
    for sweep in sweeps:
        if sweep.get("swing_index") not in idm_swings:
            continue
        stage_counts["poi1_idm_sweep_matches"] += 1
        idm = idm_swings[sweep["swing_index"]]
        key = (idm["index"], sweep["swing_index"], sweep["side"])
        if key in used_idm:
            continue
        if _has_fresh_poi_beyond_idm(
            candles, poi1_poi_zones, sweep["side"], idm["level"], sweep["index"]
        ):
            stage_counts["poi1_blocked_by_fresh_poi_beyond_idm"] += 1
            continue
        stage_counts["poi1_clear_path_sweeps"] += 1
        signal = _market_sweep_signal(
            candles, structure, bias, sweep["index"], sweep["side"], sweep["extreme"],
            "POI1_IDM_SWEEP", "IDM_SWEEP_IFSC_RECLAIM",
            sweep["source"], sweep["level"], min_rr,
        )
        if signal:
            signal["idm_index"] = idm["index"]
            signal["idm_level"] = idm["level"]
            add(signal)
            used_idm.add(key)
            stage_counts["poi1_signals"] += 1

    # POI 2: IDM is body-close invalidated; use the first valid OB beyond it.
    sorted_obs = sorted(obs, key=lambda x: x["created_index"])
    for idm in idm_events:
        side, level = idm["side"], idm["level"]
        failed_at = None
        for i in range(idm["index"] + 1, min(len(candles), idm["index"] + sweep_wait + 1)):
            close = _v(candles[i], "c")
            invalid = close < level if side == "LONG" else close > level
            if invalid:
                failed_at = i
                break
        if failed_at is None:
            continue
        stage_counts["poi2_idm_invalidations"] += 1
        first_block = _select_first_fresh_ob_beyond_idm(
            candles, sorted_obs, side, level, idm["index"], failed_at
        )
        if first_block:
            stage_counts["poi2_first_blocks"] += 1
            block = {**first_block, "liquidity_source": "IDM_INVALIDATION",
                     "liquidity_level": level}
            signal = _first_limit_retest_signal(
                candles, structure, bias, block, side,
                "POI2_FIRST_OB_BEYOND_IDM", "FIRST_FRESH_OB_BEYOND_IDM",
                failed_at + 1, retest_wait, min_rr=min_rr,
                confluences=_zone_confluences(
                    first_block, bprs,
                    ["AOB_WITHOUT_FVG"] if first_block["kind"] == "AOB" else ["OB_FVG"],
                    available_at=first_block["created_index"],
                ),
                reject_counts=module_rejections["POI2_FIRST_OB_BEYOND_IDM"],
            )
            add(signal)
            if signal:
                stage_counts["poi2_signals"] += 1

    # POI 3: last opposing-candle block immediately preceding a confirmed CHoCH.
    choch_events = [e for e in structure["events"] if e["kind"] in ("CHOCH_UP", "CHOCH_DOWN")]

    stage_counts["poi3_choch_events"] = len(choch_events)
    poi3_blocks_by_event = defaultdict(list)
    for block in obs:
        if block.get("structure_event") in ("CHOCH_UP", "CHOCH_DOWN"):
            poi3_blocks_by_event[
                (block.get("structure_event"), int(block["created_index"]), block["side"])
            ].append(block)
    for event in choch_events:
        key = (event["kind"], int(event["index"]), event["side"])
        candidates = poi3_blocks_by_event.get(key, [])
        block = max(candidates, key=lambda x: int(x.get("source_index", -1))) if candidates else None
        if block is None:
            continue
        block = {**block, "rule_status": "LAST_OPPOSING_GROUP_BEFORE_CHOCH"}
        stage_counts["poi3_last_ob_blocks"] += 1
        signal = _first_limit_retest_signal(
            candles, structure, bias, block, block["side"],
            "POI3_LAST_OB_BEFORE_CHOCH", "LAST_OB_BEFORE_CHOCH",
            event["index"] + 1, retest_wait, min_rr=min_rr,
            confluences=_zone_confluences(
                block, bprs,
                ["OB_FVG"] if block["fvg_confluence"] else ["AOB_WITHOUT_FVG"],
                available_at=event["index"],
            ),
            reject_counts=module_rejections["POI3_LAST_OB_BEFORE_CHOCH"],
        )
        add(signal)
        if signal:
            stage_counts["poi3_signals"] += 1

    # POI 4: sweep of a swing level that was used by a BOS/CHoCH event.
    structure_levels = {
        e["swing_index"] for e in structure["events"]
        if e["kind"] in ("BOS_UP", "BOS_DOWN", "CHOCH_UP", "CHOCH_DOWN")
    }
    for sweep in sweeps:
        if sweep.get("swing_index") not in structure_levels:
            continue
        stage_counts["poi4_structure_sweep_matches"] += 1
        signal = _market_sweep_signal(
            candles, structure, bias, sweep["index"], sweep["side"], sweep["extreme"],
            "POI4_BOS_CHOCH_SWEEP", "STRUCTURE_LEVEL_SWEEP_RECLAIM",
            sweep["source"], sweep["level"], min_rr,
        )
        add(signal)
        if signal:
            stage_counts["poi4_signals"] += 1

    # Advanced block strategy modules. Each block type is evaluated independently.
    for ob in obs:
        if ob["kind"] == "AOB":
            add(_first_limit_retest_signal(
                candles, structure, bias, ob, ob["side"], "ADV_AOB_RETEST",
                "ADVANCED_OB_NO_FVG", ob["created_index"], retest_wait,
                min_rr=min_rr, confluences=_zone_confluences(ob, bprs, ["MEAN_THRESHOLD"], available_at=ob["created_index"]),
            ))

    mitigation = detect_mitigation_candidates(candles, structure, obs)
    for block in mitigation:
        add(_first_limit_retest_signal(
            candles, structure, bias, block, block["side"], "ADV_MITIGATION_RETEST",
            "FAILED_SWING_MITIGATION", block["created_index"], retest_wait,
            min_rr=min_rr, confluences=["SWING_FAILURE", "OB_RETEST"],
        ))

    breakers = detect_breaker_candidates(candles, obs, sweeps)
    for block in breakers:
        add(_first_limit_retest_signal(
            candles, structure, bias, block, block["side"], "ADV_BREAKER_RETEST",
            "TWO_SIDED_LIQUIDITY_BREAKER", block["created_index"], retest_wait,
            min_rr=min_rr, confluences=block.get("liquidity_sequence", []),
        ))

    rejection_blocks = detect_rejection_blocks(candles, structure, minimum_wicks=2)
    for block in rejection_blocks:
        add(_first_limit_retest_signal(
            candles, structure, bias, block, block["side"], "ADV_REJECTION_RETEST",
            "REPEATED_WICK_REJECTION_BLOCK", block["created_index"], retest_wait,
            min_rr=min_rr, confluences=[f"{block['wick_count']}_WICKS", "WICK_50_PERCENT"],
        ))

    reclaim_blocks = detect_reclaim_candidates(candles, structure, obs, bias)
    for block in reclaim_blocks:
        add(_first_limit_retest_signal(
            candles, structure, bias, block, block["side"], "ADV_RECLAIM_RETEST",
            "HTF_REVERSAL_MSS_LEFT_SIDE_RECLAIM", block["created_index"], retest_wait,
            min_rr=min_rr, confluences=["HTF_DAILY_SWEEP", "MSS"],
        ))

    # POI 5: external PDH/PDL/EQH/EQL sweep -> first post-sweep swing CHoCH
    # -> source-faithful opposing OB/AOB with inside-bar and FVG lifecycle
    # -> first fresh retest AFTER the MSS candle has closed.
    external_sweeps = [sweep for sweep in sweeps if sweep.get("external")]
    stage_counts["poi5_external_sweeps"] = len(external_sweeps)
    for sweep in external_sweeps:
        mss = _first_external_sweep_choch(candles, structure, sweep, max_wait=sweep_wait)
        if mss is None:
            stage_counts["poi5_first_swing_choch_not_found"] += 1
            continue
        stage_counts["poi5_first_swing_choch"] += 1
        side, mss_index = sweep["side"], int(mss["index"])
        block = _external_sweep_poi_block(candles, sweep, mss, fvgs)
        if block is None:
            stage_counts["poi5_no_source_faithful_block_after_sweep"] += 1
            continue
        stage_counts["poi5_blocks"] += 1
        active_overlap = bool(block.get("fvg_active_overlap"))
        confluences = ["EXTERNAL_LIQUIDITY", "FIRST_SWING_CHOCH"]
        confluences.append("UNMITIGATED_OB_FVG_OVERLAP" if active_overlap else "MEAN_THRESHOLD")
        signal = _first_limit_retest_signal(
            candles, structure, bias, block, side,
            "POI5_EXTERNAL_SWEEP_MSS_RETEST",
            "EXTERNAL_LIQUIDITY_FIRST_SWING_CHOCH_SOURCE_FAITHFUL_POI_RETEST",
            mss_index + 1, retest_wait, stop_extreme=sweep["extreme"],
            min_rr=min_rr, confluences=confluences,
            reject_counts=module_rejections["POI5_EXTERNAL_SWEEP_MSS_RETEST"],
        )
        if signal:
            signal.update({
                "external_sweep_index": int(sweep["index"]),
                "external_pool": sweep["source"],
                "external_pool_level": sweep["level"],
                "mss_index": mss_index,
                "mss_swing_index": mss["swing_index"],
                "block_source_start_index": block["source_index"],
                "block_source_end_index": block["source_end_index"],
            })
            add(signal)
            stage_counts["poi5_signals"] += 1

    # Separate Lecture-5 countertrend external-sweep module:
    # against the parent trend, take only a small reversal toward the next
    # internal POI/swing; do not target the opposite daily external pool.
    stage_counts["poi5_countertrend_external_sweeps"] = len(countertrend_external_sweeps)
    internal_target_zones = obs + fvgs
    for sweep in countertrend_external_sweeps:
        mss = _first_external_sweep_choch(candles, structure, sweep, max_wait=sweep_wait)
        if mss is None:
            stage_counts["poi5_countertrend_first_swing_choch_not_found"] += 1
            continue
        stage_counts["poi5_countertrend_first_swing_choch"] += 1
        side, mss_index = sweep["side"], int(mss["index"])
        block = _external_sweep_poi_block(candles, sweep, mss, fvgs)
        if block is None:
            stage_counts["poi5_countertrend_no_source_faithful_block"] += 1
            continue
        stage_counts["poi5_countertrend_blocks"] += 1
        confluences = [
            "EXTERNAL_LIQUIDITY", "COUNTERTREND_FIRST_SWING_CHOCH",
            "INTERNAL_TARGET_ONLY",
            "UNMITIGATED_OB_FVG_OVERLAP" if block.get("fvg_active_overlap") else "MEAN_THRESHOLD",
        ]
        signal = _first_limit_retest_signal(
            candles, structure, bias, block, side,
            "POI5_EXTERNAL_COUNTERTREND_MSS_RETEST",
            "EXTERNAL_SWEEP_COUNTERTREND_FIRST_SWING_CHOCH_INTERNAL_POI",
            mss_index + 1, retest_wait, stop_extreme=sweep["extreme"],
            min_rr=min_rr, confluences=confluences,
            reject_counts=module_rejections["POI5_EXTERNAL_COUNTERTREND_MSS_RETEST"],
            countertrend=True, internal_target_zones=internal_target_zones,
        )
        if signal:
            signal.update({
                "external_sweep_index": int(sweep["index"]),
                "external_pool": sweep["source"],
                "external_pool_level": sweep["level"],
                "mss_index": mss_index,
                "mss_swing_index": mss["swing_index"],
                "block_source_start_index": block["source_index"],
                "block_source_end_index": block["source_end_index"],
                "countertrend": True,
            })
            add(signal)
            stage_counts["poi5_countertrend_signals"] += 1

    # Experimental proxy: raw 15m POI touch -> first 5m swing MSS -> FVG retest.
    # Kept for comparison; it does not require the parent 15m candle to reject first.
    htf_ltf_signals, htf_ltf_diagnostics = _find_htf_ltf_mss_fvg_signals(
        candles, structure, bias, fvgs,
        min_rr=min_rr,
        sweep_wait=sweep_wait,
        retest_wait=retest_wait,
        poi_wait=24 * 60 // int(round((int(candles[1]["t"]) - int(candles[0]["t"])) / 60000)),
    )
    for signal in htf_ltf_signals:
        add(signal)
    stage_counts.update(htf_ltf_diagnostics)

    # BTC hierarchy experiment: 4H direction -> 1H parent POI rejection ->
    # first 5m swing MSS -> 5m FVG midpoint limit. Separate from the proxy above.
    h1_ltf_signals, h1_ltf_diagnostics = _find_1h_rejection_5m_mss_fvg_limit_signals(
        candles, structure, bias, fvgs,
        min_rr=min_rr,
        mss_wait=sweep_wait,
        retest_wait=retest_wait,
        poi_wait_hours=24,
    )
    for signal in h1_ltf_signals:
        add(signal)
    stage_counts.update(h1_ltf_diagnostics)

    diagnostics = {
        "module_candidate_counts": dict(module_counts),
        "module_rejection_counts": {
            name: dict(counts) for name, counts in module_rejections.items()
        },
        "stage_counts": dict(stage_counts),
        "fvg_count": len(fvgs), "bpr_count": len(bprs), "ob_count": len(obs),
        "aob_count": sum(1 for x in obs if x["kind"] == "AOB"),
        "mitigation_count": len(mitigation), "breaker_count": len(breakers),
        "rejection_block_count": len(rejection_blocks), "reclaim_block_count": len(reclaim_blocks),
        "equal_liquidity_pool_count": len(detect_equal_liquidity_pools(candles, structure)),
        "idm_event_count": len(idm_events), "liquidity_sweep_count": len(sweeps),
        "structure_event_count": len(structure["events"]),
    }
    return signals, diagnostics


def find_smc_signals(candles, min_rr=1.5, max_wait=24, retest_wait=32):
    """HTF bias + liquidity sweep + LTF CHoCH + overlapping OB/FVG retest."""
    validate_candles(candles)
    structure = map_structure(candles)
    bias = build_bias_context(candles)
    sweeps = detect_liquidity_sweeps(candles, structure, bias)
    sweep_at = defaultdict(list)
    for s in sweeps: sweep_at[s["index"]].append(s)
    fvgs = detect_fvgs(candles)
    fvg_at = defaultdict(list)
    for z in fvgs: fvg_at[z["created_index"]].append(z)
    obs = detect_order_blocks(candles, structure, fvgs)
    ob_at = defaultdict(list)
    for z in obs: ob_at[z["created_index"]].append(z)
    events_at = structure["events_at"]
    atr = atr_series(candles)
    signals, pending, active, consumed = [], [], [], set()

    for i, bar in enumerate(candles):
        for s in sweep_at.get(i, []):
            key = (s["index"], s["side"], s["source"], s["level"])
            if key not in consumed:
                pending.append({**s, "key": key, "expiry": i + max_wait,
                                "choch_index": None, "completed": False})
                consumed.add(key)

        for p in pending:
            if p["completed"] or p["choch_index"] is not None or i > p["expiry"]:
                continue
            wanted = "CHOCH_UP" if p["side"] == "LONG" else "CHOCH_DOWN"
            match = next((e for e in events_at.get(i, []) if e["kind"] == wanted), None)
            if match:
                p["choch_index"], p["choch_level"] = i, match["level"]

        still_pending = []
        for p in pending:
            if p["completed"]:
                continue
            if p["choch_index"] is not None and p["choch_index"] <= i <= p["choch_index"] + 4:
                matched = False
                for f in fvg_at.get(i, []):
                    if f["side"] != p["side"]:
                        continue
                    for ob in ob_at.get(i, []):
                        if ob["side"] != p["side"]:
                            continue
                        zone = _overlap(f, ob)
                        if zone:
                            active.append({
                                **p, "zone_low": zone[0], "zone_high": zone[1],
                                "zone_mid": (zone[0] + zone[1]) / 2,
                                "created_index": i, "ob": ob, "fvg": f,
                                "retest_expiry": i + retest_wait,
                            })
                            p["completed"], matched = True, True
                            break
                    if matched: break
            if not p["completed"] and i <= p["expiry"]:
                still_pending.append(p)
        pending = still_pending

        remaining = []
        for a in active:
            if i <= a["created_index"]:
                remaining.append(a)
                continue
            if i > a["retest_expiry"]:
                continue
            side = a["side"]
            entry_limit = a["zone_mid"]
            # A resting limit is assumed to have been placed after CHoCH and before
            # the retest; require the retest candle to trade through the midpoint.
            touched = _v(bar, "l") <= entry_limit <= _v(bar, "h")
            confirmed = touched and (
                (_v(bar, "c") > a["zone_mid"] and _v(bar, "c") > _v(bar, "o"))
                if side == "LONG" else
                (_v(bar, "c") < a["zone_mid"] and _v(bar, "c") < _v(bar, "o"))
            )
            if not confirmed or atr[i] is None:
                remaining.append(a)
                continue
            buffer = 0.10 * atr[i]
            stop = (min(a["zone_low"], a["extreme"]) - buffer) if side == "LONG" else (
                max(a["zone_high"], a["extreme"]) + buffer)
            ctx = bias["contexts"][i]
            candidates = []
            if side == "LONG":
                candidates.extend(x for x in (ctx.get("pdh"), ctx.get("dealing_range_high"))
                                  if x is not None and x > _v(bar, "c"))
                candidates.extend(p["price"] for p in structure["short_highs"]
                                  if p["confirm_index"] < i and p["price"] > _v(bar, "c"))
                target = min(candidates) if candidates else None
                risk = entry_limit - stop
                reward = target - entry_limit if target is not None else 0
            else:
                candidates.extend(x for x in (ctx.get("pdl"), ctx.get("dealing_range_low"))
                                  if x is not None and x < _v(bar, "c"))
                candidates.extend(p["price"] for p in structure["short_lows"]
                                  if p["confirm_index"] < i and p["price"] < _v(bar, "c"))
                target = max(candidates) if candidates else None
                risk = stop - entry_limit
                reward = entry_limit - target if target is not None else 0
            rr = reward / risk if risk > 0 else 0
            if target is not None and risk > 0 and rr >= min_rr:
                poi = "POI3_LAST_OB_BEFORE_CHOCH"
                if a["source"] in ("PDH", "PDL"):
                    poi = "EXTERNAL_LIQUIDITY_SWEEP_POI"
                elif a["source"] in ("SWING_HIGH", "SWING_LOW"):
                    poi = "INTERNAL_LIQUIDITY_SWEEP_POI"
                signals.append({
                    "signal_index": i, "side": side, "entry_reference": entry_limit,
                    "entry_mode": "NEXT_OPEN_AFTER_REJECTION",
                    "confirmation_close": _v(bar, "c"),
                    "stop": stop, "target": target, "planned_rr": round(rr, 3),
                    "zone": [a["zone_low"], a["zone_high"]], "poi_module": poi,
                    "setup": "HTF_BIAS_SWEEP_CHOCH_OB_FVG_RETEST",
                    "liquidity_source": a["source"], "liquidity_level": a["level"],
                    "sweep_index": a["index"], "choch_index": a["choch_index"],
                    "ob_source_index": a["ob"]["source_index"],
                    "fvg_created_index": a["fvg"]["created_index"],
                    "premium_discount": ctx.get("premium_discount"), "bias": ctx.get("bias"),
                })
            # A touched retest is consumed even if it fails the RR gate.
        active = remaining

    return signals


def _simulate(candles, signals, fee_bps=5.0, slippage_bps=2.0, max_hold=96,
              start_index=0, end_index=None, min_rr=1.5):
    by_index = {}
    for signal in sorted(signals, key=lambda x: -float(x.get("planned_rr", 0))):
        by_index.setdefault(signal["signal_index"], signal)
    explicit_segment = end_index is not None
    end_index = min(len(candles), end_index if end_index is not None else len(candles))
    i = max(0, start_index)
    trades = []
    cost_rate = 2 * (fee_bps + slippage_bps) / 10000
    while i < end_index - 1:
        s = by_index.get(i)
        if not s:
            i += 1
            continue
        limit_entry = s.get("entry_mode") == "LIMIT_POI_MID"
        if limit_entry:
            entry_i = i
            limit_price = float(s["entry_limit"])
            entry_bar = candles[entry_i]
            opening = _v(entry_bar, "o")
            crossed = _v(entry_bar, "l") <= limit_price <= _v(entry_bar, "h")
            opened_through = (
                opening <= limit_price if s["side"] == "LONG"
                else opening >= limit_price
            )
            if not (crossed or opened_through):
                i += 1
                continue
            # A resting limit filled at a better opening price when the market
            # gaps through the order. Otherwise it fills at the limit.
            entry = (
                min(limit_price, opening) if s["side"] == "LONG"
                else max(limit_price, opening)
            )
        else:
            entry_i = i + 1
            entry = _v(candles[entry_i], "o")
        # Do not force-close a position early at a train/validation/test boundary.
        # Require the full holding horizon to fit inside the current segment.
        if explicit_segment and entry_i + max_hold >= end_index:
            i += 1
            continue
        stop, target, side = s["stop"], s["target"], s["side"]
        risk = entry - stop if side == "LONG" else stop - entry
        reward = target - entry if side == "LONG" else entry - target
        # Costs are deducted from realised R; do not reject a setup merely because
        # its estimated costs exceed an arbitrary fraction of initial risk.
        if risk <= 0 or reward <= 0 or reward / risk < min_rr:
            i += 1
            continue
        exit_i = min(entry_i + max_hold, end_index - 1)
        exit_price, outcome = _v(candles[exit_i], "c"), "TIME"
        for j in range(entry_i, exit_i + 1):
            c = candles[j]
            stop_hit = _v(c, "l") <= stop if side == "LONG" else _v(c, "h") >= stop
            target_hit = _v(c, "h") >= target if side == "LONG" else _v(c, "l") <= target
            if stop_hit:
                opening = _v(c, "o")
                exit_price = min(opening, stop) if side == "LONG" else max(opening, stop)
                exit_i, outcome = j, "LOSS"
                break
            # The limit may have filled at any point within its trigger candle.
            # Without tick sequencing, a target hit on that same candle could
            # have occurred before the fill; ignore same-bar profit, but retain
            # a same-bar stop as the conservative adverse-path assumption.
            if limit_entry and j == entry_i:
                continue
            if target_hit:
                exit_price, exit_i, outcome = target, j, "WIN"
                break
        direction = 1 if side == "LONG" else -1
        gross_r = direction * (exit_price - entry) / risk
        net_r = gross_r - cost_rate * entry / risk
        gross_return = direction * (exit_price - entry) / entry
        net_pct = (gross_return - cost_rate) * 100
        notional = 10000.0
        risk_notional = min(100.0 / max(risk / entry, 1e-12), 10000.0)
        trades.append({
            **{k: s[k] for k in ("side", "setup", "poi_module", "liquidity_source", "bias")},
            "direction_reversed": bool(s.get("direction_reversed", False)),
            "direction_reversed_from": s.get("direction_reversed_from"),
            "block_type": s.get("block_type"),
            "confluences": "|".join(s.get("confluences", [])),
            **{key: s.get(key) for key in (
                "fractal_alignment_score", "fractal_frames_available",
                "fractal_trend_signature", "fractal_aligned",
                "daily_narrative_side", "daily_narrative_reason", "narrative_aligned",
                "narrative_destination_type", "narrative_destination_level",
                "parent_timeframe_context_aligned", "hierarchical_context_state",
                "hierarchy_countertrend_frames", "hierarchy_aligned_frames",
                "timeframe_hierarchy_signature",
                "ote_aligned", "ote_proxy_source", "lecture_1_11_context_aligned",
            )},
            **{key: s.get(key) for key in (
                "idm_index", "idm_level", "sweep_index", "external_sweep_index",
                "external_pool", "external_pool_level", "mss_index", "mss_swing_index",
                "block_source_start_index", "htf_poi_type", "htf_poi_created_index",
                "htf_poi_source_index", "htf_poi_touch_index", "ltf_mss_index",
                "ltf_mss_swing_index", "ltf_fvg_created_index",
                "zone_created_index", "zone_source_index",
            )},
            "entry_mode": s.get("entry_mode", "NEXT_OPEN"),
            "entry_time": int(candles[entry_i]["t"]), "exit_time": int(candles[exit_i]["t"]),
            "entry": round(entry, 2), "stop": round(stop, 2), "target": round(target, 2),
            "exit": round(exit_price, 2), "outcome": outcome,
            "gross_r": round(gross_r, 4), "net_r": round(net_r, 4),
            "net_return_pct": round(net_pct, 5), "entry_rr": round(reward / risk, 3),
            "fixed_1000_inr": {
                "position_notional_inr": 1000.0,
                "gross_pnl_inr": round(1000.0 * gross_return, 2),
                "fees_slippage_inr": round(1000.0 * cost_rate, 2),
                "net_pnl_inr": round(1000.0 * (gross_return - cost_rate), 2),
            },
            "fixed_10000_inr": {
                "position_notional_inr": notional,
                "gross_pnl_inr": round(notional * gross_return, 2),
                "fees_slippage_inr": round(notional * cost_rate, 2),
                "net_pnl_inr": round(notional * (gross_return - cost_rate), 2),
            },
            "risk_100_inr_model": {
                "risk_budget_inr": 100.0, "position_notional_inr": round(risk_notional, 2),
                "net_pnl_inr": round(risk_notional * (gross_return - cost_rate), 2),
                "notional_cap_inr": 10000.0,
            },
        })
        i = exit_i + 1
    return trades


def audit_signal_fills(candles, signals, fee_bps=5.0, slippage_bps=2.0):
    """Explain fill eligibility using the signal's declared entry model."""
    cost_rate = 2 * (fee_bps + slippage_bps) / 10000
    counts = defaultdict(int)
    rows = []
    cost_r_values = []
    actual_rr_values = []
    for s in signals:
        i = int(s["signal_index"])
        if s.get("entry_mode") == "LIMIT_POI_MID":
            entry_i = i
            limit_price = float(s["entry_limit"])
            bar = candles[entry_i]
            opening = _v(bar, "o")
            crossed = _v(bar, "l") <= limit_price <= _v(bar, "h")
            opened_through = (
                opening <= limit_price if s["side"] == "LONG"
                else opening >= limit_price
            )
            if crossed or opened_through:
                entry = (
                    min(limit_price, opening) if s["side"] == "LONG"
                    else max(limit_price, opening)
                )
            else:
                entry = None
        elif i + 1 < len(candles):
            entry_i = i + 1
            entry = _v(candles[entry_i], "o")
        else:
            entry_i = None
            entry = None
        risk = reward = actual_rr = cost_r = None
        if entry_i is None:
            reason = "no_entry_bar"
        elif entry is None:
            reason = "limit_not_touched"
        else:
            stop, target, side = float(s["stop"]), float(s["target"]), s["side"]
            risk = entry - stop if side == "LONG" else stop - entry
            reward = target - entry if side == "LONG" else entry - target
            if risk <= 0 or reward <= 0:
                reason, actual_rr, cost_r = "entry_invalidated_setup", None, None
            else:
                actual_rr = reward / risk
                cost_r = cost_rate * entry / risk
                actual_rr_values.append(actual_rr)
                cost_r_values.append(cost_r)
                if actual_rr < 1.5:
                    reason = "actual_entry_rr_below_1_5"
                elif cost_r > 0.25:
                    reason = "eligible_high_cost"
                else:
                    reason = "eligible"
        counts[reason] += 1
        rows.append({
            "signal_index": i, "side": s["side"], "poi_module": s["poi_module"],
            "planned_rr_at_signal_close": s["planned_rr"],
            "entry_mode": s.get("entry_mode", "NEXT_OPEN"),
            "entry_price": round(entry, 2) if entry is not None else None,
            "actual_rr_at_entry": round(actual_rr, 3) if actual_rr is not None else None,
            "estimated_cost_R": round(cost_r, 3) if cost_r is not None else None,
            "decision": reason,
        })
    return {
        "candidate_signals": len(signals),
        "eligible_entries": counts.get("eligible", 0) + counts.get("eligible_high_cost", 0),
        "eligible_high_cost_entries": counts.get("eligible_high_cost", 0),
        "rejected_by_reason": dict(counts),
        "actual_entry_rr": {
            "min": round(min(actual_rr_values), 3) if actual_rr_values else None,
            "median": round(sorted(actual_rr_values)[len(actual_rr_values)//2], 3) if actual_rr_values else None,
            "max": round(max(actual_rr_values), 3) if actual_rr_values else None,
        },
        "estimated_cost_R": {
            "min": round(min(cost_r_values), 3) if cost_r_values else None,
            "median": round(sorted(cost_r_values)[len(cost_r_values)//2], 3) if cost_r_values else None,
            "max": round(max(cost_r_values), 3) if cost_r_values else None,
        },
        "details": rows,
    }


def _reverse_direction_signals(candles, signals):
    """Mirror each signal's stop/target around its actual modeled entry.

    This is a diagnostic only: it keeps the original signal time/context and
    asks what the opposite direction would have done with symmetric risk/reward.
    It is not a strategy recommendation or an optimisation step.
    """
    reversed_signals, skipped = [], 0
    for signal in signals:
        index = int(signal["signal_index"])
        limit_entry = signal.get("entry_mode") == "LIMIT_POI_MID"
        entry_index = index if limit_entry else index + 1
        if entry_index >= len(candles):
            skipped += 1
            continue
        entry = float(signal["entry_limit"]) if limit_entry else _v(candles[entry_index], "o")
        old_stop, old_target = float(signal["stop"]), float(signal["target"])
        side = signal["side"]
        if side == "LONG":
            risk, reward = entry - old_stop, old_target - entry
            new_side = "SHORT"
            new_stop, new_target = entry + risk, entry - reward
        elif side == "SHORT":
            risk, reward = old_stop - entry, entry - old_target
            new_side = "LONG"
            new_stop, new_target = entry - risk, entry + reward
        else:
            skipped += 1
            continue
        if risk <= 0 or reward <= 0:
            skipped += 1
            continue
        mirrored = {
            **signal,
            "side": new_side,
            "entry_reference": entry,
            "stop": new_stop,
            "target": new_target,
            "planned_rr": round(reward / risk, 3),
            "direction_reversed": True,
            "direction_reversed_from": side,
        }
        if limit_entry:
            mirrored["entry_limit"] = entry
        reversed_signals.append(mirrored)
    return reversed_signals, skipped


def _segment_results(candles, signals, segments, fee_bps, slippage_bps, max_hold=96):
    result = {}
    for name, (start_index, end_index) in segments.items():
        trades = _simulate(
            candles, signals, fee_bps, slippage_bps, max_hold=max_hold,
            start_index=start_index, end_index=end_index,
        )
        result[name] = {
            "start_index": start_index, "end_index": end_index,
            **_metrics(trades), "trade_records": trades,
        }
    return result


def run_backtest(candles, fee_bps=5.0, slippage_bps=2.0):
    validate_candles(candles)
    base_minutes = int(round((int(candles[1]["t"]) - int(candles[0]["t"])) / 60000))
    if base_minutes not in (5, 15):
        raise ValueError("Guardeer SMC research runner supports 5m or 15m execution")
    bars_per_15m = 15 // base_minutes
    sweep_wait_bars = 24 * bars_per_15m
    retest_wait_bars = 32 * bars_per_15m
    max_hold_bars = 96 * bars_per_15m  # keep the holding horizon at 24 hours
    signals, diagnostics = find_poi_module_signals(
        candles, sweep_wait=sweep_wait_bars, retest_wait=retest_wait_bars
    )
    n = len(candles)
    train_end, val_end = int(n * 0.60), int(n * 0.80)
    segments = {
        "research": (0, train_end),
        "validation": (train_end, val_end),
        "test": (val_end, n),
    }

    module_names = [
        "POI1_IDM_SWEEP", "POI2_FIRST_OB_BEYOND_IDM", "POI3_LAST_OB_BEFORE_CHOCH",
        "POI4_BOS_CHOCH_SWEEP", "POI5_EXTERNAL_SWEEP_MSS_RETEST",
        "ADV_AOB_RETEST", "ADV_MITIGATION_RETEST",
        "ADV_BREAKER_RETEST", "ADV_REJECTION_RETEST", "ADV_RECLAIM_RETEST",
        "POI_1H_REJECTION_5M_MSS_FVG_LIMIT",
        "POI5_EXTERNAL_COUNTERTREND_MSS_RETEST",
    ]
    by_module = {name: [] for name in module_names}
    for signal in signals:
        by_module.setdefault(signal["poi_module"], []).append(signal)

    # Ablation: compare every module with and without the Premium/Discount location
    # condition. HTF bias and compatible 4H structure remain mandatory in both.
    strategy_results = {}
    for module, module_signals in sorted(by_module.items()):
        pd_signals = [s for s in module_signals if s.get("pd_aligned")]
        hierarchy_signals = [
            s for s in module_signals if s.get("parent_timeframe_context_aligned")
        ]
        raw_segments = _segment_results(candles, module_signals, segments, fee_bps, slippage_bps, max_hold_bars)
        pd_segments = _segment_results(candles, pd_signals, segments, fee_bps, slippage_bps, max_hold_bars)
        hierarchy_segments = _segment_results(
            candles, hierarchy_signals, segments, fee_bps, slippage_bps, max_hold_bars
        )
        strategy_results[module] = {
            "candidate_signals": len(module_signals),
            "pd_aligned_signals": len(pd_signals),
            "pd_aligned_fraction_pct": round(100 * len(pd_signals) / len(module_signals), 2) if module_signals else 0.0,
            "segments": raw_segments,
            "trades": {name: raw_segments[name]["trade_records"] for name in segments},
            "fill_audit": audit_signal_fills(candles, module_signals, fee_bps, slippage_bps),
            "pd_aligned": {
                "candidate_signals": len(pd_signals),
                "segments": pd_segments,
                "trades": {name: pd_segments[name]["trade_records"] for name in segments},
                "fill_audit": audit_signal_fills(candles, pd_signals, fee_bps, slippage_bps),
            },
            "hierarchical_context_aligned": {
                "candidate_signals": len(hierarchy_signals),
                "segments": hierarchy_segments,
                "trades": {name: hierarchy_segments[name]["trade_records"] for name in segments},
                "fill_audit": audit_signal_fills(candles, hierarchy_signals, fee_bps, slippage_bps),
            },
        }

    # Fixed one-position signal arbitration. The rule is identical in raw and
    # PD-filtered variants; no test-segment metric selects the priority.
    priority = [
        "POI1_IDM_SWEEP", "POI5_EXTERNAL_SWEEP_MSS_RETEST",
        "POI4_BOS_CHOCH_SWEEP", "POI2_FIRST_OB_BEYOND_IDM",
        "POI3_LAST_OB_BEFORE_CHOCH", "POI_1H_REJECTION_5M_MSS_FVG_LIMIT",
        "POI5_EXTERNAL_COUNTERTREND_MSS_RETEST",
        "ADV_RECLAIM_RETEST", "ADV_BREAKER_RETEST",
        "ADV_MITIGATION_RETEST", "ADV_REJECTION_RETEST", "ADV_AOB_RETEST",
    ]
    rank = {name: i for i, name in enumerate(priority)}

    def arbitrate(source):
        chosen, seen = [], set()
        for signal in sorted(source, key=lambda x: (x["signal_index"], rank.get(x["poi_module"], 999))):
            if signal["signal_index"] in seen:
                continue
            chosen.append(signal)
            seen.add(signal["signal_index"])
        return chosen

    selected = arbitrate(signals)
    pd_selected = arbitrate([s for s in signals if s.get("pd_aligned")])
    hierarchy_selected = arbitrate([
        s for s in signals if s.get("parent_timeframe_context_aligned")
    ])
    combined = _segment_results(candles, selected, segments, fee_bps, slippage_bps, max_hold_bars)
    pd_combined = _segment_results(candles, pd_selected, segments, fee_bps, slippage_bps, max_hold_bars)
    hierarchy_combined = _segment_results(
        candles, hierarchy_selected, segments, fee_bps, slippage_bps, max_hold_bars
    )

    # Direction-reversal diagnostic: same signal timestamps and costs, but
    # stops/targets are mirrored around the actual modeled entry price.
    reversed_selected, reversed_skipped = _reverse_direction_signals(candles, selected)
    reversed_combined = _segment_results(
        candles, reversed_selected, segments, fee_bps, slippage_bps, max_hold_bars
    )

    fee_sensitivity = {}
    pd_fee_sensitivity = {}
    for fee in (2.0, 5.0, 10.0):
        fee_sensitivity[f"{fee:g}_bps_fee_per_side"] = _metrics(_simulate(
            candles, selected, fee_bps=fee, slippage_bps=slippage_bps,
            max_hold=max_hold_bars, start_index=val_end, end_index=n,
        ))
        pd_fee_sensitivity[f"{fee:g}_bps_fee_per_side"] = _metrics(_simulate(
            candles, pd_selected, fee_bps=fee, slippage_bps=slippage_bps,
            max_hold=max_hold_bars, start_index=val_end, end_index=n,
        ))

    return {
        "engine": "guardeer_smc_v2_3_mtf_direction_diagnostics",
        "symbol": "BTCUSDT", "timeframe": f"{base_minutes}m", "execution_minutes": base_minutes,
        "candles": n,
        "signals": len(signals), "selected_portfolio_signals": len(selected),
        "pd_aligned_signals": sum(1 for s in signals if s.get("pd_aligned")),
        "pd_filtered_portfolio_signals": len(pd_selected),
        "hierarchical_context_aligned_signals": sum(
            1 for s in signals if s.get("parent_timeframe_context_aligned")
        ),
        "hierarchical_context_aligned_portfolio_signals": len(hierarchy_selected),
        "diagnostics": diagnostics,
        "fill_audit": audit_signal_fills(candles, selected, fee_bps, slippage_bps),
        "pd_filtered_fill_audit": audit_signal_fills(candles, pd_selected, fee_bps, slippage_bps),
        "hierarchical_context_aligned_fill_audit": audit_signal_fills(
            candles, hierarchy_selected, fee_bps, slippage_bps
        ),
        "fee_sensitivity_test_segment": fee_sensitivity,
        "pd_filtered_fee_sensitivity_test_segment": pd_fee_sensitivity,
        "data_start_utc": datetime.fromtimestamp(int(candles[0]["t"]) / 1000, timezone.utc).isoformat(),
        "data_end_utc": datetime.fromtimestamp(int(candles[-1]["close_t"]) / 1000, timezone.utc).isoformat(),
        "fee_bps_per_side": fee_bps, "slippage_bps_per_side": slippage_bps,
        "entry": (
            f"POI retest/rejection is confirmed at candle close and executes at the next {base_minutes}M open; "
            "no retrospective midpoint fill. Sweep POIs also execute next execution-bar open; "
            "the 5M variant additionally evaluates the 15M POI -> first 5M swing MSS -> 5M FVG retest."
        ),
        "max_hold_bars": max_hold_bars, "max_hold_hours": 24, "minimum_rr": 1.5,
        "portfolio_selection_priority": priority,
        "segments": {
            name: {k: v for k, v in combined[name].items() if k != "trade_records"}
            for name in segments
        },
        "pd_filtered_segments": {
            name: {k: v for k, v in pd_combined[name].items() if k != "trade_records"}
            for name in segments
        },
        "trades": {name: combined[name]["trade_records"] for name in segments},
        "pd_filtered_trades": {name: pd_combined[name]["trade_records"] for name in segments},
        "hierarchical_context_aligned_segments": {
            name: {k: v for k, v in hierarchy_combined[name].items() if k != "trade_records"}
            for name in segments
        },
        "hierarchical_context_aligned_trades": {
            name: hierarchy_combined[name]["trade_records"] for name in segments
        },
        "direction_reversal_diagnostic": {
            "signals": len(reversed_selected),
            "skipped_invalid_mirrors": reversed_skipped,
            "segments": {
                name: {k: v for k, v in reversed_combined[name].items() if k != "trade_records"}
                for name in segments
            },
            "trades": {
                name: reversed_combined[name]["trade_records"] for name in segments
            },
            "method": "same selected signal timestamps; side flipped; stop/target distances mirrored around actual next-open or limit entry; same fees, slippage and stop-first rules",
        },
        "strategies": strategy_results,
        "signal_sample": selected[-150:],
        "limitations": [
            "Guardeer-inspired mechanical approximation; discretionary visual judgement is not fully reproducible from OHLCV.",
            "Four Lecture 6 POIs, a separate Lecture 5 external-sweep/first-swing-CHoCH module, and five Lecture 7 advanced block modules are independently evaluated.",
            "Premium/Discount is reported as an ablation: raw entries retain HTF bias and 4H alignment; a second portfolio requires discount for longs and premium for shorts.",
            "Lecture 11 parent-timeframe alignment is a separate ablation; lower-timeframe counter-trend labels are recorded as nested pullback context, not automatic HTF reversals.",
            "Mitigation/Breaker/Reclaim are mechanical approximations that need full-video visual validation.",
            "EQH/EQL pools require two confirmed near-equal swings; external PDH/PDL/EQH/EQL sweeps can trigger the Lecture 5 first-swing CHoCH module. BPR is opposing-FVG overlap; volume imbalance and Last Line of Defence remain contextual.",
            "5M and 15M executions are compared as separate timeframe runs; the 5M run enables the 15M POI -> 5M first-swing MSS -> 5M FVG retest model. 1M refinement remains untested.",
            "The direction-reversal result is a diagnostic only: it mirrors the original trade geometry and does not establish that contrarian trading is an independent strategy.",
            "Binance BTCUSDT spot OHLCV only; no Delta futures funding, mark price, leverage or liquidation model.",
            "Costs are deducted from each trade and fee sensitivity is reported separately.",
            "Chronological 60/20/20 segments are diagnostics, not proof of a persistent edge.",
        ],
    }
