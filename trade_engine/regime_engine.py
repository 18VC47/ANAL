"""Dual-regime BTC strategy engine and fee-aware chronological backtester.

Trend: 4H/1H EMA alignment + 1H Donchian breakout + 15M retest.
Range: low 4H ADX + tight EMA spread + 15M Bollinger re-entry and RSI.
Research-only: completed candles, next-bar-open entries, conservative stop-first fills.
"""
from bisect import bisect_right
from math import sqrt
from datetime import datetime, timezone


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


def _is_range(h4, index, adx, e50, e200):
    if index < 199 or adx[index] is None:
        return False
    spread = abs(e50[index] - e200[index]) / max(float(h4[index]["c"]), 1e-12)
    return adx[index] < 22.0 and spread <= 0.012


def _metrics(trades, fee_bps, slippage_bps):
    wins = [x for x in trades if x["net_r"] > 0]
    losses = [x for x in trades if x["net_r"] <= 0]
    win_sum = sum(x["net_r"] for x in wins)
    loss_sum = abs(sum(x["net_r"] for x in losses))
    pf = win_sum / loss_sum if loss_sum > 1e-12 else (99.0 if wins else None)
    equity = peak = 1.0
    drawdown = 0.0
    for trade in trades:
        equity *= max(0.0, 1.0 + trade["net_return_pct"] / 100.0)
        peak = max(peak, equity)
        if peak:
            drawdown = max(drawdown, (peak - equity) / peak)
    total_r = sum(x["net_r"] for x in trades)
    return {
        "trades": len(trades), "wins": len(wins), "losses": len(losses),
        "win_rate_pct": round(100.0 * len(wins) / len(trades), 2) if trades else 0.0,
        "profit_factor": round(pf, 3) if pf is not None else None,
        "expectancy_r": round(total_r / len(trades), 4) if trades else 0.0,
        "total_net_r": round(total_r, 3),
        "net_return_pct": round((equity - 1.0) * 100.0, 2),
        "max_drawdown_pct": round(drawdown * 100.0, 2),
        "fees_bps_per_side": fee_bps, "slippage_bps_per_side": slippage_bps,
    }


def _simulate(candles, signals, fee_bps, slippage_bps, max_hold=96):
    trades, i = [], 0
    cost_rate = 2.0 * (fee_bps + slippage_bps) / 10000.0
    while i < len(candles) - 1:
        signal = signals.get(i)
        if signal is None:
            i += 1
            continue
        entry_i = i + 1
        entry = float(candles[entry_i]["o"])
        stop, target, side = float(signal["stop"]), float(signal["target"]), signal["side"]
        risk = entry - stop if side == "LONG" else stop - entry
        valid = stop < entry < target if side == "LONG" else target < entry < stop
        if entry <= 0 or not valid or risk <= max(entry * 0.00015, 1e-12):
            i += 1
            continue
        exit_i = min(entry_i + max_hold, len(candles) - 1)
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
            "net_return_pct": round(net_pct, 5),
        })
        i = exit_i + 1
    return trades


def _make_signals(candles, h1, h4):
    n = len(candles)
    h1_map, h4_map = _mapped_indices(h1, candles), _mapped_indices(h4, candles)
    h1c, h4c = [float(x["c"]) for x in h1], [float(x["c"]) for x in h4]
    h1e50, h1e200 = ema(h1c, 50), ema(h1c, 200)
    h4e50, h4e200 = ema(h4c, 50), ema(h4c, 200)
    adx4, atr15, rsi15 = adx_series(h4), atr_series(candles), rsi_series(candles)
    bb_mid, bb_upper, bb_lower = bollinger(candles)
    signals = {"breakout_retest": {}, "mean_reversion": {}}
    pending, previous_h1 = None, -1

    for i in range(n):
        hidx, h4idx = h1_map[i], h4_map[i]
        if hidx >= 0 and hidx != previous_h1:
            previous_h1 = hidx
            if hidx >= 20 and h4idx >= 199 and adx4[h4idx] is not None:
                t1 = _trend_at(h1, hidx, h1e50, h1e200)
                t4 = _trend_at(h4, h4idx, h4e50, h4e200)
                prior = h1[hidx - 20:hidx]
                hi = max(float(x["h"]) for x in prior)
                lo = min(float(x["l"]) for x in prior)
                if t1 == t4 == "BULLISH" and adx4[h4idx] >= 18 and h1c[hidx] > hi:
                    pending = {"side": "LONG", "level": hi, "break_i": i, "expiry": i + 8}
                elif t1 == t4 == "BEARISH" and adx4[h4idx] >= 18 and h1c[hidx] < lo:
                    pending = {"side": "SHORT", "level": lo, "break_i": i, "expiry": i + 8}

        if pending and i > pending["break_i"] and i <= pending["expiry"] and atr15[i] is not None and i >= 4:
            level, side, bar, prev = pending["level"], pending["side"], candles[i], candles[i - 1]
            tol = 0.15 * atr15[i]
            touched = float(bar["l"]) <= level + tol and float(bar["h"]) >= level - tol
            if side == "LONG":
                confirm = touched and float(bar["c"]) > level and float(bar["c"]) > float(bar["o"]) and float(bar["c"]) > float(prev["c"])
                stop = min(float(x["l"]) for x in candles[i - 3:i + 1]) - 0.10 * atr15[i]
                target = float(bar["c"]) + 2.0 * (float(bar["c"]) - stop)
            else:
                confirm = touched and float(bar["c"]) < level and float(bar["c"]) < float(bar["o"]) and float(bar["c"]) < float(prev["c"])
                stop = max(float(x["h"]) for x in candles[i - 3:i + 1]) + 0.10 * atr15[i]
                target = float(bar["c"]) - 2.0 * (stop - float(bar["c"]))
            risk = float(bar["c"]) - stop if side == "LONG" else stop - float(bar["c"])
            if confirm and 0 < risk <= 2.5 * atr15[i]:
                signals["breakout_retest"][i] = {"strategy": "breakout_retest", "side": side, "stop": stop, "target": target}
                pending = None
            elif i >= pending["expiry"]:
                pending = None
        elif pending and i > pending["expiry"]:
            pending = None

        if atr15[i] is None or rsi15[i] is None or bb_mid[i] is None or h4idx < 199:
            continue
        if not _is_range(h4, h4idx, adx4, h4e50, h4e200):
            continue
        bar = candles[i]
        if float(bar["l"]) < bb_lower[i] and float(bar["c"]) > bb_lower[i] and rsi15[i] <= 38 and float(bar["c"]) > float(bar["o"]):
            stop, target, ref = float(bar["l"]) - 0.10 * atr15[i], bb_mid[i], float(bar["c"])
            risk, reward = ref - stop, target - ref
            if risk > 0 and reward >= 1.2 * risk:
                signals["mean_reversion"][i] = {"strategy": "mean_reversion", "side": "LONG", "stop": stop, "target": target}
        elif float(bar["h"]) > bb_upper[i] and float(bar["c"]) < bb_upper[i] and rsi15[i] >= 62 and float(bar["c"]) < float(bar["o"]):
            stop, target, ref = float(bar["h"]) + 0.10 * atr15[i], bb_mid[i], float(bar["c"])
            risk, reward = stop - ref, ref - target
            if risk > 0 and reward >= 1.2 * risk:
                signals["mean_reversion"][i] = {"strategy": "mean_reversion", "side": "SHORT", "stop": stop, "target": target}
    return signals


def _section(candles, signals, start, fee_bps, slippage_bps):
    result = {}
    for name, mapping in signals.items():
        scoped = {i: signal for i, signal in mapping.items() if i >= start}
        trades = _simulate(candles, scoped, fee_bps, slippage_bps)
        result[name] = {"metrics": _metrics(trades, fee_bps, slippage_bps), "trades_sample": trades[-20:]}
    return result


def run_regime_backtest(candles, fee_bps=5.0, slippage_bps=2.0):
    """Separate full-sample and chronological holdout metrics for both engines."""
    if len(candles) < 4000:
        return {"status": "insufficient_data", "candles": len(candles),
                "reason": "Need at least 4,000 completed 15M candles for 4H EMA200 context."}
    ordered = sorted(candles, key=lambda x: int(x["t"]))
    h1, h4 = aggregate(ordered, 60), aggregate(ordered, 240)
    if len(h1) < 200 or len(h4) < 200:
        return {"status": "insufficient_data", "candles": len(ordered),
                "reason": "Need at least 200 complete 1H and 4H candles."}
    signals = _make_signals(ordered, h1, h4)
    split = max(3200, int(len(ordered) * 0.75))
    if split >= len(ordered) - 100:
        split = int(len(ordered) * 0.70)
    full = _section(ordered, signals, 0, fee_bps, slippage_bps)
    oos = _section(ordered, signals, split, fee_bps, slippage_bps)
    return {
        "status": "complete", "engine": "dual_regime_v1", "symbol": "BTCUSDT",
        "execution_timeframe": "15m", "candles": len(ordered),
        "h1_candles": len(h1), "h4_candles": len(h4),
        "data_start_utc": datetime.fromtimestamp(int(ordered[0]["t"]) / 1000, timezone.utc).isoformat(),
        "data_end_utc": datetime.fromtimestamp(int(ordered[-1]["close_t"]) / 1000, timezone.utc).isoformat(),
        "out_of_sample_start_utc": datetime.fromtimestamp(int(ordered[split]["t"]) / 1000, timezone.utc).isoformat(),
        "oos_split_pct": round(100 * split / len(ordered), 1),
        "full_sample": full, "out_of_sample": oos,
        "assumptions": {
            "entry": "Next 15M candle open after completed signal candle",
            "same_bar_stop_and_target": "Stop first (conservative)",
            "max_holding_bars": 96, "fee_bps_per_side": fee_bps,
            "slippage_bps_per_side": slippage_bps,
            "funding": "Not included; spot OHLCV backtest. Futures funding must be added before applying to perpetuals.",
            "position_sizing": "1x unlevered returns; R metrics use initial stop distance.",
        },
        "strategy_definitions": {
            "breakout_retest": "4H and 1H EMA50/200 aligned, 4H ADX14 >=18, 1H 20-bar Donchian close breakout, then 15M retest/rejection. Fixed 2R target; stop beyond recent 4-bar swing plus 0.1 ATR.",
            "mean_reversion": "4H ADX14 <22 and EMA50/200 spread <=1.2%; 15M Bollinger(20,2) outside-to-inside close with RSI14 <=38 or >=62; BB midpoint target, stop beyond signal extreme plus 0.1 ATR; minimum 1.2R at signal close.",
        },
        "warning": "Research backtest only. No futures funding or walk-forward optimisation included. Repeated strategy selection can overfit even a chronological holdout.",
    }


def _live_features(data):
    m15, h1, h4 = data.get("15m", []), data.get("1h", []), data.get("4h", [])
    if len(m15) < 40 or len(h1) < 200 or len(h4) < 200:
        return None
    h1c, h4c = [float(x["c"]) for x in h1], [float(x["c"]) for x in h4]
    mid, upper, lower = bollinger(m15)
    return {
        "m15": m15, "h1": h1, "h4": h4, "atr": atr_series(m15),
        "rsi": rsi_series(m15), "mid": mid, "upper": upper, "lower": lower,
        "h1e50": ema(h1c, 50), "h1e200": ema(h1c, 200),
        "h4e50": ema(h4c, 50), "h4e200": ema(h4c, 200),
        "adx4": adx_series(h4),
    }


def find_regime_setups(data):
    """Return confirmed completed-candle signals from the trend and range engines."""
    f = _live_features(data)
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

    if trend1 == trend4 and trend1 in ("BULLISH", "BEARISH") and f["adx4"][h4i] >= 18:
        side = "LONG" if trend1 == "BULLISH" else "SHORT"
        for bi in range(max(20, len(h1) - 4), len(h1)):
            prior = h1[bi - 20:bi]
            if len(prior) < 20:
                continue
            level = max(float(x["h"]) for x in prior) if side == "LONG" else min(float(x["l"]) for x in prior)
            broke = float(h1[bi]["c"]) > level if side == "LONG" else float(h1[bi]["c"]) < level
            if not broke or int(bar["t"]) <= int(h1[bi]["close_t"]):
                continue
            tol = 0.15 * atr
            touched = float(bar["l"]) <= level + tol and float(bar["h"]) >= level - tol
            if side == "LONG":
                confirm = touched and float(bar["c"]) > level and float(bar["c"]) > float(bar["o"]) and float(bar["c"]) > float(prev["c"])
                stop = min(float(x["l"]) for x in m15[max(0, i - 3):i + 1]) - 0.10 * atr
            else:
                confirm = touched and float(bar["c"]) < level and float(bar["c"]) < float(bar["o"]) and float(bar["c"]) < float(prev["c"])
                stop = max(float(x["h"]) for x in m15[max(0, i - 3):i + 1]) + 0.10 * atr
            entry = float(bar["c"])
            risk = entry - stop if side == "LONG" else stop - entry
            if confirm and 0 < risk <= 2.5 * atr:
                target = entry + 2.0 * risk if side == "LONG" else entry - 2.0 * risk
                out.append({
                    "type": "TRADE", "strategy": "breakout_retest", "regime": "TRENDING",
                    "symbol": "BTCUSDT", "side": side, "timeframe": "15m",
                    "entry": entry, "entry_zone": [level - tol, level + tol],
                    "stop_loss": stop, "take_profit": target, "rr": 2.0, "score": 4,
                    "htf_bias": {"1h": trend1.title(), "4h": trend4.title()},
                    "confluences": ["1H 20-bar breakout", "15M retest and rejection", "4H ADX trend-strength filter"],
                    "notes": ["Completed 1H breakout", "Completed 15M retest confirmation"],
                    "signal_key": f"regime:breakout_retest:{side}:{round(level, 1)}",
                })
                break

    if _is_range(h4, h4i, f["adx4"], f["h4e50"], f["h4e200"]):
        mid, upper, lower, rsi = f["mid"][i], f["upper"][i], f["lower"][i], f["rsi"][i]
        if mid is not None and rsi is not None:
            entry = float(bar["c"])
            if float(bar["l"]) < lower and entry > lower and rsi <= 38 and entry > float(bar["o"]):
                stop, target, side = float(bar["l"]) - 0.10 * atr, mid, "LONG"
                risk, reward = entry - stop, target - entry
            elif float(bar["h"]) > upper and entry < upper and rsi >= 62 and entry < float(bar["o"]):
                stop, target, side = float(bar["h"]) + 0.10 * atr, mid, "SHORT"
                risk, reward = stop - entry, entry - target
            else:
                side = None
            if side and risk > 0 and reward >= 1.2 * risk:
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


def find_regime_watchlist(data):
    """Conditional breakout retest plan; never an entry signal."""
    f = _live_features(data)
    if not f:
        return []
    m15, h1, h4 = f["m15"], f["h1"], f["h4"]
    i, h1i, h4i = len(m15) - 1, len(h1) - 1, len(h4) - 1
    atr = f["atr"][i]
    if atr is None or f["adx4"][h4i] is None:
        return []
    t1 = _trend_at(h1, h1i, f["h1e50"], f["h1e200"])
    t4 = _trend_at(h4, h4i, f["h4e50"], f["h4e200"])
    if t1 != t4 or t1 not in ("BULLISH", "BEARISH") or f["adx4"][h4i] < 18:
        return []
    side = "LONG" if t1 == "BULLISH" else "SHORT"
    for bi in range(max(20, len(h1) - 4), len(h1)):
        prior = h1[bi - 20:bi]
        if len(prior) < 20:
            continue
        level = max(float(x["h"]) for x in prior) if side == "LONG" else min(float(x["l"]) for x in prior)
        broke = float(h1[bi]["c"]) > level if side == "LONG" else float(h1[bi]["c"]) < level
        if not broke or int(m15[i]["t"]) <= int(h1[bi]["close_t"]):
            continue
        if abs(float(m15[i]["c"]) - level) / max(float(m15[i]["c"]), 1e-12) > 0.006:
            continue
        tol = 0.15 * atr
        invalid = level - atr if side == "LONG" else level + atr
        return [{
            "type": "WATCHLIST", "strategy": "breakout_retest", "regime": "TRENDING",
            "symbol": "BTCUSDT", "side": side, "timeframe": "15m",
            "entry_zone": [level - tol, level + tol], "trigger": level,
            "invalidation": invalid, "zone_kind": "20-bar breakout retest",
            "htf_bias": {"1h": t1.title(), "4h": t4.title()},
            "htf_aligned": True, "sweep": False, "premium_discount": "N/A",
            "candle_tags": [], "liquidity_context": "Completed 1H Donchian breakout; waiting for 15M retest",
            "reason": "Wait for a completed 15M retest and rejection; cancel if invalidation is hit first.",
            "signal_key": f"watch:breakout_retest:{side}:{int(h1[bi]['close_t'])}",
        }]
    return []
