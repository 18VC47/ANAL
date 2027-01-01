#!/usr/bin/env python3
"""Simple swing-to-swing BTCUSDT POI backtest.

Rules:
- 4H confirmed swing structure defines direction (HH+HL / LH+LL only).
- Confirmed 1H/4H swing-low demand and swing-high supply zones are POIs.
- Only the first post-confirmation retest is eligible.
- A 5M or 15M confirmed local swing break after the POI touch is required.
- Entry waits for a retest of that broken local swing level.
- Stop is beyond the POI; target is the nearest still-unmitigated opposing POI.
- Signals are causal: pivot points become usable only after right-hand candles close.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
import sys
from collections import deque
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
    """Five-bar fractal POIs; available only when the second right bar closes."""
    highs, lows = [], []
    for i in range(left, len(bars) - right):
        b = bars[i]
        left_bars = bars[i-left:i]
        right_bars = bars[i+1:i+right+1]
        if b["h"] > max(x["h"] for x in left_bars) and b["h"] >= max(x["h"] for x in right_bars):
            zlo = max(b["o"], b["c"])
            # Any overlap during the two right-hand confirmation candles means
            # the level was already retested before it became knowable.
            if not any(r["l"] <= b["h"] and r["h"] >= zlo for r in right_bars):
                highs.append({"kind": "supply", "pivot_i": i, "pivot_t": b["t"],
                              "confirm_t": right_bars[-1]["close_t"],
                              "price": b["h"], "low": zlo, "high": b["h"], "source": source})
        if b["l"] < min(x["l"] for x in left_bars) and b["l"] <= min(x["l"] for x in right_bars):
            zhi = min(b["o"], b["c"])
            if not any(r["l"] <= zhi and r["h"] >= b["l"] for r in right_bars):
                lows.append({"kind": "demand", "pivot_i": i, "pivot_t": b["t"],
                             "confirm_t": right_bars[-1]["close_t"],
                             "price": b["l"], "low": b["l"], "high": zhi, "source": source})
    return sorted(highs + lows, key=lambda x: (x["confirm_t"], x["pivot_t"]))


def structure_direction(pivots, ts):
    known = [p for p in pivots if p["confirm_t"] <= ts]
    highs = [p["price"] for p in known if p["kind"] == "supply"]
    lows = [p["price"] for p in known if p["kind"] == "demand"]
    if len(highs) < 2 or len(lows) < 2:
        return 0
    bearish = highs[-1] < highs[-2] and lows[-1] < lows[-2]
    bullish = highs[-1] > highs[-2] and lows[-1] > lows[-2]
    return -1 if bearish else (1 if bullish else 0)


def atr(bars, period=14):
    out = [None] * len(bars)
    trs = []
    prev_close = None
    for i, b in enumerate(bars):
        tr = b["h"] - b["l"]
        if prev_close is not None:
            tr = max(tr, abs(b["h"] - prev_close), abs(b["l"] - prev_close))
        trs.append(tr)
        if i >= period - 1:
            out[i] = sum(trs[i-period+1:i+1]) / period
        prev_close = b["c"]
    return out


def _metrics(trades):
    wins = [t for t in trades if t["net_r"] > 0]
    losses = [t for t in trades if t["net_r"] <= 0]
    gp = sum(t["net_r"] for t in wins)
    gl = abs(sum(t["net_r"] for t in losses))
    equity = 1.0
    peak = 1.0
    max_dd = 0.0
    for t in trades:
        equity *= max(0.0, 1.0 + t["net_r"] * 0.01)
        peak = max(peak, equity)
        max_dd = max(max_dd, (peak - equity) / peak if peak else 0.0)
    n = len(trades)
    net_10k = sum((t["net_return_pct"] / 100.0) * 10_000 for t in trades)
    net_risk100 = sum(t["net_r"] * 100 for t in trades)
    return {
        "trades": n, "wins": len(wins), "losses": len(losses),
        "win_rate_pct": round(100 * len(wins) / n, 2) if n else 0.0,
        "profit_factor": round(gp / gl, 4) if gl else (None if not gp else "inf"),
        "expectancy_net_r": round(sum(t["net_r"] for t in trades) / n, 4) if n else 0.0,
        "fixed_10000_notional_net_pnl_inr": round(net_10k, 2),
        "fixed_100_risk_net_pnl_inr": round(net_risk100, 2),
        "max_drawdown_compounded_risk_1pct_pct": round(max_dd * 100, 2),
    }


def _target_zone(all_zones, side, entry, now, consumed, invalidated):
    candidates = []
    target_kind = "supply" if side == "LONG" else "demand"
    for z in all_zones:
        zid = z["id"]
        if z["kind"] != target_kind or z["confirm_t"] > now or zid in consumed or zid in invalidated or z.get("touched"):
            continue
        level = z["low"] if side == "LONG" else z["high"]
        if side == "LONG" and level > entry:
            candidates.append((level - entry, level, zid))
        elif side == "SHORT" and level < entry:
            candidates.append((entry - level, level, zid))
    return min(candidates, default=None, key=lambda x: x[0])


def run_variant(base, zones_1h, zones_4h, swings_exec, htf_swings,
                entry_minutes=5, zone_source="1h+4h", min_rr=1.5,
                fee_bps=5.0, slippage_bps=2.0):
    zones = []
    if zone_source in ("1h", "1h+4h"):
        zones.extend(dict(z) for z in zones_1h)
    if zone_source in ("4h", "1h+4h"):
        zones.extend(dict(z) for z in zones_4h)
    zones.sort(key=lambda z: (z["confirm_t"], z["pivot_t"]))
    for i, z in enumerate(zones):
        z["id"] = i
    zone_confirm = [z["confirm_t"] for z in zones]
    exec_highs = [p for p in swings_exec if p["kind"] == "supply"]
    exec_lows = [p for p in swings_exec if p["kind"] == "demand"]
    exec_high_times = [p["confirm_t"] for p in exec_highs]
    exec_low_times = [p["confirm_t"] for p in exec_lows]
    htf_pivots = htf_swings
    htf_confirm = [p["confirm_t"] for p in htf_pivots]
    atrs = atr(base, 14)
    signal_bars = base if entry_minutes == 5 else aggregate(base, 15)
    signal_close_times = [x["close_t"] for x in signal_bars]
    htf_highs = [p for p in htf_pivots if p["kind"] == "supply"]
    htf_lows = [p for p in htf_pivots if p["kind"] == "demand"]
    htf_high_times = [p["confirm_t"] for p in htf_highs]
    htf_low_times = [p["confirm_t"] for p in htf_lows]
    active = deque(maxlen=1000)
    all_known = []
    consumed, invalidated = set(), set()
    trades = []
    setup = None
    position = None
    pending = None
    zone_ptr = 0
    entry_ms = entry_minutes * 60_000
    fee_cost = 2.0 * (fee_bps + slippage_bps) / 10_000.0
    base_times = [b["t"] for b in base]
    cooldown_until = -1

    for i, b in enumerate(base):
        now = b["close_t"]
        # A pending signal is entered at the next 5M open; no same-bar fill.
        pending_rejected = False
        if pending is not None and position is None:
            # The actual next-5M open is now observable; only now evaluate fill RR.
            e = b["o"]
            side = pending["side"]
            stop = pending["stop"]
            target = pending["target"]
            risk_frac = abs(e - stop) / e if e else 0.0
            reward_frac = (target - e) / e if side == "LONG" and e else (
                (e - target) / e if e else 0.0
            )
            stop_not_gapped = (e > stop) if side == "LONG" else (e < stop)
            if risk_frac > 0 and stop_not_gapped and reward_frac / risk_frac >= min_rr:
                position = {
                    "side": side, "entry": e, "stop": stop, "target": target,
                    "entry_i": i, "entry_t": b["t"], "risk_frac": risk_frac,
                    "zone_id": pending["zone_id"], "target_id": pending["target_id"],
                    "poi_source": pending["poi_source"],
                    "entry_tf": entry_minutes, "rr_plan": reward_frac / risk_frac,
                }
                consumed.add(pending["target_id"])
            else:
                pending_rejected = True
            pending = None
        if pending_rejected:
            continue

        # Manage open position with conservative stop-first same-bar handling.
        if position is not None and i >= position["entry_i"]:
            side = position["side"]
            exit_price = None
            reason = None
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
            if reason is None and i - position["entry_i"] >= 288:
                exit_price, reason = b["c"], "time_exit"
            if reason is not None:
                entry = position["entry"]
                gross = (exit_price - entry) / entry if side == "LONG" else (entry - exit_price) / entry
                net_return = gross - fee_cost
                net_r = net_return / position["risk_frac"]
                trades.append({
                    "side": side, "entry_time": position["entry_t"], "exit_time": b["t"],
                    "entry": round(entry, 2), "exit": round(exit_price, 2),
                    "stop": round(position["stop"], 2), "target": round(position["target"], 2),
                    "outcome": "win" if net_r > 0 else "loss", "exit_reason": reason,
                    "gross_return_pct": round(gross * 100, 5),
                    "net_return_pct": round(net_return * 100, 5),
                    "net_r": round(net_r, 5), "poi_source": position["poi_source"],
                    "entry_tf": entry_minutes, "planned_rr": round(position["rr_plan"], 3),
                })
                consumed.add(position["zone_id"])
                position = None
                setup = None
                cooldown_until = i + 1
                continue

        if position is not None or pending is not None or i <= cooldown_until or i < 80:
            continue

        # Load only zones whose confirmation candle has already closed.
        while zone_ptr < len(zones) and zone_confirm[zone_ptr] <= now:
            z = zones[zone_ptr]
            all_known.append(z)
            active.append(z)
            zone_ptr += 1

        # Invalidate active zones only on a completed close beyond the distal edge.
        for z in list(active):
            if z["id"] in invalidated or z["id"] in consumed:
                continue
            if (z["kind"] == "demand" and b["c"] < z["low"]) or (z["kind"] == "supply" and b["c"] > z["high"]):
                invalidated.add(z["id"])
                if setup is not None and setup["zone_id"] == z["id"]:
                    setup = None

        hh = bisect.bisect_right(htf_high_times, now)
        ll = bisect.bisect_right(htf_low_times, now)
        trend = 0
        if hh >= 2 and ll >= 2:
            last_highs = htf_highs[hh-2:hh]
            last_lows = htf_lows[ll-2:ll]
            if last_highs[-1]["price"] < last_highs[-2]["price"] and last_lows[-1]["price"] < last_lows[-2]["price"]:
                trend = -1
            elif last_highs[-1]["price"] > last_highs[-2]["price"] and last_lows[-1]["price"] > last_lows[-2]["price"]:
                trend = 1
        if trend == 0:
            # Even without a directional bias, consume any already-retested POIs.
            # Otherwise a level first touched during neutral structure could be
            # incorrectly treated as fresh after the 4H trend later becomes clear.
            for z in reversed(active):
                if z["id"] not in consumed and z["id"] not in invalidated and not z.get("touched"):
                    if b["l"] <= z["high"] and b["h"] >= z["low"]:
                        z["touched"] = True
            setup = None
            continue

        # First POI retest in the direction of the 4H swing structure.
        if setup is None:
            chosen = None
            for z in reversed(active):
                if z["id"] in consumed or z["id"] in invalidated or z.get("touched"):
                    continue
                if trend == 1 and z["kind"] != "demand":
                    continue
                if trend == -1 and z["kind"] != "supply":
                    continue
                if b["l"] <= z["high"] and b["h"] >= z["low"]:
                    z["touched"] = True
                    if (trend == 1 and b["c"] < z["low"]) or (trend == -1 and b["c"] > z["high"]):
                        invalidated.add(z["id"])
                        continue
                    chosen = z
                    break
            if chosen is not None:
                setup = {"zone_id": chosen["id"], "zone": chosen,
                         "side": "LONG" if trend == 1 else "SHORT",
                         "touch_t": b["t"], "touch_i": i, "mss_level": None,
                         "confirm_t": None, "bars_waited": 0}

        if setup is None:
            continue
        z = setup["zone"]
        side = setup["side"]
        if (side == "LONG" and trend != 1) or (side == "SHORT" and trend != -1):
            setup = None
            continue
        setup["bars_waited"] += 1
        if setup["bars_waited"] > 288:
            setup = None
            continue
        if (side == "LONG" and b["c"] < z["low"]) or (side == "SHORT" and b["c"] > z["high"]):
            invalidated.add(z["id"]); setup = None
            continue

        # Only evaluate the execution timeframe once its complete candle has closed.
        sig_idx = bisect.bisect_right(signal_close_times, now) - 1
        signal_bar_close = sig_idx >= 0 and signal_close_times[sig_idx] == now
        if not signal_bar_close:
            continue
        sbar = signal_bars[sig_idx]
        hi_idx = bisect.bisect_right(exec_high_times, now) - 1
        lo_idx = bisect.bisect_right(exec_low_times, now) - 1
        if setup["mss_level"] is None:
            if side == "LONG" and hi_idx >= 0:
                p = exec_highs[hi_idx]
                if p["pivot_t"] > setup["touch_t"] and sbar["c"] > p["price"]:
                    setup["mss_level"] = p["price"]
                    setup["confirm_t"] = now
            elif side == "SHORT" and lo_idx >= 0:
                p = exec_lows[lo_idx]
                if p["pivot_t"] > setup["touch_t"] and sbar["c"] < p["price"]:
                    setup["mss_level"] = p["price"]
                    setup["confirm_t"] = now
            continue

        # Retest of the MSS level after the break; close must hold on the correct side.
        if now <= setup["confirm_t"]:
            continue
        tolerance = max((atrs[i] or b["h"] - b["l"]) * 0.10, b["c"] * 0.00015)
        level = setup["mss_level"]
        retest = sbar["l"] <= level + tolerance and sbar["h"] >= level - tolerance
        hold = sbar["c"] > level if side == "LONG" else sbar["c"] < level
        if not (retest and hold):
            continue

        stop_pad = (atrs[i] or b["h"] - b["l"]) * 0.10
        stop = z["low"] - stop_pad if side == "LONG" else z["high"] + stop_pad
        # Target must be a confirmed opposing POI already known at signal time.
        # Entry price and RR are checked at the next 5M open in the pending block.
        target_probe = b["c"]
        target_info = _target_zone(all_known, side, target_probe, now, consumed, invalidated)
        if target_info is None:
            setup = None
            continue
        _, target, target_id = target_info
        pending = {"side": side, "stop": stop, "target": target,
                   "zone_id": z["id"], "target_id": target_id,
                   "poi_source": z["source"]}
        setup = None

    return trades


def split_report(trades, start, train_end, val_end, end):
    windows = {
        "train": (start, train_end),
        "validation": (train_end, val_end),
        "test": (val_end, end),
    }
    result = {}
    for name, (a, b) in windows.items():
        selected = [t for t in trades if a <= t["entry_time"] < b]
        result[name] = _metrics(selected)
    return result


def run(days=730, max_candles=220000, fee_bps=5.0, slippage_bps=2.0, output_dir="reports/swing_poi"):
    base = fetch_history("5m", days=days, max_candles=max_candles, source="archive")
    h1 = aggregate(base, 60)
    h4 = aggregate(base, 240)
    m15 = aggregate(base, 15)
    zones_1h = confirmed_pivots(h1, 2, 2, "1H")
    zones_4h = confirmed_pivots(h4, 2, 2, "4H")
    pivots_5m = confirmed_pivots(base, 2, 2, "5M")
    pivots_15m = confirmed_pivots(m15, 2, 2, "15M")
    htf_swings = confirmed_pivots(h4, 2, 2, "4H")
    start = base[0]["t"]
    end = base[-1]["close_t"] + 1
    train_end = start + int((end-start)*0.60)
    val_end = start + int((end-start)*0.80)
    variants = {}
    trade_files = {}
    for entry_tf, swings in ((5, pivots_5m), (15, pivots_15m)):
        for source in ("1h", "4h", "1h+4h"):
            for rr in (1.0, 1.5):
                key = f"{source.upper()}_POI__{entry_tf}M_CONFIRM__MIN_RR_{rr:.1f}"
                trades = run_variant(base, zones_1h, zones_4h, swings, htf_swings,
                                     entry_minutes=entry_tf, zone_source=source, min_rr=rr,
                                     fee_bps=fee_bps, slippage_bps=slippage_bps)
                variants[key] = {"segments": split_report(trades, start, train_end, val_end, end),
                                 "all": _metrics(trades), "trade_count": len(trades)}
                trade_files[key] = trades
    report = {
        "strategy": "4H confirmed swing trend + 1H/4H first POI retest + 5M/15M MSS break and retest",
        "symbol": "BTCUSDT spot", "source": "Binance public spot kline archives",
        "time_range_utc": {"start": datetime.fromtimestamp(start/1000, timezone.utc).isoformat(),
                           "end": datetime.fromtimestamp(end/1000, timezone.utc).isoformat()},
        "candles": {"5m": len(base), "15m": len(m15), "1h": len(h1), "4h": len(h4)},
        "fee_bps_per_side": fee_bps, "slippage_bps_per_side": slippage_bps,
        "split": {"train": [start, train_end], "validation": [train_end, val_end],
                  "test": [val_end, end]},
        "rules": {
            "swing": "5-bar fractal (2 candles left, 2 right); usable only after right-side close",
            "4h_direction": "two lower highs plus two lower lows = bearish; two higher highs plus two higher lows = bullish; otherwise no trade",
            "poi": "swing candle wick-to-body zone on 1H or 4H; first retest only",
            "entry": "post-touch execution-timeframe swing break, then retest of MSS level and close holding beyond it; next 5M open",
            "stop": "beyond full POI zone plus 0.10 x 5M ATR(14)",
            "target": "nearest confirmed, unmitigated opposing POI, only when planned R:R meets tested minimum",
            "collision": "same-candle stop/target resolves stop first; max hold 24 hours",
            "costs": "5 bps fee + 2 bps slippage per side deducted on entry and exit",
            "sizing": "fixed ₹10,000 notional and fixed ₹100 initial risk/trade shown separately; no leverage",
        },
        "variants": variants,
        "selection_rule": "No tuning against test. Compare train and validation first; test is final diagnostic.",
    }
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    (out / "swing_poi_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    with (out / "swing_poi_all_trades.csv").open("w", newline="", encoding="utf-8") as f:
        fields = ["variant", "side", "entry_time", "exit_time", "entry", "exit", "stop", "target",
                  "outcome", "exit_reason", "gross_return_pct", "net_return_pct", "net_r",
                  "poi_source", "entry_tf", "planned_rr"]
        writer = csv.DictWriter(f, fieldnames=fields)
        writer.writeheader()
        for key, trades in trade_files.items():
            for trade in trades:
                writer.writerow({"variant": key, **trade})
    print(json.dumps(report, indent=2))
    return report


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=730)
    parser.add_argument("--max-candles", type=int, default=220000)
    parser.add_argument("--fee-bps", type=float, default=5.0)
    parser.add_argument("--slippage-bps", type=float, default=2.0)
    parser.add_argument("--output-dir", default="reports/swing_poi")
    args = parser.parse_args()
    run(args.days, args.max_candles, args.fee_bps, args.slippage_bps, args.output_dir)
