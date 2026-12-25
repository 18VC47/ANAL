"""Rule-based Guardeer-inspired SMC research engine.

Causality:
- A three-candle pivot is available only after its right candle closes.
- HTF bars are mapped only after the complete UTC period has closed.
- Signals use completed execution candles; fills occur at the next bar open.
- No optimisation or probability claims are embedded in this v1.
"""
from __future__ import annotations

from bisect import bisect_right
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
    used_highs, used_lows = set(), set()
    latest_ith = latest_itl = None
    awaiting_idm = None
    last_break_direction = None

    for i, bar in enumerate(candles):
        active_highs.extend(high_at.get(i, []))
        active_lows.extend(low_at.get(i, []))
        if ith_at.get(i): latest_ith = ith_at[i][-1]
        if itl_at.get(i): latest_itl = itl_at[i][-1]
        trend = _trend_from_swings(active_highs, active_lows)
        close = _v(bar, "c")

        if active_highs:
            p = active_highs[-1]
            if close > p["price"] and p["index"] not in used_highs:
                kind = "CHOCH_UP" if trend in ("BEARISH", "NEUTRAL") else "BOS_UP"
                event = {"kind": kind, "index": i, "level": p["price"],
                         "swing_index": p["index"], "side": "LONG"}
                events.append(event); events_at[i].append(event); used_highs.add(p["index"])
                awaiting_idm, last_break_direction = "LOW", "LONG"

        if active_lows:
            p = active_lows[-1]
            if close < p["price"] and p["index"] not in used_lows:
                kind = "CHOCH_DOWN" if trend in ("BULLISH", "NEUTRAL") else "BOS_DOWN"
                event = {"kind": kind, "index": i, "level": p["price"],
                         "swing_index": p["index"], "side": "SHORT"}
                events.append(event); events_at[i].append(event); used_lows.add(p["index"])
                awaiting_idm, last_break_direction = "HIGH", "SHORT"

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


def detect_order_blocks(candles, structure=None, fvg_zones=None, atr_period=14):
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


def detect_rejection_blocks(candles, structure=None, wick_body_ratio=1.5):
    """Candidate wick POIs with a confirmed 3-candle pivot and 50% wick level."""
    structure = structure or map_structure(candles)
    atr = atr_series(candles)
    zones = []
    for p in structure["short_highs"] + structure["short_lows"]:
        i, c = p["index"], candles[p["index"]]
        body = max(abs(_v(c, "c") - _v(c, "o")), 1e-12)
        upper = _v(c, "h") - max(_v(c, "o"), _v(c, "c"))
        lower = min(_v(c, "o"), _v(c, "c")) - _v(c, "l")
        if p["kind"] == "STH" and upper >= wick_body_ratio * body and (atr[i] is None or upper >= 0.15 * atr[i]):
            lo = max(_v(c, "o"), _v(c, "c"))
            zones.append({"kind": "REJECTION", "side": "SHORT", "low": lo, "high": _v(c, "h"),
                          "mid": (lo + _v(c, "h")) / 2, "created_index": p["confirm_index"],
                          "source_index": i, "wick_ratio": upper / body})
        if p["kind"] == "STL" and lower >= wick_body_ratio * body and (atr[i] is None or lower >= 0.15 * atr[i]):
            hi = min(_v(c, "o"), _v(c, "c"))
            zones.append({"kind": "REJECTION", "side": "LONG", "low": _v(c, "l"), "high": hi,
                          "mid": (_v(c, "l") + hi) / 2, "created_index": p["confirm_index"],
                          "source_index": i, "wick_ratio": lower / body})
    return zones


def detect_breaker_candidates(candles, order_blocks):
    """An OB closes through its far boundary; first held retest becomes a breaker."""
    results = []
    for ob in order_blocks:
        invalid = None
        for i in range(ob["created_index"] + 1, len(candles)):
            close = _v(candles[i], "c")
            if (close > ob["high"] if ob["side"] == "SHORT" else close < ob["low"]):
                invalid = i
                break
        if invalid is None:
            continue
        side = "LONG" if ob["side"] == "SHORT" else "SHORT"
        for i in range(invalid + 1, len(candles)):
            c = candles[i]
            touched = _v(c, "l") <= ob["high"] and _v(c, "h") >= ob["low"]
            held = _v(c, "c") > ob["high"] if side == "LONG" else _v(c, "c") < ob["low"]
            if touched and held:
                results.append({"kind": "BREAKER", "side": side, "low": ob["low"],
                                "high": ob["high"], "mid": ob["mid"], "created_index": i,
                                "source_index": ob["source_index"], "invalidated_index": invalid})
                break
    return results


def detect_mitigation_candidates(candles, structure=None, order_blocks=None):
    """Swing-failure continuation candidates; deliberately tagged as approximations."""
    structure = structure or map_structure(candles)
    order_blocks = order_blocks if order_blocks is not None else detect_order_blocks(candles, structure)
    events = structure["events"]
    results = []
    for pivot, side, break_kinds, wrong_side in (
        *((p, "LONG", ("BOS_UP", "CHOCH_UP"), lambda c, q: _v(c, "c") < q) for p in structure["short_lows"]),
        *((p, "SHORT", ("BOS_DOWN", "CHOCH_DOWN"), lambda c, q: _v(c, "c") > q) for p in structure["short_highs"]),
    ):
        following = [e for e in events if e["index"] > pivot["confirm_index"] and e["kind"] in break_kinds]
        if not following:
            continue
        event = following[0]
        if any(wrong_side(candles[k], pivot["price"]) for k in range(pivot["confirm_index"], event["index"])):
            continue
        candidates = [o for o in order_blocks if o["side"] == side and
                      pivot["confirm_index"] <= o["created_index"] <= event["index"]]
        if candidates:
            ob = candidates[-1]
            results.append({**ob, "kind": "MITIGATION", "created_index": event["index"],
                            "failed_swing_index": pivot["index"], "rule_status": "mechanical_candidate"})
    return results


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
            expected, end = 16, key + 4 * 3600 * 1000
        elif timeframe == "1d":
            expected, end = 96, key + 24 * 3600 * 1000
        elif timeframe == "1w":
            expected, end = 7 * 96, key + 7 * 24 * 3600 * 1000
        else:
            nxt = start.replace(year=start.year + (start.month == 12),
                                month=1 if start.month == 12 else start.month + 1)
            end = int(nxt.timestamp() * 1000)
            expected = int((end - key) // width)
        if b["_first_t"] == key and b["_count"] == expected and b["close_t"] == end - 1:
            b.pop("_count"); b.pop("_first_t")
            out.append(b)
    return out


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


def build_bias_context(candles):
    """Monthly/Weekly/Daily top-down context; maps only completed HTF bars."""
    h4 = aggregate_periods(candles, "4h")
    daily = aggregate_periods(candles, "1d")
    weekly = aggregate_periods(candles, "1w")
    monthly = aggregate_periods(candles, "1mo")
    maps = {name: _mapped(src, candles) for name, src in
            (("h4", h4), ("daily", daily), ("weekly", weekly), ("monthly", monthly))}
    # Compute 4H structure once, not once per execution candle.
    h4_structure = map_structure(h4) if len(h4) >= 5 else None
    contexts = []
    for i, c in enumerate(candles):
        di, wi, mi, hi = maps["daily"][i], maps["weekly"][i], maps["monthly"][i], maps["h4"][i]
        if min(di, wi, mi, hi) < 0:
            contexts.append({"bias": "NEUTRAL", "reason": "HTF_WARMUP"})
            continue
        md, monthly_pattern = _price_path_direction(monthly[mi])
        wd, weekly_pattern = _price_path_direction(weekly[wi])
        dd, daily_reason = _daily_direction(daily, di)
        score = 2 * md + 2 * wd + dd
        bias = "BULLISH" if score >= 2 else "BEARISH" if score <= -2 else "NEUTRAL"
        sample = daily[max(0, di - 19):di + 1]
        range_high = max(_v(x, "h") for x in sample)
        range_low = min(_v(x, "l") for x in sample)
        eq = (range_high + range_low) / 2
        close = _v(c, "c")
        location = "DISCOUNT" if close < eq else "PREMIUM" if close > eq else "EQUILIBRIUM"
        h4_trend = h4_structure["snapshots"][hi]["trend"] if h4_structure else "NEUTRAL"
        contexts.append({
            "bias": bias, "score": score, "monthly_direction": md,
            "weekly_direction": wd, "daily_direction": dd, "daily_reason": daily_reason,
            "monthly_open": _v(monthly[mi], "o"), "weekly_open": _v(weekly[wi], "o"),
            "daily_open": _v(daily[di], "o"), "monthly_pattern": monthly_pattern,
            "weekly_pattern": weekly_pattern, "pdh": _v(daily[di], "h"),
            "pdl": _v(daily[di], "l"), "dealing_range_high": range_high,
            "dealing_range_low": range_low, "equilibrium": eq,
            "premium_discount": location, "h4_structure": h4_trend,
        })
    return {"contexts": contexts, "timeframes": {"4h": h4, "1d": daily, "1w": weekly, "1mo": monthly}}


def detect_liquidity_sweeps(candles, structure, bias_context):
    """Wick-through + close-back sweeps of previous-day and confirmed swing pools."""
    events = []
    high_at, low_at = defaultdict(list), defaultdict(list)
    for p in structure["short_highs"]: high_at[p["confirm_index"]].append(p)
    for p in structure["short_lows"]: low_at[p["confirm_index"]].append(p)
    known_highs, known_lows = [], []
    for i, c in enumerate(candles):
        known_highs.extend(high_at.get(i, []))
        known_lows.extend(low_at.get(i, []))
        ctx = bias_context["contexts"][i]
        if ctx.get("bias") == "NEUTRAL":
            continue
        candidates = []
        if ctx.get("pdh") is not None and _v(c, "h") > ctx["pdh"] and _v(c, "c") < ctx["pdh"]:
            candidates.append(("BSL", ctx["pdh"], "PDH", None))
        if ctx.get("pdl") is not None and _v(c, "l") < ctx["pdl"] and _v(c, "c") > ctx["pdl"]:
            candidates.append(("SSL", ctx["pdl"], "PDL", None))
        for p in reversed(known_highs[-12:]):
            if p["confirm_index"] < i and _v(c, "h") > p["price"] and _v(c, "c") < p["price"]:
                candidates.append(("BSL", p["price"], "SWING_HIGH", p["index"]))
                break
        for p in reversed(known_lows[-12:]):
            if p["confirm_index"] < i and _v(c, "l") < p["price"] and _v(c, "c") > p["price"]:
                candidates.append(("SSL", p["price"], "SWING_LOW", p["index"]))
                break
        for pool, level, source, swing_index in candidates:
            side = "LONG" if pool == "SSL" else "SHORT"
            aligned = (side == "LONG" and ctx["bias"] == "BULLISH") or (side == "SHORT" and ctx["bias"] == "BEARISH")
            if aligned:
                events.append({"index": i, "side": side, "pool": pool, "level": level,
                               "source": source, "swing_index": swing_index,
                               "extreme": _v(c, "l") if side == "LONG" else _v(c, "h")})
    return events


def _metrics(trades):
    wins = [t for t in trades if t["net_r"] > 0]
    losses = [t for t in trades if t["net_r"] <= 0]
    win_sum, loss_sum = sum(t["net_r"] for t in wins), abs(sum(t["net_r"] for t in losses))
    equity = peak = 1.0
    max_dd = 0.0
    for t in trades:
        equity *= max(0.0, 1 + t["net_return_pct"] / 100)
        peak = max(peak, equity)
        if peak:
            max_dd = max(max_dd, (peak - equity) / peak)
    return {
        "trades": len(trades), "wins": len(wins), "losses": len(losses),
        "win_rate_pct": round(100 * len(wins) / len(trades), 2) if trades else 0.0,
        "profit_factor": round(win_sum / loss_sum, 3) if loss_sum else (99.0 if wins else None),
        "expectancy_r": round(sum(t["net_r"] for t in trades) / len(trades), 4) if trades else 0.0,
        "total_net_r": round(sum(t["net_r"] for t in trades), 3),
        "net_return_pct": round((equity - 1) * 100, 2),
        "max_drawdown_pct": round(max_dd * 100, 2),
    }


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
                    "entry_mode": "LIMIT_POI_MID", "entry_limit": entry_limit,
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
              start_index=0, end_index=None):
    by_index = {s["signal_index"]: s for s in signals}
    end_index = min(len(candles), end_index if end_index is not None else len(candles))
    i = max(0, start_index)
    trades = []
    cost_rate = 2 * (fee_bps + slippage_bps) / 10000
    while i < end_index - 1:
        s = by_index.get(i)
        if not s:
            i += 1
            continue
        if s.get("entry_mode") == "LIMIT_POI_MID":
            entry_i = i
            entry = float(s["entry_limit"])
            if not (_v(candles[entry_i], "l") <= entry <= _v(candles[entry_i], "h")):
                i += 1
                continue
        else:
            entry_i = i + 1
            entry = _v(candles[entry_i], "o")
        stop, target, side = s["stop"], s["target"], s["side"]
        risk = entry - stop if side == "LONG" else stop - entry
        reward = target - entry if side == "LONG" else entry - target
        if risk <= 0 or reward <= 0 or reward / risk < 1.5 or cost_rate * entry / risk > 0.25:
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
            "entry_mode": s.get("entry_mode", "NEXT_OPEN"),
            "entry_time": int(candles[entry_i]["t"]), "exit_time": int(candles[exit_i]["t"]),
            "entry": round(entry, 2), "stop": round(stop, 2), "target": round(target, 2),
            "exit": round(exit_price, 2), "outcome": outcome,
            "gross_r": round(gross_r, 4), "net_r": round(net_r, 4),
            "net_return_pct": round(net_pct, 5), "entry_rr": round(reward / risk, 3),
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
            entry = float(s["entry_limit"])
        elif i + 1 < len(candles):
            entry_i = i + 1
            entry = _v(candles[entry_i], "o")
        else:
            entry_i = None
            entry = None
        risk = reward = actual_rr = cost_r = None
        if entry_i is None:
            reason = "no_entry_bar"
        elif not (_v(candles[entry_i], "l") <= entry <= _v(candles[entry_i], "h")):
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
                    reason = "round_trip_costs_above_0_25R"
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
        "eligible_entries": counts.get("eligible", 0),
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


def run_backtest(candles, fee_bps=5.0, slippage_bps=2.0):
    validate_candles(candles)
    signals = find_smc_signals(candles)
    fill_audit = audit_signal_fills(candles, signals, fee_bps, slippage_bps)
    n = len(candles)
    train_end, val_end = int(n * 0.60), int(n * 0.80)
    segments = {"research": (0, train_end), "validation": (train_end, val_end), "test": (val_end, n)}
    output = {}
    for name, (start, end) in segments.items():
        trades = _simulate(candles, signals, fee_bps, slippage_bps,
                           start_index=start, end_index=end)
        output[name] = {"metrics": _metrics(trades), "trades": trades}
    return {
        "engine": "guardeer_smc_v1_research", "symbol": "BTCUSDT", "timeframe": "15m",
        "candles": n, "signals": len(signals),
        "fill_audit": fill_audit,
        "data_start_utc": datetime.fromtimestamp(int(candles[0]["t"]) / 1000, timezone.utc).isoformat(),
        "data_end_utc": datetime.fromtimestamp(int(candles[-1]["close_t"]) / 1000, timezone.utc).isoformat(),
        "fee_bps_per_side": fee_bps, "slippage_bps_per_side": slippage_bps,
        "entry": "Next 15M candle open after completed signal candle; stop-first same-bar handling.",
        "max_hold_bars": 96,
        "segments": {name: {"start_index": a, "end_index": b, **output[name]["metrics"]}
                     for name, (a, b) in segments.items()},
        "trades": {name: output[name]["trades"] for name in output},
        "signal_sample": signals[-100:],
        "limitations": [
            "Guardeer-inspired mechanical approximation; not a verbatim recreation of discretionary chart judgement.",
            "v1 trades only HTF bias + liquidity sweep + CHoCH + overlapping OB/FVG retest.",
            "Four POI modules are not all independently activated; labels indicate observed setup context.",
            "Advanced block detectors are research labels, not separate live entry strategies yet.",
            "15M execution only; 1M/5M entry refinement remains future work.",
            "Spot OHLCV only; no futures funding, mark price, leverage or liquidation model.",
            "No parameter optimisation; chronological segments are diagnostics, not proof of edge.",
        ],
    }
