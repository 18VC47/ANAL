#!/usr/bin/env python3
"""ChartLab V5: 15m POI -> first post-touch 5m MSS -> fresh 5m FVG retest.

Research only. Uses completed Binance BTCUSDT spot 5m candles, causal pivots,
first-touch POI consumption, next-bar-open execution, and fees/slippage.
The key ablation tests whether a fresh FVG may form after the MSS displacement.
"""
from __future__ import annotations

import argparse
import bisect
import csv
import json
from pathlib import Path

from market_data import fetch_history
from smc_engine import (
    aggregate_intraday, map_structure, detect_fvgs, detect_order_blocks,
    build_bias_context, atr_series, _prepare_nearest_liquidity_targets,
    _nearest_liquidity_target, _nearest_parent_liquidity_target, _simulate,
)

RR_LEVELS = (1.5, 2.0, 3.0)
MAX_HOLD_BARS = 288  # 24h on 5m
POI_WAIT_BARS = 288  # 24h
MSS_WAIT_BARS = 72   # 6h
RETEST_WAIT_BARS = 72  # 6h


def _v(bar, key):
    return float(bar[key])


def ema_series(values, period):
    """Causal EMA with an SMA seed using completed values only."""
    out = [None] * len(values)
    if len(values) < period:
        return out
    alpha = 2.0 / (period + 1.0)
    current = sum(values[:period]) / period
    out[period - 1] = current
    for i in range(period, len(values)):
        current = alpha * values[i] + (1.0 - alpha) * current
        out[i] = current
    return out


def actual_rr(side, entry, stop, target):
    risk = entry - stop if side == "LONG" else stop - entry
    reward = target - entry if side == "LONG" else entry - target
    if risk <= 0 or reward <= 0:
        return 0.0
    return reward / risk


def _fvg_touched(bar, fvg):
    return _v(bar, "l") <= float(fvg["high"]) and _v(bar, "h") >= float(fvg["low"])


def _fvg_invalidated(bar, fvg):
    return (
        _v(bar, "c") < float(fvg["low"])
        if fvg["side"] == "LONG"
        else _v(bar, "c") > float(fvg["high"])
    )


def choose_fvg(candles, fvgs, side, touch_index, mss_index,
               mode="POST_MSS_24", post_wait=24, side_index=None):
    """Select only a fresh, causal displacement FVG for the chosen sequence.

    PRE_MSS_LAST_FRESH preserves the old rule but skips FVGs already mitigated
    before MSS. POST_MSS_FIRST allows the first same-direction FVG formed on
    the MSS candle or shortly after it. HYBRID tries the fresh pre-MSS option,
    then the post-MSS option. No future touch is used to select an entry.
    """
    if side_index is None:
        by_side = sorted(
            (f for f in fvgs if f["side"] == side),
            key=lambda x: int(x["created_index"]),
        )
        by_indices = [int(f["created_index"]) for f in by_side]
    else:
        by_side, by_indices = side_index[side]
    pre_left = bisect.bisect_right(by_indices, int(touch_index))
    pre_right = bisect.bisect_right(by_indices, int(mss_index))
    pre = by_side[pre_left:pre_right]
    if mode in ("PRE_MSS_LAST_FRESH", "HYBRID_24"):
        for fvg in reversed(pre):
            created = int(fvg["created_index"])
            fresh = True
            for k in range(created + 1, mss_index + 1):
                bar = candles[k]
                if _fvg_invalidated(bar, fvg) or _fvg_touched(bar, fvg):
                    fresh = False
                    break
            if fresh:
                return fvg
        if mode == "PRE_MSS_LAST_FRESH":
            return None

    if mode in ("POST_MSS_12", "POST_MSS_24", "HYBRID_24"):
        wait = post_wait
        if mode == "POST_MSS_12":
            wait = min(wait, 12)
        post_left = bisect.bisect_left(by_indices, int(mss_index))
        post_right = bisect.bisect_right(by_indices, int(mss_index) + int(wait))
        candidates = by_side[post_left:post_right]
        if candidates:
            return candidates[0]
    return None


def _metrics(trades):
    wins = [t for t in trades if float(t["net_r"]) > 0]
    losses = [t for t in trades if float(t["net_r"]) <= 0]
    gp = sum(float(t["net_r"]) for t in wins)
    gl = abs(sum(float(t["net_r"]) for t in losses))
    n = len(trades)
    equity = peak = 1.0
    max_dd = 0.0
    for trade in trades:
        equity *= max(0.0, 1.0 + float(trade["net_r"]) * 0.01)
        peak = max(peak, equity)
        if peak:
            max_dd = max(max_dd, (peak - equity) / peak)
    return {
        "trades": n,
        "wins": len(wins),
        "losses": len(losses),
        "win_rate_pct": round(100.0 * len(wins) / n, 2) if n else 0.0,
        "profit_factor": round(gp / gl, 4) if gl else (None if not gp else "inf"),
        "expectancy_net_r": round(sum(float(t["net_r"]) for t in trades) / n, 4) if n else 0.0,
        "net_pnl_inr_at_100_risk_per_trade": round(sum(float(t["net_r"]) * 100 for t in trades), 2),
        "net_pnl_inr_at_10000_notional": round(sum(float(t["fixed_10000_inr"]["net_pnl_inr"]) for t in trades), 2),
        "max_drawdown_at_1pct_risk_pct": round(max_dd * 100, 2),
    }


def _build_zones(bars, structure):
    fvgs = detect_fvgs(bars)
    obs = detect_order_blocks(bars, structure, fvgs)
    zones = []
    for block in obs:
        created = int(block["created_index"])
        if not 0 <= created < len(bars):
            continue
        zones.append({
            "kind": str(block["kind"]),
            "side": block["side"],
            "low": float(block["low"]),
            "high": float(block["high"]),
            "mid": float(block.get("mid", (block["low"] + block["high"]) / 2)),
            "entry_low": float(block.get("entry_low", block["low"])),
            "entry_high": float(block.get("entry_high", block["high"])),
            "created_index": created,
            "source_index": int(block.get("source_index", created)),
            "source_end_index": int(block.get("source_end_index", block.get("source_index", created))),
            "available_close_t": int(bars[created]["close_t"]),
            "fvg_confluence": bool(block.get("fvg_confluence", False)),
        })
    for fvg in fvgs:
        created = int(fvg["created_index"])
        if not 0 <= created < len(bars):
            continue
        zones.append({
            "kind": "FVG",
            "side": fvg["side"],
            "low": float(fvg["low"]),
            "high": float(fvg["high"]),
            "mid": float(fvg["mid"]),
            "entry_low": float(fvg["low"]),
            "entry_high": float(fvg["high"]),
            "created_index": created,
            "source_index": created,
            "source_end_index": created,
            "available_close_t": int(bars[created]["close_t"]),
            "fvg_confluence": True,
        })
    zones.sort(key=lambda z: (z["available_close_t"], z["kind"], z["low"]))
    return zones, fvgs, obs


def _first_post_touch_mss(candles, structure, touch_index, zone, side, bias,
                          max_wait=MSS_WAIT_BARS):
    """Use the first post-touch pivot only; never replace a failed pivot with a later one."""
    pivots = structure["short_highs"] if side == "LONG" else structure["short_lows"]
    pivot_indices = [int(p["index"]) for p in pivots]
    pos = bisect.bisect_right(pivot_indices, touch_index)
    if pos >= len(pivots):
        return None
    pivot = pivots[pos]
    confirm = int(pivot["confirm_index"])
    if confirm <= touch_index or confirm > touch_index + max_wait:
        return None
    expected = "BULLISH" if side == "LONG" else "BEARISH"
    for i in range(confirm + 1, min(len(candles), touch_index + max_wait + 1)):
        bar = candles[i]
        if (_v(bar, "c") < zone["low"] if side == "LONG"
                else _v(bar, "c") > zone["high"]):
            return None
        broken = (_v(bar, "c") > float(pivot["price"]) if side == "LONG"
                  else _v(bar, "c") < float(pivot["price"]))
        if not broken:
            continue
        ctx = bias["contexts"][i]
        if ctx.get("bias") != expected:
            return None
        if ctx.get("h4_structure") not in ("NEUTRAL", expected):
            return None
        return {
            "index": i,
            "swing_index": int(pivot["index"]),
            "level": float(pivot["price"]),
        }
    return None


def _make_signals(candles, mode, target_mode="PARENT",
                  ema_filter=False, rvol_threshold=None,
                  post_wait=24):
    if len(candles) < 500:
        return [], {"status": "INSUFFICIENT_HISTORY"}
    base_minutes = int(round((int(candles[1]["t"]) - int(candles[0]["t"])) / 60000))
    if base_minutes != 5:
        raise ValueError("V5 requires 5-minute execution candles")

    m15 = aggregate_intraday(candles, 15, base_minutes=5)
    h1 = aggregate_intraday(candles, 60, base_minutes=5)
    h4 = aggregate_intraday(candles, 240, base_minutes=5)
    structure5 = map_structure(candles)
    _prepare_nearest_liquidity_targets(candles, structure5)
    bias = build_bias_context(candles, execution_structure=structure5)
    zones15, fvgs15, obs15 = _build_zones(m15, map_structure(m15))
    fvgs5 = detect_fvgs(candles)
    # Pre-index directional FVGs once. POI-to-MSS windows then use binary search
    # instead of rescanning the entire multi-year 5m FVG list for every POI.
    fvg5_side_index = {
        side: (
            sorted(
                (f for f in fvgs5 if f["side"] == side),
                key=lambda x: int(x["created_index"]),
            ),
            None,
        )
        for side in ("LONG", "SHORT")
    }
    for side, (items, _) in fvg5_side_index.items():
        fvg5_side_index[side] = (items, [int(f["created_index"]) for f in items])

    h1_structure = map_structure(h1)
    h4_structure = map_structure(h4)
    h1_zones, h1_fvgs, _ = _build_zones(h1, h1_structure)
    h4_zones, h4_fvgs, _ = _build_zones(h4, h4_structure)

    h1_close_times = [int(x["close_t"]) for x in h1]
    h4_close_times = [int(x["close_t"]) for x in h4]
    base_close_times = [int(x["close_t"]) for x in candles]
    base_volumes = [_v(x, "v") for x in candles]
    vol_means = [None] * len(candles)
    running = 0.0
    for i, value in enumerate(base_volumes):
        if i >= 20:
            running += value - base_volumes[i - 20]
        else:
            running += value
        if i >= 19:
            vol_means[i] = running / 20.0

    ema1_25 = ema_series([_v(x, "c") for x in h1], 25)
    ema1_50 = ema_series([_v(x, "c") for x in h1], 50)
    ema4_25 = ema_series([_v(x, "c") for x in h4], 25)
    ema4_50 = ema_series([_v(x, "c") for x in h4], 50)
    atr5 = atr_series(candles, 14)

    short_highs = structure5["short_highs"]
    short_lows = structure5["short_lows"]
    high_indices = [int(p["index"]) for p in short_highs]
    low_indices = [int(p["index"]) for p in short_lows]

    signals = []
    reject = {}
    def count(name):
        reject[name] = reject.get(name, 0) + 1

    for zone in zones15:
        side = zone["side"]
        expected = "BULLISH" if side == "LONG" else "BEARISH"
        first_ltf = bisect.bisect_right(base_close_times, zone["available_close_t"])
        if first_ltf >= len(candles) - 2:
            count("zone_no_execution_bar_after_confirmation")
            continue

        touch_index = None
        search_end = min(len(candles) - 2, first_ltf + POI_WAIT_BARS)
        low, high = float(zone["low"]), float(zone["high"])
        entry_low, entry_high = float(zone["entry_low"]), float(zone["entry_high"])
        for i in range(first_ltf, search_end + 1):
            bar = candles[i]
            close = _v(bar, "c")
            invalid = close < low if side == "LONG" else close > high
            if invalid:
                count("poi_invalidated_before_first_touch")
                break
            touched = _v(bar, "l") <= entry_high and _v(bar, "h") >= entry_low
            if not touched:
                continue
            # The first geometric touch consumes the POI, even if context fails.
            ctx = bias["contexts"][i]
            if ctx.get("bias") != expected:
                count("poi_first_touch_bias_conflict")
                break
            if ctx.get("h4_structure") not in ("NEUTRAL", expected):
                count("poi_first_touch_h4_conflict")
                break
            touch_index = i
            count("poi_first_touches")
            break
        if touch_index is None:
            continue

        mss = _first_post_touch_mss(
            candles, structure5, touch_index, zone, side, bias, MSS_WAIT_BARS
        )
        if mss is None:
            count("no_first_post_touch_mss")
            continue
        mss_index = int(mss["index"])
        count("mss_confirmed")

        fvg = choose_fvg(
            candles, fvgs5, side, touch_index, mss_index,
            mode=mode, post_wait=post_wait, side_index=fvg5_side_index,
        )
        if fvg is None:
            count("no_fresh_fvg_for_selected_mode")
            continue
        fvg_index = int(fvg["created_index"])
        count("fresh_fvg_selected")

        fvg_low, fvg_high = float(fvg["low"]), float(fvg["high"])
        fvg_mid = float(fvg["mid"])
        retest_end = min(len(candles) - 2, fvg_index + RETEST_WAIT_BARS)
        for i in range(fvg_index + 1, retest_end + 1):
            bar = candles[i]
            close = _v(bar, "c")
            if close < fvg_low if side == "LONG" else close > fvg_high:
                count("fvg_invalidated_before_retest")
                break
            if not _fvg_touched(bar, fvg):
                continue
            count("fvg_first_retest")
            rejection = (
                close > fvg_mid and close > _v(bar, "o")
                if side == "LONG"
                else close < fvg_mid and close < _v(bar, "o")
            )
            # A failed first retest consumes this FVG; no later touch is reused.
            if not rejection:
                count("first_fvg_retest_no_rejection")
                break
            ctx = bias["contexts"][i]
            if ctx.get("bias") != expected or ctx.get("h4_structure") not in ("NEUTRAL", expected):
                count("retest_context_conflict")
                break

            h1i = bisect.bisect_right(h1_close_times, int(bar["close_t"])) - 1
            h4i = bisect.bisect_right(h4_close_times, int(bar["close_t"])) - 1
            if ema_filter:
                if h1i < 0 or h4i < 0:
                    count("ema_history_missing")
                    break
                values = (ema1_25[h1i], ema1_50[h1i], ema4_25[h4i], ema4_50[h4i])
                if any(x is None for x in values):
                    count("ema_not_ready")
                    break
                if side == "LONG":
                    aligned = ema1_25[h1i] > ema1_50[h1i] and ema4_25[h4i] > ema4_50[h4i]
                else:
                    aligned = ema1_25[h1i] < ema1_50[h1i] and ema4_25[h4i] < ema4_50[h4i]
                if not aligned:
                    count("ema_filter_rejected")
                    break
            if rvol_threshold is not None:
                avg_vol = vol_means[i - 1] if i > 0 else None
                if avg_vol is None or avg_vol <= 0:
                    count("rvol_history_missing")
                    break
                rvol = base_volumes[i] / avg_vol
                if rvol < rvol_threshold:
                    count("rvol_filter_rejected")
                    break
            else:
                avg_vol = vol_means[i - 1] if i > 0 else None
                rvol = base_volumes[i] / avg_vol if avg_vol else None

            if atr5[i] is None or atr5[i] <= 0:
                count("atr_unavailable")
                break
            buffer = 0.10 * float(atr5[i])
            stop = low - buffer if side == "LONG" else high + buffer
            if target_mode == "PARENT":
                target, target_source = _nearest_parent_liquidity_target(
                    candles, i, side, close, ctx,
                    h1, h1_structure, h1_zones,
                    h4, h4_structure, h4_zones,
                )
            else:
                target = _nearest_liquidity_target(
                    candles, structure5, ctx, i, side, close
                )
                target_source = "LTF_SWING_OR_DAILY_LEVEL" if target is not None else None
            if target is None:
                count("no_forward_liquidity_target")
                break
            rr = actual_rr(side, close, stop, target)
            if rr <= 0:
                count("invalid_stop_target_geometry")
                break

            signals.append({
                "signal_index": i,
                "side": side,
                "entry_mode": "NEXT_OPEN_AFTER_REJECTION",
                "entry_reference": close,
                "stop": stop,
                "target": float(target),
                "planned_rr": round(rr, 4),
                "poi_module": "V5_15M_POI_5M_MSS_FVG",
                "setup": f"15M_{zone['kind']}_FIRST_TOUCH_5M_MSS_{mode}_FVG_FIRST_RETEST",
                "liquidity_source": "15M_POI_FIRST_TOUCH",
                "bias": ctx.get("bias"),
                "block_type": zone["kind"],
                "confluences": ["15M_POI", "FIRST_5M_SWING_MSS", "FRESH_5M_FVG_RETEST"],
                "zone_created_index": zone["created_index"],
                "zone_source_index": zone["source_index"],
                "htf_poi_type": zone["kind"],
                "htf_poi_created_index": zone["created_index"],
                "htf_poi_source_index": zone["source_index"],
                "htf_poi_touch_index": touch_index,
                "ltf_mss_index": mss_index,
                "ltf_mss_swing_index": mss["swing_index"],
                "ltf_fvg_created_index": fvg_index,
                "rvol_5m": round(rvol, 4) if rvol is not None else None,
                "target_source": target_source,
                "target_mode": target_mode,
                "ema_filter": ema_filter,
                "rvol_filter": rvol_threshold,
            })
            count("signals_created")
            break

    # A single strategy cannot open many duplicate positions on the same bar.
    # Keep the candidate with the strongest executable-at-signal RR.
    dedup = {}
    for signal in signals:
        key = (int(signal["signal_index"]), signal["side"])
        if key not in dedup or signal["planned_rr"] > dedup[key]["planned_rr"]:
            dedup[key] = signal
    signals = sorted(dedup.values(), key=lambda x: (x["signal_index"], x["side"]))
    return signals, {
        "status": "COMPLETED",
        "zones_15m": len(zones15),
        "ob_aob_15m": len(obs15),
        "fvg_15m": len(fvgs15),
        "fvg_5m": len(fvgs5),
        "candidate_signals": len(signals),
        **reject,
    }


def _segment_ranges(n):
    train_end = int(n * 0.60)
    validation_end = int(n * 0.80)
    return {
        "train": (0, train_end),
        "validation": (train_end, validation_end),
        "test": (validation_end, n),
    }


def _run_segment(candles, signals, bounds, rr, fee_bps, slippage_bps):
    start, end = bounds
    return _simulate(
        candles, signals,
        fee_bps=fee_bps, slippage_bps=slippage_bps,
        max_hold=MAX_HOLD_BARS,
        start_index=start, end_index=end,
        min_rr=rr,
    )


def _enrich_trades(candles, signals, trades, variant, rr):
    by_entry = {
        (int(candles[int(s["signal_index"]) + 1]["t"]), s["side"]): s
        for s in signals if int(s["signal_index"]) + 1 < len(candles)
    }
    out = []
    for trade in trades:
        row = dict(trade)
        signal = by_entry.get((int(trade["entry_time"]), trade["side"]), {})
        row["variant"] = variant
        row["rr_gate"] = rr
        row["signal_index"] = signal.get("signal_index")
        row["planned_rr_at_signal"] = signal.get("planned_rr")
        row["htf_poi_touch_index"] = signal.get("htf_poi_touch_index")
        row["ltf_mss_index"] = signal.get("ltf_mss_index")
        row["ltf_fvg_created_index"] = signal.get("ltf_fvg_created_index")
        row["target_source"] = signal.get("target_source")
        row["rvol_5m"] = signal.get("rvol_5m")
        out.append(row)
    return out


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=1460)
    parser.add_argument("--max-candles", type=int, default=430000)
    parser.add_argument("--source", choices=("api", "archive", "auto"), default="archive")
    parser.add_argument("--fee-bps", type=float, default=5.0)
    parser.add_argument("--slippage-bps", type=float, default=2.0)
    parser.add_argument("--output-dir", default="reports/poi_refinement_v5")
    args = parser.parse_args()

    candles = fetch_history("5m", args.days, max_candles=args.max_candles, source=args.source)
    if len(candles) < args.days * 288 * 0.95:
        raise RuntimeError(f"Insufficient 5m history: {len(candles)} candles")
    gaps = sum(
        int(b["t"]) - int(a["t"]) != 300_000
        for a, b in zip(candles, candles[1:])
    )
    ranges = _segment_ranges(len(candles))
    start_utc = __import__("datetime").datetime.fromtimestamp(
        candles[0]["t"] / 1000, __import__("datetime").timezone.utc
    ).isoformat()
    end_utc = __import__("datetime").datetime.fromtimestamp(
        candles[-1]["close_t"] / 1000, __import__("datetime").timezone.utc
    ).isoformat()

    specs = [
        ("PRE_MSS_LAST_FRESH_PARENT", "PRE_MSS_LAST_FRESH", "PARENT", False, None, 24),
        ("POST_MSS_12_PARENT", "POST_MSS_12", "PARENT", False, None, 12),
        ("POST_MSS_24_PARENT", "POST_MSS_24", "PARENT", False, None, 24),
        ("HYBRID_24_PARENT", "HYBRID_24", "PARENT", False, None, 24),
        ("POST_MSS_24_LTF_TARGET", "POST_MSS_24", "LTF", False, None, 24),
        ("POST_MSS_24_EMA_PARENT", "POST_MSS_24", "PARENT", True, None, 24),
        ("POST_MSS_24_RVOL12_PARENT", "POST_MSS_24", "PARENT", False, 1.2, 24),
        ("POST_MSS_24_EMA_RVOL12_PARENT", "POST_MSS_24", "PARENT", True, 1.2, 24),
    ]
    results = {}
    all_trade_rows = []
    selected = []
    for name, mode, target_mode, ema_filter, rvol, post_wait in specs:
        signals, diagnostics = _make_signals(
            candles, mode, target_mode, ema_filter, rvol, post_wait
        )
        threshold_results = {}
        train_eligible = []
        for rr in RR_LEVELS:
            segments = {}
            for segment, bounds in ranges.items():
                trades = _run_segment(
                    candles, signals, bounds, rr, args.fee_bps, args.slippage_bps
                )
                enriched = _enrich_trades(candles, signals, trades, name, rr)
                segments[segment] = _metrics(enriched)
                if segment == "train":
                    train_eligible.append((rr, segments[segment]))
                all_trade_rows.extend(enriched)
            threshold_results[str(rr)] = segments

        eligible = [
            (rr, stats) for rr, stats in train_eligible
            if stats["trades"] >= 30 and stats["profit_factor"] not in (None, "inf")
            and float(stats["profit_factor"]) > 1.0
            and float(stats["expectancy_net_r"]) > 0
        ]
        if eligible:
            chosen_rr, chosen_stats = max(eligible, key=lambda x: x[1]["expectancy_net_r"])
            reason = "BEST_TRAIN_EXPECTANCY_AMONG_RR_GATES_WITH_30_TRADES_AND_PF_GT_1"
            selected_result = threshold_results[str(chosen_rr)]
            selected.append({
                "variant": name,
                "rr": chosen_rr,
                "train": chosen_stats,
                "validation": selected_result["validation"],
                "test": selected_result["test"],
            })
        else:
            chosen_rr, reason = None, "NO_TRAIN_EDGE_MEETING_SAMPLE_AND_PF_GATE"
        results[name] = {
            "candidate_signals": len(signals),
            "diagnostics": diagnostics,
            "rr_thresholds": threshold_results,
            "frozen_train_selection_rr": chosen_rr,
            "selection_reason": reason,
        }

    fee_sensitivity = {}
    for choice in selected:
        name, rr = choice["variant"], choice["rr"]
        spec = next(x for x in specs if x[0] == name)
        _, mode, target_mode, ema_filter, rvol, post_wait = spec
        signals, _ = _make_signals(candles, mode, target_mode, ema_filter, rvol, post_wait)
        fee_sensitivity[name] = {}
        for fee in (2.0, 5.0, 10.0):
            trades = _run_segment(
                candles, signals, ranges["test"], rr, fee, args.slippage_bps
            )
            fee_sensitivity[name][str(fee)] = _metrics(trades)

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    report = {
        "engine": "ChartLab POI Refinement V5",
        "symbol": "BTCUSDT",
        "source": args.source,
        "timeframe": "5m",
        "time_range_utc": {"start": start_utc, "end": end_utc},
        "candles": len(candles),
        "interval_gaps": gaps,
        "fee_bps_per_side": args.fee_bps,
        "slippage_bps_per_side": args.slippage_bps,
        "split": {
            "train": {"start": ranges["train"][0], "end": ranges["train"][1]},
            "validation": {"start": ranges["validation"][0], "end": ranges["validation"][1]},
            "test": {"start": ranges["test"][0], "end": ranges["test"][1]},
        },
        "rules": {
            "bias": "causal completed HTF bias from the SMC engine; 4H structure must align or be neutral at POI touch, MSS and retest",
            "poi": "15M OB/AOB/FVG; first touch only, consumed even when context or rejection fails",
            "mss": "first confirmed post-touch 5M swing only; body-close break; no later-pivot substitution",
            "fvg": "fresh first FVG retest; compare pre-MSS-only against first post-MSS displacement FVG and hybrid",
            "execution": "next 5M open after first FVG retest directional close; actual RR rechecked at fill",
            "stop": "beyond 15M POI distal edge plus 0.10 x 5M ATR",
            "target": "nearest confirmed liquidity target using either 1H/4H parent structure/POIs or LTF swing/daily levels",
            "holding": "maximum 24 hours",
            "costs": "5 bps taker fee + 2 bps slippage each side by default",
        },
        "selection_policy": "RR is frozen using train only; eligibility requires >=30 train trades, PF>1 and positive expectancy. Validation/test never select parameters.",
        "variants": results,
        "selected_candidates": selected,
        "test_fee_sensitivity": fee_sensitivity,
        "selection_warning": "No variant is declared tradable unless validation and untouched test also show adequate sample, PF>1 and positive expectancy.",
    }
    report_path = out_dir / "poi_refinement_v5_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    csv_path = out_dir / "poi_refinement_v5_all_trades.csv"
    fields = sorted({key for row in all_trade_rows for key in row})
    with csv_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(all_trade_rows)

    summary = {
        "candles": len(candles),
        "start_utc": start_utc,
        "end_utc": end_utc,
        "gaps": gaps,
        "variants": {
            name: {
                "candidate_signals": value["candidate_signals"],
                "selected_rr": value["frozen_train_selection_rr"],
                "train": (
                    value["rr_thresholds"][str(value["frozen_train_selection_rr"])]["train"]
                    if value["frozen_train_selection_rr"] is not None else None
                ),
                "validation": (
                    value["rr_thresholds"][str(value["frozen_train_selection_rr"])]["validation"]
                    if value["frozen_train_selection_rr"] is not None else None
                ),
                "test": (
                    value["rr_thresholds"][str(value["frozen_train_selection_rr"])]["test"]
                    if value["frozen_train_selection_rr"] is not None else None
                ),
            }
            for name, value in results.items()
        },
        "selected_candidates": selected,
    }
    print("POI_REFINEMENT_V5_SUMMARY=" + json.dumps(summary))
    print(f"REPORT={report_path}")
    print(f"TRADES={csv_path}")


if __name__ == "__main__":
    main()
