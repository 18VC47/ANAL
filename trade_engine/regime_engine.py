"""Dual-regime BTC strategy engine and fee-aware chronological backtester.

Trend: 4H/1H EMA alignment + 1H Donchian breakout + 15M retest.
Range: low 4H ADX + tight EMA spread + 15M Bollinger re-entry and RSI.
Research-only: completed candles, next-bar-open entries, conservative stop-first fills.
"""
from bisect import bisect_right
from math import sqrt
from datetime import datetime, timezone

DEFAULT_PARAMS = {
    "breakout_retest": {
        "donchian_lookback": 20, "adx_min": 18.0, "retest_tolerance_atr": 0.15,
        "retest_bars": 8, "target_r": 2.0, "stop_buffer_atr": 0.10,
    },
    "mean_reversion": {
        "adx_max": 22.0, "ema_spread_max": 0.012, "bb_deviations": 2.0,
        "rsi_long_max": 38.0, "rsi_short_min": 62.0,
        "min_reward_risk": 1.20, "stop_buffer_atr": 0.10,
    },
}


def ema(values, period):
    if not values:
        return []
    alpha = 2.0 / (period + 1.0)
    out = [float(values[0])]
    for value in values[1:]:
        out.append(alpha * float(value) + (1.0 - alpha) * out[-1])
    return out


def true_ranges(candles):
    out = []
    for i, c in enumerate(candles):
        high, low = float(c["h"]), float(c["l"])
        if i == 0:
            out.append(high - low)
        else:
            prev = float(candles[i - 1]["c"])
            out.append(max(high - low, abs(high - prev), abs(low - prev)))
    return out


def atr_series(candles, period=14):
    tr = true_ranges(candles)
    out = [None] * len(candles)
    if len(tr) < period:
        return out
    current = sum(tr[:period]) / period
    out[period - 1] = current
    for i in range(period, len(tr)):
        current = (current * (period - 1) + tr[i]) / period
        out[i] = current
    return out


def rsi_series(candles, period=14):
    closes = [float(c["c"]) for c in candles]
    out = [None] * len(closes)
    if len(closes) <= period:
        return out
    gains, losses = [], []
    for i in range(1, len(closes)):
        change = closes[i] - closes[i - 1]
        gains.append(max(change, 0.0))
        losses.append(max(-change, 0.0))
    gain = sum(gains[:period]) / period
    loss = sum(losses[:period]) / period

    def value(g, l):
        if l <= 1e-15:
            return 100.0 if g > 0 else 50.0
        rs = g / l
        return 100.0 - 100.0 / (1.0 + rs)

    out[period] = value(gain, loss)
    for i in range(period + 1, len(closes)):
        gain = (gain * (period - 1) + gains[i - 1]) / period
        loss = (loss * (period - 1) + losses[i - 1]) / period
        out[i] = value(gain, loss)
    return out


def adx_series(candles, period=14):
    n = len(candles)
    out = [None] * n
    if n < period * 2:
        return out
    tr = true_ranges(candles)
    plus_dm, minus_dm = [0.0] * n, [0.0] * n
    for i in range(1, n):
        up = float(candles[i]["h"]) - float(candles[i - 1]["h"])
        down = float(candles[i - 1]["l"]) - float(candles[i]["l"])
        plus_dm[i] = up if up > down and up > 0 else 0.0
        minus_dm[i] = down if down > up and down > 0 else 0.0
    sm_tr = sum(tr[1:period + 1])
    sm_plus = sum(plus_dm[1:period + 1])
    sm_minus = sum(minus_dm[1:period + 1])
    dx = [None] * n
    for i in range(period, n):
        if i > period:
            sm_tr += tr[i] - sm_tr / period
            sm_plus += plus_dm[i] - sm_plus / period
            sm_minus += minus_dm[i] - sm_minus / period
        if sm_tr <= 1e-15:
            dx[i] = 0.0
        else:
            pdi, mdi = 100.0 * sm_plus / sm_tr, 100.0 * sm_minus / sm_tr
            denom = pdi + mdi
            dx[i] = 0.0 if denom <= 1e-15 else 100.0 * abs(pdi - mdi) / denom
    seed = [x for x in dx[period:period * 2] if x is not None]
    if len(seed) < period:
        return out
    current = sum(seed) / period
    out[period * 2 - 1] = current
    for i in range(period * 2, n):
        if dx[i] is not None:
            current = (current * (period - 1) + dx[i]) / period
            out[i] = current
    return out


def bollinger(candles, period=20, deviations=2.0):
    closes = [float(c["c"]) for c in candles]
    middle, upper, lower = [None] * len(closes), [None] * len(closes), [None] * len(closes)
    for i in range(period - 1, len(closes)):
        window = closes[i - period + 1:i + 1]
        avg = sum(window) / period
        sd = sqrt(sum((x - avg) ** 2 for x in window) / period)
        middle[i], upper[i], lower[i] = avg, avg + deviations * sd, avg - deviations * sd
    return middle, upper, lower


def aggregate(candles, minutes):
    """Aggregate complete UTC-aligned bars from completed 15M candles."""
    width, expected = minutes * 60 * 1000, minutes // 15
    buckets = {}
    for c in candles:
        key = (int(c["t"]) // width) * width
        b = buckets.setdefault(key, {
            "t": key, "o": float(c["o"]), "h": float(c["h"]),
            "l": float(c["l"]), "c": float(c["c"]),
            "v": float(c.get("v") or 0), "close_t": int(c["close_t"]), "_count": 0,
        })
        if b["_count"]:
            b["h"] = max(b["h"], float(c["h"]))
            b["l"] = min(b["l"], float(c["l"]))
            b["c"] = float(c["c"])
            b["v"] += float(c.get("v") or 0)
            b["close_t"] = int(c["close_t"])
        b["_count"] += 1
    result = []
    for key in sorted(buckets):
        bar = buckets[key]
        if bar["_count"] == expected:
            bar.pop("_count", None)
            result.append(bar)
    return result


def _mapped_indices(source, target):
    close_times = [int(x["close_t"]) for x in source]
    return [bisect_right(close_times, int(x["close_t"])) - 1 for x in target]


def _trend_at(candles, index, e50, e200):
    if index < 199:
        return "UNKNOWN"
    close = float(candles[index]["c"])
    if close > e50[index] > e200[index]:
        return "BULLISH"
    if close < e50[index] < e200[index]:
        return "BEARISH"
    return "NEUTRAL"


def _is_range(h4, index, adx, e50, e200, params=None):
    params = params or DEFAULT_PARAMS["mean_reversion"]
    if index < 199 or adx[index] is None:
        return False
    spread = abs(e50[index] - e200[index]) / max(float(h4[index]["c"]), 1e-12)
    return adx[index] < float(params["adx_max"]) and spread <= float(params["ema_spread_max"])


def _metrics(trades, fee_bps, slippage_bps):
    def summary(items):
        wins = [x for x in items if x["net_r"] > 0]
        losses = [x for x in items if x["net_r"] <= 0]
        win_sum, loss_sum = sum(x["net_r"] for x in wins), abs(sum(x["net_r"] for x in losses))
        pf = win_sum / loss_sum if loss_sum > 1e-12 else (99.0 if wins else None)
        total_r = sum(x["net_r"] for x in items)
        return {
            "trades": len(items), "wins": len(wins), "losses": len(losses),
            "win_rate_pct": round(100.0 * len(wins) / len(items), 2) if items else 0.0,
            "profit_factor": round(pf, 3) if pf is not None else None,
            "expectancy_r": round(total_r / len(items), 4) if items else 0.0,
            "total_net_r": round(total_r, 3),
        }
    equity = peak = 1.0
    drawdown = 0.0
    for trade in trades:
        equity *= max(0.0, 1.0 + trade["net_return_pct"] / 100.0)
        peak = max(peak, equity)
        if peak:
            drawdown = max(drawdown, (peak - equity) / peak)
    result = summary(trades)
    result.update({
        "net_return_pct": round((equity - 1.0) * 100.0, 2),
        "max_drawdown_pct": round(drawdown * 100.0, 2),
        "fees_bps_per_side": fee_bps, "slippage_bps_per_side": slippage_bps,
        "by_side": {
            side: summary([x for x in trades if x["side"] == side])
            for side in ("LONG", "SHORT")
        },
    })
    return result


def _simulate(candles, signals, fee_bps, slippage_bps, max_hold=96, start_index=0, end_index=None):
    trades, i = [], max(0, int(start_index))
    end_index = min(len(candles), int(end_index) if end_index is not None else len(candles))
    cost_rate = 2.0 * (fee_bps + slippage_bps) / 10000.0
    while i < end_index - 1:
        signal = signals.get(i)
        if signal is None:
            i += 1
            continue
        entry_i = i + 1
        entry = float(candles[entry_i]["o"])
        stop, target, side = float(signal["stop"]), float(signal["target"]), signal["side"]
        risk = entry - stop if side == "LONG" else stop - entry
        valid = stop < entry < target if side == "LONG" else target < entry < stop
        reward = target - entry if side == "LONG" else entry - target
        actual_rr = reward / risk if risk > 0 else 0.0
        cost_r = cost_rate * entry / risk if risk > 0 else float("inf")
        minimum_rr = float(signal.get("minimum_entry_rr", 0.0))
        # Do not count fills where the next-open gap destroys the planned R:R
        # or round-trip fees/slippage consume more than 0.25R.
        if (entry <= 0 or not valid or risk <= max(entry * 0.00015, 1e-12)
                or actual_rr < minimum_rr or cost_r > 0.25):
            i += 1
            continue
        exit_i = min(entry_i + max_hold, end_index - 1)
        exit_price, outcome = float(candles[exit_i]["c"]), "time_exit"
        for j in range(entry_i, exit_i + 1):
            bar = candles[j]
            stop_hit = float(bar["l"]) <= stop if side == "LONG" else float(bar["h"]) >= stop
            target_hit = float(bar["h"]) >= target if side == "LONG" else float(bar["l"]) <= target
            if stop_hit:
                opening = float(bar["o"])
                # A gap through the stop is filled at the worse opening price.
                exit_price = min(opening, stop) if side == "LONG" else max(opening, stop)
                exit_i, outcome = j, "loss"
                break
            if target_hit:
                exit_price, exit_i, outcome = target, j, "win"
                break
        direction = 1.0 if side == "LONG" else -1.0
        gross_r = direction * (exit_price - entry) / risk
        net_r = gross_r - cost_rate * entry / risk
        net_pct = (direction * (exit_price - entry) / entry - cost_rate) * 100.0
        trades.append({
            "strategy": signal["strategy"], "side": side,
            "entry_time": int(candles[entry_i]["t"]), "exit_time": int(candles[exit_i]["t"]),
            "entry": round(entry, 2), "stop": round(stop, 2), "target": round(target, 2),
            "exit": round(exit_price, 2), "outcome": outcome,
            "gross_r": round(gross_r, 4), "net_r": round(net_r, 4),
            "entry_rr": round(actual_rr, 4), "cost_r": round(cost_r, 4),
            "net_return_pct": round(net_pct, 5),
        })
        i = exit_i + 1
    return trades


def _make_signals(candles, h1, h4, params=None):
    params = params or DEFAULT_PARAMS
    trend_p = {**DEFAULT_PARAMS["breakout_retest"], **(params.get("breakout_retest") or {})}
    range_p = {**DEFAULT_PARAMS["mean_reversion"], **(params.get("mean_reversion") or {})}
    n = len(candles)
    h1_map, h4_map = _mapped_indices(h1, candles), _mapped_indices(h4, candles)
    h1c, h4c = [float(x["c"]) for x in h1], [float(x["c"]) for x in h4]
    h1e50, h1e200 = ema(h1c, 50), ema(h1c, 200)
    h4e50, h4e200 = ema(h4c, 50), ema(h4c, 200)
    adx4, atr15, rsi15 = adx_series(h4), atr_series(candles), rsi_series(candles)
    bb_mid, bb_upper, bb_lower = bollinger(candles, 20, float(range_p["bb_deviations"]))
    signals = {"breakout_retest": {}, "mean_reversion": {}}
    pending, previous_h1 = None, -1
    lookback = int(trend_p["donchian_lookback"])
    retest_bars = int(trend_p["retest_bars"])

    for i in range(n):
        hidx, h4idx = h1_map[i], h4_map[i]
        if hidx >= 0 and hidx != previous_h1:
            previous_h1 = hidx
            if hidx >= lookback and h4idx >= 199 and adx4[h4idx] is not None:
                t1 = _trend_at(h1, hidx, h1e50, h1e200)
                t4 = _trend_at(h4, h4idx, h4e50, h4e200)
                prior = h1[hidx - lookback:hidx]
                hi = max(float(x["h"]) for x in prior)
                lo = min(float(x["l"]) for x in prior)
                if t1 == t4 == "BULLISH" and adx4[h4idx] >= float(trend_p["adx_min"]) and h1c[hidx] > hi:
                    pending = {"side": "LONG", "level": hi, "break_i": i, "expiry": i + retest_bars}
                elif t1 == t4 == "BEARISH" and adx4[h4idx] >= float(trend_p["adx_min"]) and h1c[hidx] < lo:
                    pending = {"side": "SHORT", "level": lo, "break_i": i, "expiry": i + retest_bars}

        if pending and i > pending["break_i"] and i <= pending["expiry"] and atr15[i] is not None and i >= 4:
            level, side, bar, prev = pending["level"], pending["side"], candles[i], candles[i - 1]
            tol = float(trend_p["retest_tolerance_atr"]) * atr15[i]
            touched = float(bar["l"]) <= level + tol and float(bar["h"]) >= level - tol
            buffer = float(trend_p["stop_buffer_atr"]) * atr15[i]
            if side == "LONG":
                confirm = touched and float(bar["c"]) > level and float(bar["c"]) > float(bar["o"]) and float(bar["c"]) > float(prev["c"])
                stop = min(float(x["l"]) for x in candles[i - 3:i + 1]) - buffer
                target = float(bar["c"]) + float(trend_p["target_r"]) * (float(bar["c"]) - stop)
            else:
                confirm = touched and float(bar["c"]) < level and float(bar["c"]) < float(bar["o"]) and float(bar["c"]) < float(prev["c"])
                stop = max(float(x["h"]) for x in candles[i - 3:i + 1]) + buffer
                target = float(bar["c"]) - float(trend_p["target_r"]) * (stop - float(bar["c"]))
            risk = float(bar["c"]) - stop if side == "LONG" else stop - float(bar["c"])
            if confirm and 0 < risk <= 2.5 * atr15[i]:
                signals["breakout_retest"][i] = {"strategy": "breakout_retest", "side": side, "stop": stop, "target": target, "minimum_entry_rr": 1.25}
                pending = None
            elif i >= pending["expiry"]:
                pending = None
        elif pending and i > pending["expiry"]:
            pending = None

        if atr15[i] is None or rsi15[i] is None or bb_mid[i] is None or h4idx < 199:
            continue
        if not _is_range(h4, h4idx, adx4, h4e50, h4e200, range_p):
            continue
        bar = candles[i]
        buffer = float(range_p["stop_buffer_atr"]) * atr15[i]
        if float(bar["l"]) < bb_lower[i] and float(bar["c"]) > bb_lower[i] and rsi15[i] <= float(range_p["rsi_long_max"]) and float(bar["c"]) > float(bar["o"]):
            stop, target, ref = float(bar["l"]) - buffer, bb_mid[i], float(bar["c"])
            risk, reward = ref - stop, target - ref
            if risk > 0 and reward >= float(range_p["min_reward_risk"]) * risk:
                signals["mean_reversion"][i] = {"strategy": "mean_reversion", "side": "LONG", "stop": stop, "target": target, "minimum_entry_rr": float(range_p["min_reward_risk"])}
        elif float(bar["h"]) > bb_upper[i] and float(bar["c"]) < bb_upper[i] and rsi15[i] >= float(range_p["rsi_short_min"]) and float(bar["c"]) < float(bar["o"]):
            stop, target, ref = float(bar["h"]) + buffer, bb_mid[i], float(bar["c"])
            risk, reward = stop - ref, ref - target
            if risk > 0 and reward >= float(range_p["min_reward_risk"]) * risk:
                signals["mean_reversion"][i] = {"strategy": "mean_reversion", "side": "SHORT", "stop": stop, "target": target, "minimum_entry_rr": float(range_p["min_reward_risk"])}
    return signals


def _section(candles, signals, start, fee_bps, slippage_bps, end=None):
    result = {}
    for name, mapping in signals.items():
        trades = _simulate(candles, mapping, fee_bps, slippage_bps,
                           start_index=start, end_index=end)
        result[name] = {"metrics": _metrics(trades, fee_bps, slippage_bps),
                        "trades_sample": trades[-20:]}
    return result


def _grid():
    trend = []
    for lookback in (20, 30):
        for adx_min in (18.0, 22.0):
            for tolerance in (0.15, 0.30):
                for retest_bars in (4, 8):
                    for target_r in (1.5, 2.0):
                        trend.append({
                            "donchian_lookback": lookback, "adx_min": adx_min,
                            "retest_tolerance_atr": tolerance, "retest_bars": retest_bars,
                            "target_r": target_r, "stop_buffer_atr": 0.10,
                        })
    meanrev = []
    for adx_max in (18.0, 22.0, 26.0):
        for spread in (0.012, 0.018):
            for deviations in (1.5, 2.0):
                for rsi in ((35.0, 65.0), (40.0, 60.0)):
                    for min_rr in (1.0, 1.2):
                        meanrev.append({
                            "adx_max": adx_max, "ema_spread_max": spread,
                            "bb_deviations": deviations, "rsi_long_max": rsi[0],
                            "rsi_short_min": rsi[1], "min_reward_risk": min_rr,
                            "stop_buffer_atr": 0.10,
                        })
    return {"breakout_retest": trend, "mean_reversion": meanrev}


def _rank_score(metrics):
    # Train-only selection: reward positive expectancy, penalise drawdown,
    # and mildly penalise very small samples. Validation/test never rank candidates.
    count = metrics["trades"]
    if count < 12:
        return -999.0
    pf = metrics["profit_factor"] or 0.0
    if (metrics["expectancy_r"] <= 0 or pf < 1.0
            or metrics["max_drawdown_pct"] > 20.0):
        return -999.0
    return (metrics["expectancy_r"] * min(1.0, count / 30.0)
            + min(pf, 3.0) * 0.015
            - metrics["max_drawdown_pct"] * 0.002)


def _select_training_candidate(strategy, candidates, candles, h1, h4, train_start, train_end, fee_bps, slippage_bps):
    ranked = []
    for params in candidates:
        signals = _make_signals(candles, h1, h4, {strategy: params})
        trades = _simulate(candles, signals[strategy], fee_bps, slippage_bps,
                           start_index=train_start, end_index=train_end)
        metrics = _metrics(trades, fee_bps, slippage_bps)
        ranked.append({
            "params": params, "metrics": metrics,
            "selection_score": round(_rank_score(metrics), 6),
        })
    ranked.sort(key=lambda x: (x["selection_score"], x["metrics"]["expectancy_r"],
                               x["metrics"]["trades"]), reverse=True)
    chosen = ranked[0] if ranked and ranked[0]["selection_score"] > -900 else None
    return chosen, ranked[:5], len(ranked)


def _segment_pass(metrics):
    return (
        metrics.get("trades", 0) >= 8
        and (metrics.get("profit_factor") or 0) >= 1.05
        and metrics.get("expectancy_r", 0) > 0
        and metrics.get("max_drawdown_pct", 100) <= 20.0
    )


def run_regime_backtest(candles, fee_bps=5.0, slippage_bps=2.0):
    """Tune on first 65%, validate on next 17.5%, test once on final 17.5%."""
    if len(candles) < 8000:
        return {"status": "insufficient_data", "candles": len(candles),
                "reason": "Need at least 8,000 completed 15M candles for meaningful train/validation/test windows and 4H EMA200 context."}
    ordered = sorted(candles, key=lambda x: int(x["t"]))
    h1, h4 = aggregate(ordered, 60), aggregate(ordered, 240)
    if len(h1) < 200 or len(h4) < 200:
        return {"status": "insufficient_data", "candles": len(ordered),
                "reason": "Need at least 200 complete 1H and 4H candles."}
    h4_map = _mapped_indices(h4, ordered)
    warmup = next((i for i, idx in enumerate(h4_map) if idx >= 199), len(ordered))
    train_end, validation_end = int(len(ordered) * 0.65), int(len(ordered) * 0.825)
    if train_end <= warmup + 1000 or validation_end <= train_end + 500 or len(ordered) <= validation_end + 500:
        return {"status": "insufficient_data", "candles": len(ordered),
                "reason": "Not enough candles after 4H EMA200 warm-up for three separate chronological segments."}

    grids = _grid()
    selected, optimisation = {}, {}
    sections = {"training": {}, "validation": {}, "test": {}}
    segments = {
        "training": (warmup, train_end),
        "validation": (train_end, validation_end),
        "test": (validation_end, len(ordered)),
    }
    for strategy, candidates in grids.items():
        chosen, top, count = _select_training_candidate(
            strategy, candidates, ordered, h1, h4, warmup, train_end, fee_bps, slippage_bps
        )
        optimisation[strategy] = {
            "candidate_count": count,
            "selection_method": "Highest risk-penalised expectancy on training segment only; min 12 training trades",
            "top_training_candidates": top,
        }
        if chosen is None:
            optimisation[strategy]["status"] = "no_candidate_with_minimum_training_sample"
            continue
        selected[strategy] = chosen["params"]
        optimisation[strategy]["selected_params"] = chosen["params"]
        optimisation[strategy]["training_metrics"] = chosen["metrics"]
        optimisation[strategy]["status"] = "selected_on_training_only"

        signals = _make_signals(ordered, h1, h4, {strategy: chosen["params"]})
        for section_name, (start, end) in segments.items():
            trades = _simulate(ordered, signals[strategy], fee_bps, slippage_bps,
                               start_index=start, end_index=end)
            sections[section_name][strategy] = {
                "metrics": _metrics(trades, fee_bps, slippage_bps),
                "trades_sample": trades[-20:],
            }
        val_metrics = sections["validation"][strategy]["metrics"]
        test_metrics = sections["test"][strategy]["metrics"]
        optimisation[strategy]["validation_pass"] = _segment_pass(val_metrics)
        optimisation[strategy]["test_pass"] = _segment_pass(test_metrics)
        optimisation[strategy]["live_gate_pass"] = (
            optimisation[strategy]["validation_pass"] and optimisation[strategy]["test_pass"]
        )

    full_sample = {}
    for strategy, params in selected.items():
        signals = _make_signals(ordered, h1, h4, {strategy: params})
        trades = _simulate(ordered, signals[strategy], fee_bps, slippage_bps, start_index=warmup)
        full_sample[strategy] = {"metrics": _metrics(trades, fee_bps, slippage_bps),
                                 "trades_sample": trades[-20:]}

    return {
        "status": "complete", "engine": "dual_regime_v3_train_validate_test",
        "symbol": "BTCUSDT", "execution_timeframe": "15m",
        "candles": len(ordered), "h1_candles": len(h1), "h4_candles": len(h4),
        "data_start_utc": datetime.fromtimestamp(int(ordered[0]["t"]) / 1000, timezone.utc).isoformat(),
        "data_end_utc": datetime.fromtimestamp(int(ordered[-1]["close_t"]) / 1000, timezone.utc).isoformat(),
        "warmup_end_utc": datetime.fromtimestamp(int(ordered[warmup]["t"]) / 1000, timezone.utc).isoformat(),
        "training_end_utc": datetime.fromtimestamp(int(ordered[train_end]["t"]) / 1000, timezone.utc).isoformat(),
        "validation_end_utc": datetime.fromtimestamp(int(ordered[validation_end]["t"]) / 1000, timezone.utc).isoformat(),
        "segments": {
            name: {"start_utc": datetime.fromtimestamp(int(ordered[start]["t"]) / 1000, timezone.utc).isoformat(),
                   "end_utc": datetime.fromtimestamp(int(ordered[end - 1]["close_t"]) / 1000, timezone.utc).isoformat(),
                   "candles": end - start}
            for name, (start, end) in segments.items()
        },
        "selected_params": selected,
        "optimisation": optimisation,
        "training": sections["training"],
        "validation": sections["validation"],
        "test": sections["test"],
        "out_of_sample": sections["test"],
        "full_sample": full_sample,
        "assumptions": {
            "parameter_selection": "Candidates ranked only on the first 65% training segment; validation and final test are not used to select parameters.",
            "validation": "Next 17.5% chronological segment; gate requires >=8 trades, PF>=1.05, positive expectancy, max drawdown <=20%.",
            "final_test": "Last 17.5% untouched chronological segment; same gate as validation.",
            "entry": "Next 15M candle open after completed signal candle.",
            "same_bar_stop_and_target": "Stop first; stop gaps fill at the worse opening price.",
            "max_holding_bars": 96, "fee_bps_per_side": fee_bps,
            "slippage_bps_per_side": slippage_bps,
            "funding": "Not included; spot OHLCV backtest only. Futures funding and contract mechanics must be modeled before perpetual use.",
            "entry_filters": "Reject if next-open actual R:R is below the strategy minimum or round-trip fee+slippage estimate exceeds 0.25R.",
            "position_sizing": "1x unlevered return series; R metrics use initial stop distance.",
        },
        "warning": "Research only. Parameter selection can overfit the training segment. Do not deploy unless both chronological validation and untouched final test pass; repeat on additional market periods.",
    }


def _live_features(data, bb_deviations=2.0):
    m15, h1, h4 = data.get("15m", []), data.get("1h", []), data.get("4h", [])
    if len(m15) < 40 or len(h1) < 200 or len(h4) < 200:
        return None
    h1c, h4c = [float(x["c"]) for x in h1], [float(x["c"]) for x in h4]
    mid, upper, lower = bollinger(m15, 20, float(bb_deviations))
    return {
        "m15": m15, "h1": h1, "h4": h4, "atr": atr_series(m15),
        "rsi": rsi_series(m15), "mid": mid, "upper": upper, "lower": lower,
        "h1e50": ema(h1c, 50), "h1e200": ema(h1c, 200),
        "h4e50": ema(h4c, 50), "h4e200": ema(h4c, 200),
        "adx4": adx_series(h4),
    }


def find_regime_setups(data, params=None):
    """Return confirmed completed-candle signals using training-selected parameters only."""
    params = params or {}
    trend_enabled = bool(params.get("breakout_retest"))
    range_enabled = bool(params.get("mean_reversion"))
    trend_p = params.get("breakout_retest")
    range_p = params.get("mean_reversion")
    if not trend_enabled and not range_enabled:
        return []
    trend_p = {**DEFAULT_PARAMS["breakout_retest"], **(trend_p or {})}
    range_p = {**DEFAULT_PARAMS["mean_reversion"], **(range_p or {})}
    f = _live_features(data, range_p["bb_deviations"])
    if not f:
        return []
    m15, h1, h4 = f["m15"], f["h1"], f["h4"]
    i, h1i, h4i = len(m15) - 1, len(h1) - 1, len(h4) - 1
    bar, prev, atr = m15[i], m15[i - 1], f["atr"][i]
    if atr is None or f["adx4"][h4i] is None:
        return []
    trend1 = _trend_at(h1, h1i, f["h1e50"], f["h1e200"])
    trend4 = _trend_at(h4, h4i, f["h4e50"], f["h4e200"])
    out = []

    if trend_enabled and trend1 == trend4 and trend1 in ("BULLISH", "BEARISH") and f["adx4"][h4i] >= float(trend_p["adx_min"]):
        side = "LONG" if trend1 == "BULLISH" else "SHORT"
        lookback = int(trend_p["donchian_lookback"])
        recent_h1_bars = max(2, (int(trend_p["retest_bars"]) + 3) // 4 + 1)
        for bi in range(max(lookback, len(h1) - recent_h1_bars), len(h1)):
            prior = h1[bi - lookback:bi]
            if len(prior) < lookback:
                continue
            level = max(float(x["h"]) for x in prior) if side == "LONG" else min(float(x["l"]) for x in prior)
            broke = float(h1[bi]["c"]) > level if side == "LONG" else float(h1[bi]["c"]) < level
            elapsed_ms = int(bar["t"]) - int(h1[bi]["close_t"])
            if (not broke or elapsed_ms <= 0
                    or elapsed_ms > int(trend_p["retest_bars"]) * 15 * 60 * 1000):
                continue
            tol = float(trend_p['retest_tolerance_atr']) * atr
            touched = float(bar["l"]) <= level + tol and float(bar["h"]) >= level - tol
            if side == "LONG":
                confirm = touched and float(bar["c"]) > level and float(bar["c"]) > float(bar["o"]) and float(bar["c"]) > float(prev["c"])
                stop = min(float(x["l"]) for x in m15[max(0, i - 3):i + 1]) - float(trend_p['stop_buffer_atr']) * atr
            else:
                confirm = touched and float(bar["c"]) < level and float(bar["c"]) < float(bar["o"]) and float(bar["c"]) < float(prev["c"])
                stop = max(float(x["h"]) for x in m15[max(0, i - 3):i + 1]) + float(trend_p["stop_buffer_atr"]) * atr
            entry = float(bar["c"])
            risk = entry - stop if side == "LONG" else stop - entry
            cost_rate = 2.0 * (5.0 + 2.0) / 10000.0
            cost_r = cost_rate * entry / risk if risk > 0 else float("inf")
            if confirm and 0 < risk <= 2.5 * atr and cost_r <= 0.25:
                target_r = float(trend_p["target_r"])
                target = entry + target_r * risk if side == "LONG" else entry - target_r * risk
                out.append({
                    "type": "TRADE", "strategy": "breakout_retest", "regime": "TRENDING",
                    "symbol": "BTCUSDT", "side": side, "timeframe": "15m",
                    "entry": entry, "entry_zone": [level - tol, level + tol],
                    "stop_loss": stop, "take_profit": target, "rr": float(trend_p["target_r"]), "score": 4,
                    "htf_bias": {"1h": trend1.title(), "4h": trend4.title()},
                    "confluences": ["1H 20-bar breakout", "15M retest and rejection", "4H ADX trend-strength filter"],
                    "notes": ["Completed 1H breakout", "Completed 15M retest confirmation"],
                    "signal_key": f"regime:breakout_retest:{side}:{round(level, 1)}",
                })
                break

    if range_enabled and _is_range(h4, h4i, f["adx4"], f["h4e50"], f["h4e200"], range_p):
        mid, upper, lower, rsi = f["mid"][i], f["upper"][i], f["lower"][i], f["rsi"][i]
        if mid is not None and rsi is not None:
            entry = float(bar["c"])
            if float(bar["l"]) < lower and entry > lower and rsi <= float(range_p["rsi_long_max"]) and entry > float(bar["o"]):
                stop, target, side = float(bar["l"]) - float(range_p["stop_buffer_atr"]) * atr, mid, "LONG"
                risk, reward = entry - stop, target - entry
            elif float(bar["h"]) > upper and entry < upper and rsi >= float(range_p["rsi_short_min"]) and entry < float(bar["o"]):
                stop, target, side = float(bar["h"]) + float(range_p["stop_buffer_atr"]) * atr, mid, "SHORT"
                risk, reward = stop - entry, entry - target
            else:
                side = None
            cost_rate = 2.0 * (5.0 + 2.0) / 10000.0
            cost_r = cost_rate * entry / risk if risk > 0 else float("inf")
            if side and risk > 0 and reward >= float(range_p["min_reward_risk"]) * risk and cost_r <= 0.25:
                out.append({
                    "type": "TRADE", "strategy": "mean_reversion", "regime": "RANGING",
                    "symbol": "BTCUSDT", "side": side, "timeframe": "15m",
                    "entry": entry, "entry_zone": [float(bar["l"]), float(bar["h"])],
                    "stop_loss": stop, "take_profit": target, "rr": round(reward / risk, 2), "score": 4,
                    "htf_bias": {"1h": trend1.title(), "4h": "Ranging"},
                    "confluences": ["4H low-ADX range filter", "15M Bollinger re-entry", f"RSI14 {rsi:.1f}", "BB midpoint target"],
                    "notes": ["Completed 15M outside-to-inside Bollinger close", "RSI confirmation"],
                    "signal_key": f"regime:mean_reversion:{side}:{int(bar['close_t'])}",
                })
    out.sort(key=lambda x: (x["score"], x["rr"]), reverse=True)
    return out


def find_regime_watchlist(data, params=None):
    """Conditional breakout retest plan using parameters selected on training data."""
    params = params or {}
    trend_p = params.get("breakout_retest")
    if not trend_p:
        return []
    trend_p = {**DEFAULT_PARAMS["breakout_retest"], **trend_p}
    f = _live_features(data, params.get("mean_reversion", DEFAULT_PARAMS["mean_reversion"])["bb_deviations"])
    if not f:
        return []
    m15, h1, h4 = f["m15"], f["h1"], f["h4"]
    i, h1i, h4i = len(m15) - 1, len(h1) - 1, len(h4) - 1
    atr = f["atr"][i]
    if atr is None or f["adx4"][h4i] is None:
        return []
    t1 = _trend_at(h1, h1i, f["h1e50"], f["h1e200"])
    t4 = _trend_at(h4, h4i, f["h4e50"], f["h4e200"])
    if t1 != t4 or t1 not in ("BULLISH", "BEARISH") or f["adx4"][h4i] < float(trend_p["adx_min"]):
        return []
    side = "LONG" if t1 == "BULLISH" else "SHORT"
    lookback = int(trend_p["donchian_lookback"])
    recent_h1_bars = max(2, (int(trend_p["retest_bars"]) + 3) // 4 + 1)
    for bi in range(max(lookback, len(h1) - recent_h1_bars), len(h1)):
        prior = h1[bi - lookback:bi]
        if len(prior) < lookback:
            continue
        level = max(float(x["h"]) for x in prior) if side == "LONG" else min(float(x["l"]) for x in prior)
        broke = float(h1[bi]["c"]) > level if side == "LONG" else float(h1[bi]["c"]) < level
        elapsed_ms = int(m15[i]["t"]) - int(h1[bi]["close_t"])
        if (not broke or elapsed_ms <= 0
                or elapsed_ms > int(trend_p["retest_bars"]) * 15 * 60 * 1000):
            continue
        if abs(float(m15[i]["c"]) - level) / max(float(m15[i]["c"]), 1e-12) > 0.006:
            continue
        tol = float(trend_p["retest_tolerance_atr"]) * atr
        invalid = level - (1.0 + float(trend_p["stop_buffer_atr"])) * atr if side == "LONG" else level + (1.0 + float(trend_p["stop_buffer_atr"])) * atr
        return [{
            "type": "WATCHLIST", "strategy": "breakout_retest", "regime": "TRENDING",
            "symbol": "BTCUSDT", "side": side, "timeframe": "15m",
            "entry_zone": [level - tol, level + tol], "trigger": level,
            "invalidation": invalid, "zone_kind": f"{lookback}-bar breakout retest",
            "htf_bias": {"1h": t1.title(), "4h": t4.title()},
            "htf_aligned": True, "sweep": False, "premium_discount": "N/A",
            "candle_tags": [], "liquidity_context": "Completed 1H Donchian breakout; waiting for 15M retest",
            "reason": "Wait for a completed 15M retest and rejection; cancel if invalidation is hit first.",
            "signal_key": f"watch:breakout_retest:{side}:{int(h1[bi]['close_t'])}",
        }]
    return []
