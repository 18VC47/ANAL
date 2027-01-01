#!/usr/bin/env python3
"""Refined, causal swing-to-swing POI backtest for BTCUSDT.

This version fixes POI lifecycle handling:
- Every POI is observed on every 5m candle, even while a trade is open.
- First touch consumes a POI regardless of current trend/setup state.
- A target POI is NOT consumed just because a trade selected it; it becomes
  unavailable only when price actually touches it or invalidates it.
- POIs cannot be traded on the same 5m bar in which their HTF confirmation closes.
- MSS break must occur after the execution-timeframe swing was confirmed.
- Entry fills at the next 5m open; RR is checked using that real simulated fill.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from research_market_data import fetch_history


def aggregate(candles, minutes):
    width = minutes * 60_000
    out = []
    current = None
    for c in candles:
        key = (int(c["t"]) // width) * width
        if current is None or current["t"] != key:
            if current is not None:
                current["close_t"] = current["t"] + width - 1
                out.append(current)
            current = {"t": key, "o": c["o"], "h": c["h"], "l": c["l"],
                       "c": c["c"], "v": c.get("v", 0.0)}
        else:
            current["h"] = max(current["h"], c["h"])
            current["l"] = min(current["l"], c["l"])
            current["c"] = c["c"]
            current["v"] += c.get("v", 0.0)
    if current is not None:
        current["close_t"] = current["t"] + width - 1
        out.append(current)
    return out


def confirmed_pivots(bars, left=2, right=2, source=""):
    """Five-bar swing; usable after both right candles close.

    The wick-to-body part of the swing candle is used as a mechanical S/R zone.
    A retest during the confirmation candles disqualifies that zone as fresh.
    """
    pivots = []
    for i in range(left, len(bars) - right):
        b = bars[i]
        lb = bars[i-left:i]
        rb = bars[i+1:i+right+1]
        confirm_t = rb[-1]["close_t"]
        if b["h"] > max(x["h"] for x in lb) and b["h"] >= max(x["h"] for x in rb):
            body_low = max(b["o"], b["c"])
            pre_touched = any(x["l"] <= b["h"] and x["h"] >= body_low for x in rb)
            if not pre_touched:
                pivots.append({
                    "kind": "supply", "pivot_i": i, "pivot_t": b["t"],
                    "confirm_t": confirm_t, "price": b["h"],
                    "low": body_low, "high": b["h"], "source": source,
                })
        if b["l"] < min(x["l"] for x in lb) and b["l"] <= min(x["l"] for x in rb):
            body_high = min(b["o"], b["c"])
            pre_touched = any(x["l"] <= body_high and x["h"] >= b["l"] for x in rb)
            if not pre_touched:
                pivots.append({
                    "kind": "demand", "pivot_i": i, "pivot_t": b["t"],
                    "confirm_t": confirm_t, "price": b["l"],
                    "low": b["l"], "high": body_high, "source": source,
                })
    return sorted(pivots, key=lambda x: (x["confirm_t"], x["pivot_t"]))


def atr(bars, period=14):
    out = [None] * len(bars)
    trs, prev_close = [], None
    for i, b in enumerate(bars):
        tr = b["h"] - b["l"]
        if prev_close is not None:
            tr = max(tr, abs(b["h"] - prev_close), abs(b["l"] - prev_close))
        trs.append(tr)
        if i >= period - 1:
            out[i] = sum(trs[i-period+1:i+1]) / period
        prev_close = b["c"]
    return out


def get_trend(htf_highs, htf_lows, high_times, low_times, ts):
    """Return strict 4H HH/HL or LH/LL direction and its recent swing strength."""
    hi_n = bisect.bisect_right(high_times, ts)
    lo_n = bisect.bisect_right(low_times, ts)
    if hi_n < 2 or lo_n < 2:
        return 0, 0.0, None, None
    h0, h1 = htf_highs[hi_n-2], htf_highs[hi_n-1]
    l0, l1 = htf_lows[lo_n-2], htf_lows[lo_n-1]
    if h1["price"] < h0["price"] and l1["price"] < l0["price"]:
        direction = -1
    elif h1["price"] > h0["price"] and l1["price"] > l0["price"]:
        direction = 1
    else:
        direction = 0
    strength = 0.5 * (
        abs(h1["price"] - h0["price"]) / max(abs(h0["price"]), 1e-9)
        + abs(l1["price"] - l0["price"]) / max(abs(l0["price"]), 1e-9)
    ) * 100.0
    return direction, strength, (h0, h1), (l0, l1)


def update_zone_lifecycle(active, bar, invalidated):
    """Consume the first touch/invalidation of every known POI, independent of bias."""
    touched_now = []
    still_active = []
    for z in active:
        zid = z["id"]
        if zid in invalidated or z.get("touched"):
            continue
        # A POI only becomes tradable/trackable on the first full 5m candle
        # whose open is AFTER the HTF confirmation candle has closed.
        if bar["t"] <= z["confirm_t"]:
            still_active.append(z)
            continue
        breached = (
            (z["kind"] == "demand" and (bar["o"] < z["low"] or bar["c"] < z["low"]))
            or (z["kind"] == "supply" and (bar["o"] > z["high"] or bar["c"] > z["high"]))
        )
        if breached:
            invalidated.add(zid)
            continue
        if bar["l"] <= z["high"] and bar["h"] >= z["low"]:
            z["touched"] = True
            touched_now.append(z)
        else:
            still_active.append(z)
    return still_active, touched_now


def mss_break_after_pivot_confirmed(side, pivot, previous_bar, current_bar, touch_t):
    """A real close-cross after the execution swing is confirmed and after POI touch."""
    if pivot["pivot_t"] <= touch_t or pivot["confirm_t"] > previous_bar["close_t"]:
        return False
    if side == "LONG":
        return previous_bar["c"] <= pivot["price"] < current_bar["c"]
    return previous_bar["c"] >= pivot["price"] > current_bar["c"]


def _target_zone(all_zones, side, price, now, invalidated):
    """Nearest known, forward, still-unmitigated opposing POI."""
    wanted = "supply" if side == "LONG" else "demand"
    choices = []
    for z in all_zones:
        if z["kind"] != wanted or z["confirm_t"] >= now:
            continue
        if z.get("touched") or z["id"] in invalidated:
            continue
        level = z["low"] if side == "LONG" else z["high"]
        if side == "LONG" and level > price:
            choices.append((level - price, level, z["id"]))
        elif side == "SHORT" and level < price:
            choices.append((price - level, level, z["id"]))
    return min(choices, default=None, key=lambda q: q[0])


def _metrics(trades):
    wins = [t for t in trades if t["net_r"] > 0]
    losses = [t for t in trades if t["net_r"] <= 0]
    gp = sum(t["net_r"] for t in wins)
    gl = abs(sum(t["net_r"] for t in losses))
    equity = peak = 1.0
    max_dd = 0.0
    for t in trades:
        equity *= max(0.0, 1.0 + t["net_r"] * 0.01)
        peak = max(peak, equity)
        max_dd = max(max_dd, (peak - equity) / peak if peak else 0.0)
    n = len(trades)
    return {
        "trades": n, "wins": len(wins), "losses": len(losses),
        "win_rate_pct": round(100 * len(wins) / n, 2) if n else 0.0,
        "profit_factor": round(gp / gl, 4) if gl else (None if not gp else "inf"),
        "expectancy_net_r": round(sum(t["net_r"] for t in trades) / n, 4) if n else 0.0,
        "fixed_10000_notional_net_pnl_inr": round(sum(t["net_return_pct"] * 100 for t in trades), 2),
        "fixed_100_risk_net_pnl_inr": round(sum(t["net_r"] * 100 for t in trades), 2),
        "max_drawdown_compounded_risk_1pct_pct": round(max_dd * 100, 2),
    }


def _split_stats(trades, start, train_end, val_end, end):
    windows = {
        "train": (start, train_end),
        "validation": (train_end, val_end),
        "test": (val_end, end),
    }
    result = {}
    for segment, (a, b) in windows.items():
        subset = [t for t in trades if a <= t["entry_time"] < b]
        result[segment] = {
            "all": _metrics(subset),
            "long": _metrics([t for t in subset if t["side"] == "LONG"]),
            "short": _metrics([t for t in subset if t["side"] == "SHORT"]),
        }
    return result


def run_variant(base, zones_1h, zones_4h, swings_exec, htf_swings,
                entry_minutes=15, zone_source="1h", min_rr=1.0,
                max_target_rr=None, max_hold_hours=24,
                side_filter="BOTH", fee_bps=5.0, slippage_bps=2.0):
    zones = []
    if zone_source in ("1h", "1h+4h"):
        zones.extend(dict(z) for z in zones_1h)
    if zone_source in ("4h", "1h+4h"):
        zones.extend(dict(z) for z in zones_4h)
    zones.sort(key=lambda z: (z["confirm_t"], z["pivot_t"]))
    for zid, z in enumerate(zones):
        z["id"] = zid

    zone_confirm_times = [z["confirm_t"] for z in zones]
    htf_highs = [p for p in htf_swings if p["kind"] == "supply"]
    htf_lows = [p for p in htf_swings if p["kind"] == "demand"]
    htf_high_times = [p["confirm_t"] for p in htf_highs]
    htf_low_times = [p["confirm_t"] for p in htf_lows]
    exec_highs = [p for p in swings_exec if p["kind"] == "supply"]
    exec_lows = [p for p in swings_exec if p["kind"] == "demand"]
    exec_high_times = [p["confirm_t"] for p in exec_highs]
    exec_low_times = [p["confirm_t"] for p in exec_lows]

    signal_bars = base if entry_minutes == 5 else aggregate(base, 15)
    signal_close_times = [b["close_t"] for b in signal_bars]
    atrs = atr(base, 14)
    active = []
    all_known = []
    invalidated = set()
    trades = []
    zone_ptr = 0
    setup = None
    pending = None
    position = None
    cooldown_until = -1
    max_wait_bars = 288
    max_hold_bars = max(1, int(max_hold_hours * 60 / 5))
    round_trip_cost = 2.0 * (fee_bps + slippage_bps) / 10_000.0

    for i, b in enumerate(base):
        now = b["close_t"]

        # Bring newly confirmed HTF zones into the lifecycle tracker on every bar,
        # including while a trade is open or an entry is pending.
        while zone_ptr < len(zones) and zone_confirm_times[zone_ptr] <= now:
            z = zones[zone_ptr]
            all_known.append(z)
            active.append(z)
            zone_ptr += 1

        trend, trend_strength, high_pair, low_pair = get_trend(
            htf_highs, htf_lows, htf_high_times, htf_low_times, now
        )

        # Update first-touch / invalidation lifecycle on EVERY 5m candle.
        # b.t must be after confirm_t: the confirmation candle itself is ambiguous.
        active, touched_now = update_zone_lifecycle(active, b, invalidated)
        if setup is not None and setup["zone_id"] in invalidated:
            setup = None

        # If a waiting POI closes through its distal boundary, kill the setup.
        if setup is not None:
            z = setup["zone"]
            if ((setup["side"] == "LONG" and b["c"] < z["low"])
                    or (setup["side"] == "SHORT" and b["c"] > z["high"])):
                invalidated.add(setup["zone_id"])
                setup = None

        # Enter on the next 5m open following the completed execution candle.
        pending_rejected = False
        if pending is not None and position is None:
            entry = b["o"]
            side = pending["side"]
            stop, target = pending["stop"], pending["target"]
            risk_frac = abs(entry - stop) / entry if entry else 0.0
            reward_frac = (
                (target - entry) / entry if side == "LONG" and entry
                else (entry - target) / entry if entry else 0.0
            )
            stop_not_gapped = entry > stop if side == "LONG" else entry < stop
            actual_rr = reward_frac / risk_frac if risk_frac > 0 else 0.0
            if risk_frac > 0 and stop_not_gapped and actual_rr >= min_rr:
                if max_target_rr is None or actual_rr <= max_target_rr:
                    position = {
                        "side": side, "entry": entry, "stop": stop, "target": target,
                        "entry_i": i, "entry_t": b["t"], "risk_frac": risk_frac,
                        "zone_id": pending["zone_id"], "target_id": pending["target_id"],
                        "poi_source": pending["poi_source"], "entry_tf": entry_minutes,
                        "rr_plan": actual_rr, "touch_t": pending["touch_t"],
                        "poi_pivot_t": pending["poi_pivot_t"],
                        "poi_confirm_t": pending["poi_confirm_t"],
                        "mss_confirm_t": pending["mss_confirm_t"],
                        "trend_strength_pct": pending["trend_strength_pct"],
                        "mss_level": pending["mss_level"],
                        "poi_width": pending["zone_width"],
                        "trend_high_old": pending["trend_high_old"],
                        "trend_high_new": pending["trend_high_new"],
                        "trend_low_old": pending["trend_low_old"],
                        "trend_low_new": pending["trend_low_new"],
                    }
                else:
                    pending_rejected = True
            else:
                pending_rejected = True
            pending = None

        # Manage position on its entry candle and every later 5m candle.
        if position is not None and i >= position["entry_i"]:
            side = position["side"]
            exit_price, reason = None, None
            if side == "LONG":
                if b["o"] <= position["stop"]:
                    exit_price, reason = b["o"], "stop_gap"
                elif b["o"] >= position["target"]:
                    exit_price, reason = b["o"], "target_gap"
                elif b["l"] <= position["stop"]:
                    exit_price, reason = position["stop"], "stop"
                elif b["h"] >= position["target"]:
                    exit_price, reason = position["target"], "target"
            else:
                if b["o"] >= position["stop"]:
                    exit_price, reason = b["o"], "stop_gap"
                elif b["o"] <= position["target"]:
                    exit_price, reason = b["o"], "target_gap"
                elif b["h"] >= position["stop"]:
                    exit_price, reason = position["stop"], "stop"
                elif b["l"] <= position["target"]:
                    exit_price, reason = position["target"], "target"
            if reason is None and i - position["entry_i"] >= max_hold_bars:
                exit_price, reason = b["c"], "time_exit"

            if reason is not None:
                entry = position["entry"]
                gross = ((exit_price - entry) / entry if side == "LONG"
                         else (entry - exit_price) / entry)
                net_return = gross - round_trip_cost
                net_r = net_return / position["risk_frac"]
                entry_ms = position["entry_t"]
                trades.append({
                    "side": side,
                    "entry_time": entry_ms,
                    "exit_time": b["t"],
                    "entry": round(entry, 2), "exit": round(exit_price, 2),
                    "stop": round(position["stop"], 2),
                    "target": round(position["target"], 2),
                    "outcome": "win" if net_r > 0 else "loss",
                    "exit_reason": reason,
                    "gross_return_pct": round(gross * 100, 5),
                    "net_return_pct": round(net_return * 100, 5),
                    "net_r": round(net_r, 5),
                    "net_pnl_10000_inr": round(net_return * 10_000, 2),
                    "net_pnl_100risk_inr": round(net_r * 100, 2),
                    "poi_source": position["poi_source"],
                    "entry_tf": entry_minutes,
                    "planned_rr": round(position["rr_plan"], 3),
                    "poi_pivot_time": position["poi_pivot_t"],
                    "poi_confirm_time": position["poi_confirm_t"],
                    "poi_touch_time": position["touch_t"],
                    "mss_confirm_time": position["mss_confirm_t"],
                    "poi_age_hours_at_touch": round(
                        (position["touch_t"] - position["poi_confirm_t"]) / 3_600_000, 3
                    ),
                    "setup_wait_minutes": round(
                        (entry_ms - position["touch_t"]) / 60_000, 2
                    ),
                    "mss_wait_minutes": round(
                        (position["mss_confirm_t"] - position["touch_t"]) / 60_000, 2
                    ),
                    "trend_strength_pct": round(position["trend_strength_pct"], 5),
                    "mss_level": round(position["mss_level"], 2),
                    "poi_width_pct": round(
                        position["poi_width"] / entry * 100, 5
                    ),
                    "stop_distance_pct": round(
                        abs(entry - position["stop"]) / entry * 100, 5
                    ),
                    "target_distance_pct": round(
                        abs(position["target"] - entry) / entry * 100, 5
                    ),
                    "trend_high_old": round(position["trend_high_old"], 2),
                    "trend_high_new": round(position["trend_high_new"], 2),
                    "trend_low_old": round(position["trend_low_old"], 2),
                    "trend_low_new": round(position["trend_low_new"], 2),
                    "duration_hours": round((b["t"] - entry_ms) / 3_600_000, 3),
                })
                # Target POI becomes touched only through the lifecycle update above.
                # If it was a stop/time exit, an untouched target remains available.
                position = None
                setup = None
                cooldown_until = i + 1
                continue

        if pending_rejected:
            continue
        if position is not None or pending is not None or i <= cooldown_until or i < 80:
            continue

        if trend == 0:
            setup = None
            continue

        # Cancel a stale setup immediately when the 4H structure flips, then
        # allow a fresh, aligned POI touched on this same candle to seed a setup.
        if setup is not None and (
            (setup["side"] == "LONG" and trend != 1)
            or (setup["side"] == "SHORT" and trend != -1)
        ):
            setup = None

        # The first-ever touch consumes a level, even against the active 4H bias.
        # Only zones touched on this candle and aligned with 4H structure can seed setup.
        if setup is None and touched_now:
            eligible = [
                z for z in touched_now
                if (trend == 1 and z["kind"] == "demand")
                or (trend == -1 and z["kind"] == "supply")
            ]
            if eligible:
                chosen = max(eligible, key=lambda z: (z["confirm_t"], z["pivot_t"]))
                if side_filter == "BOTH" or (
                    side_filter == "LONG" and trend == 1
                ) or (side_filter == "SHORT" and trend == -1):
                    setup = {
                        "zone_id": chosen["id"], "zone": chosen,
                        "side": "LONG" if trend == 1 else "SHORT",
                        "touch_t": b["t"], "mss_level": None,
                        "confirm_t": None, "bars_waited": 0,
                        "trend_strength_pct": trend_strength,
                        "trend_high_old": high_pair[0]["price"],
                        "trend_high_new": high_pair[1]["price"],
                        "trend_low_old": low_pair[0]["price"],
                        "trend_low_new": low_pair[1]["price"],
                    }

        if setup is None:
            continue
        side = setup["side"]
        if (side == "LONG" and trend != 1) or (side == "SHORT" and trend != -1):
            setup = None
            continue
        setup["bars_waited"] += 1
        if setup["bars_waited"] > max_wait_bars:
            setup = None
            continue

        # Only inspect the fully closed 5M/15M signal bar.
        sig_idx = bisect.bisect_right(signal_close_times, now) - 1
        if sig_idx < 0 or signal_close_times[sig_idx] != now:
            continue
        sbar = signal_bars[sig_idx]

        if setup["mss_level"] is None:
            # The pivot must have been confirmed BEFORE the prior signal bar.
            # Then the current completed bar must cross it: no retrospective break.
            if sig_idx < 1:
                continue
            prev_bar = signal_bars[sig_idx - 1]
            prev_close_t = signal_close_times[sig_idx - 1]
            if side == "LONG":
                pidx = bisect.bisect_right(exec_high_times, prev_close_t) - 1
                if pidx >= 0:
                    p = exec_highs[pidx]
                    if mss_break_after_pivot_confirmed(
                            "LONG", p, prev_bar, sbar, setup["touch_t"]):
                        setup["mss_level"] = p["price"]
                        setup["confirm_t"] = now
            else:
                pidx = bisect.bisect_right(exec_low_times, prev_close_t) - 1
                if pidx >= 0:
                    p = exec_lows[pidx]
                    if mss_break_after_pivot_confirmed(
                            "SHORT", p, prev_bar, sbar, setup["touch_t"]):
                        setup["mss_level"] = p["price"]
                        setup["confirm_t"] = now
            continue

        if now <= setup["confirm_t"]:
            continue
        tolerance = max((atrs[i] or b["h"] - b["l"]) * 0.10, b["c"] * 0.00015)
        level = setup["mss_level"]
        retest = sbar["l"] <= level + tolerance and sbar["h"] >= level - tolerance
        hold = sbar["c"] > level if side == "LONG" else sbar["c"] < level
        if not (retest and hold):
            continue

        z = setup["zone"]
        stop_pad = (atrs[i] or b["h"] - b["l"]) * 0.10
        stop = z["low"] - stop_pad if side == "LONG" else z["high"] + stop_pad
        target_info = _target_zone(all_known, side, sbar["c"], now, invalidated)
        if target_info is None:
            setup = None
            continue
        _, target, target_id = target_info
        pending = {
            "side": side, "stop": stop, "target": target,
            "zone_id": z["id"], "target_id": target_id,
            "poi_source": z["source"], "touch_t": setup["touch_t"],
            "poi_pivot_t": z["pivot_t"], "poi_confirm_t": z["confirm_t"],
            "mss_confirm_t": setup["confirm_t"], "mss_level": setup["mss_level"],
            "trend_strength_pct": setup["trend_strength_pct"],
            "trend_high_old": setup["trend_high_old"],
            "trend_high_new": setup["trend_high_new"],
            "trend_low_old": setup["trend_low_old"],
            "trend_low_new": setup["trend_low_new"],
            "zone_width": z["high"] - z["low"],
        }
        setup = None

    return trades


def _summary_by_month(trades):
    groups = defaultdict(list)
    for t in trades:
        month = datetime.fromtimestamp(t["entry_time"] / 1000, timezone.utc).strftime("%Y-%m")
        groups[month].append(t)
    return {
        month: _metrics(items) for month, items in sorted(groups.items())
    }


def run(days=1460, max_candles=430000, fee_bps=5.0, slippage_bps=2.0,
        output_dir="reports/swing_poi_refined"):
    base = fetch_history("5m", days=days, max_candles=max_candles, source="archive")
    h1, h4, m15 = aggregate(base, 60), aggregate(base, 240), aggregate(base, 15)
    zones_1h = confirmed_pivots(h1, 2, 2, "1H")
    zones_4h = confirmed_pivots(h4, 2, 2, "4H")
    pivots_5m = confirmed_pivots(base, 2, 2, "5M")
    pivots_15m = confirmed_pivots(m15, 2, 2, "15M")
    htf_swings = confirmed_pivots(h4, 2, 2, "4H")

    start = base[0]["t"]
    end = base[-1]["close_t"] + 1
    train_end = start + int((end - start) * 0.60)
    val_end = start + int((end - start) * 0.80)

    specs = [
        ("1H_POI_15M_RR1_HOLD12H", 15, "1h", 1.0, None, 12, "BOTH"),
        ("1H_POI_15M_RR1_HOLD24H", 15, "1h", 1.0, None, 24, "BOTH"),
        ("1H_POI_15M_RR1_HOLD48H", 15, "1h", 1.0, None, 48, "BOTH"),
        ("1H_POI_15M_RR1_5_HOLD24H", 15, "1h", 1.5, None, 24, "BOTH"),
        ("1H_POI_15M_RR1_MAX_TARGET_2_5R", 15, "1h", 1.0, 2.5, 24, "BOTH"),
        ("1H_POI_15M_RR1_SHORT_ONLY", 15, "1h", 1.0, None, 24, "SHORT"),
        ("1H_POI_15M_RR1_LONG_ONLY", 15, "1h", 1.0, None, 24, "LONG"),
        ("1H_POI_5M_RR1_HOLD24H", 5, "1h", 1.0, None, 24, "BOTH"),
        ("4H_POI_15M_RR1_HOLD24H", 15, "4h", 1.0, None, 24, "BOTH"),
        ("1H_4H_POI_15M_RR1_HOLD24H", 15, "1h+4h", 1.0, None, 24, "BOTH"),
    ]
    variants, trade_files = {}, {}
    for key, entry_tf, source, rr, max_rr, hold, side in specs:
        swings = pivots_5m if entry_tf == 5 else pivots_15m
        trades = run_variant(
            base, zones_1h, zones_4h, swings, htf_swings,
            entry_minutes=entry_tf, zone_source=source,
            min_rr=rr, max_target_rr=max_rr, max_hold_hours=hold,
            side_filter=side, fee_bps=fee_bps, slippage_bps=slippage_bps,
        )
        variants[key] = {
            "all": _metrics(trades),
            "segments": _split_stats(trades, start, train_end, val_end, end),
            "monthly": _summary_by_month(trades),
            "trade_count": len(trades),
            "settings": {
                "entry_tf_minutes": entry_tf, "poi_source": source,
                "min_rr": rr, "max_target_rr": max_rr,
                "max_hold_hours": hold, "side_filter": side,
            },
        }
        trade_files[key] = trades

    report = {
        "strategy": "4H HH/HL or LH/LL + first-touch 1H/4H swing POI + post-confirmation 5M/15M MSS break and retest",
        "symbol": "BTCUSDT spot",
        "source": "Binance public spot kline archives",
        "time_range_utc": {
            "start": datetime.fromtimestamp(start / 1000, timezone.utc).isoformat(),
            "end": datetime.fromtimestamp(end / 1000, timezone.utc).isoformat(),
        },
        "candles": {"5m": len(base), "15m": len(m15), "1h": len(h1), "4h": len(h4)},
        "fee_bps_per_side": fee_bps,
        "slippage_bps_per_side": slippage_bps,
        "split": {
            "train": [start, train_end], "validation": [train_end, val_end],
            "test": [val_end, end],
        },
        "rules": {
            "swing": "5-bar fractal with 2 bars left and 2 right; usable only after right-side close",
            "4h_direction": "strict HH+HL bullish or LH+LL bearish using confirmed 4H swings",
            "poi": "1H/4H swing candle wick-to-body zone; first touch is consumed regardless of direction or whether another trade is open",
            "entry": "after POI touch, a post-confirmation 5M/15M swing level is crossed on a completed candle, then retested and held; entry at next 5M open",
            "stop": "beyond POI distal edge plus 0.10 x 5M ATR(14)",
            "target": "nearest already-confirmed, forward, untouched opposing POI",
            "target_lifecycle": "target POI remains available until price actually touches it or invalidates it; merely selecting it as a target does not consume it",
            "collision": "same-bar stop/target resolves stop first; entry-open gaps beyond stop are rejected; max hold varied by specification",
            "costs": "5 bps fee plus 2 bps slippage per side",
            "sizing": "fixed ₹10,000 notional and fixed ₹100 initial risk per trade shown separately; no leverage",
            "validation": "4-year chronological 60/20/20 split; all trades and month/side diagnostics exported; no test-based selection",
        },
        "lifecycle_fixes": [
            "POI first-touch tracking continues while trades are open and while entries are pending",
            "POIs touched against the current 4H direction are consumed and cannot become falsely fresh after a later trend flip",
            "old unmitigated POIs are not dropped from invalidation tracking by a capped deque",
            "target POIs are not consumed at entry",
            "MSS breakout must occur after the execution swing pivot is confirmed",
            "same 5m bar as the HTF POI confirmation cannot be used for a retest",
        ],
        "variants": variants,
        "selection_warning": "Diagnostic comparisons only. Small test trade counts remain insufficient for a profitability claim.",
    }

    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "swing_poi_refined_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    fields = [
        "variant", "side", "entry_time", "exit_time", "entry", "exit", "stop", "target",
        "outcome", "exit_reason", "gross_return_pct", "net_return_pct", "net_r",
        "net_pnl_10000_inr", "net_pnl_100risk_inr", "poi_source", "entry_tf",
        "planned_rr", "poi_pivot_time", "poi_confirm_time", "poi_touch_time",
        "mss_confirm_time", "poi_age_hours_at_touch", "setup_wait_minutes",
        "mss_wait_minutes", "trend_strength_pct", "mss_level", "poi_width_pct",
        "stop_distance_pct", "target_distance_pct", "trend_high_old", "trend_high_new",
        "trend_low_old", "trend_low_new", "duration_hours",
    ]
    with (out / "swing_poi_refined_all_trades.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for key, trades in trade_files.items():
            for trade in trades:
                # Replace placeholder width with the POI width at the actual fill price.
                writer.writerow({"variant": key, **trade})
    print(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=1460)
    parser.add_argument("--max-candles", type=int, default=430000)
    parser.add_argument("--fee-bps", type=float, default=5.0)
    parser.add_argument("--slippage-bps", type=float, default=2.0)
    parser.add_argument("--output-dir", default="reports/swing_poi_refined")
    args = parser.parse_args()
    run(args.days, args.max_candles, args.fee_bps, args.slippage_bps, args.output_dir)
