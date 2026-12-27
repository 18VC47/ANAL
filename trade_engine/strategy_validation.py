#!/usr/bin/env python3
"""Walk-forward validation of Guardeer POI modules on Binance BTCUSDT OHLCV.

No account endpoints, order placement, or live-alert code is used.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
from datetime import datetime, timezone
from pathlib import Path

from market_data import fetch_history
from smc_engine import _metrics, _simulate, find_poi_module_signals

MODULES = (
    "POI1_IDM_SWEEP",
    "POI2_FIRST_OB_BEYOND_IDM",
    "POI3_LAST_OB_BEFORE_CHOCH",
    "POI4_BOS_CHOCH_SWEEP",
    "POI5_EXTERNAL_SWEEP_MSS_RETEST",
    "POI_HTF_LTF_MSS_FVG",
)
THRESHOLDS = (1.0, 1.25, 1.5, 2.0)

ABLATION_VARIANTS = (
    "FRACTAL_ALIGNED",
    "DAILY_NARRATIVE_ALIGNED",
    "PREMIUM_DISCOUNT_ALIGNED",
    "OTE_DEALING_RANGE_PROXY",
    "FRACTAL_AND_NARRATIVE",
    "FOUR_PILLAR_CONTEXT",
    "FULL_CONTEXT_WITH_PD_OTE",
)


def signal_passes_variant(signal, variant):
    """Predeclared lecture 1-11 ablations; no thresholds are tuned on validation/test."""
    if variant == "FRACTAL_ALIGNED":
        return signal.get("fractal_aligned") is True
    if variant == "DAILY_NARRATIVE_ALIGNED":
        return signal.get("narrative_aligned") is True
    if variant == "PREMIUM_DISCOUNT_ALIGNED":
        return signal.get("pd_aligned") is True
    if variant == "OTE_DEALING_RANGE_PROXY":
        return signal.get("ote_aligned") is True
    if variant == "FRACTAL_AND_NARRATIVE":
        return (signal.get("fractal_aligned") is True
                and signal.get("narrative_aligned") is True)
    if variant == "FOUR_PILLAR_CONTEXT":
        return signal.get("lecture_1_11_context_aligned") is True
    if variant == "FULL_CONTEXT_WITH_PD_OTE":
        return (
            signal.get("lecture_1_11_context_aligned") is True
            and signal.get("pd_aligned") is True
            and signal.get("ote_aligned") is True
        )
    raise ValueError(f"Unknown lecture ablation variant: {variant}")


def evaluate_lecture_ablations(candles, signals, selected_threshold, segments,
                               fee_bps, slippage_bps, max_hold):
    """Compare predeclared context filters using the module's frozen train-only RR."""
    results = {}
    for variant in ABLATION_VARIANTS:
        filtered = [s for s in signals if signal_passes_variant(s, variant)]
        segment_results = {}
        for segment, (start, end) in segments.items():
            trades = simulate_segment(
                candles, filtered, start, end, selected_threshold,
                fee_bps, slippage_bps, max_hold,
            )
            segment_results[segment] = summarise_segment(trades)
        results[variant] = {
            "signals": len(filtered),
            "frozen_rr_threshold_from_unfiltered_train": selected_threshold,
            "segments": segment_results,
        }
    return results



def iso_time(timestamp_ms: int | None) -> str | None:
    if timestamp_ms is None:
        return None
    return datetime.fromtimestamp(timestamp_ms / 1000, timezone.utc).isoformat()


def simulate_segment(candles, signals, start, end, threshold, fee_bps,
                     slippage_bps, max_hold):
    """One strategy, one frozen R:R threshold, non-overlapping positions."""
    chosen = [s for s in signals if float(s.get("planned_rr", 0)) >= threshold]
    return _simulate(
        candles,
        chosen,
        fee_bps=fee_bps,
        slippage_bps=slippage_bps,
        max_hold=max_hold,
        start_index=start,
        end_index=end,
        min_rr=threshold,
    )


def select_training_threshold(threshold_stats):
    """Select only from train metrics; never inspect validation/test outcomes."""
    eligible = []
    for threshold, stats in threshold_stats.items():
        threshold_value = float(threshold)
        pf = stats.get("profit_factor")
        if (stats["trades"] >= 30 and pf is not None and pf > 1.0
                and stats["expectancy_r"] > 0):
            eligible.append((stats["expectancy_r"], pf, -threshold_value, threshold_value))
    if eligible:
        best = max(eligible)
        return best[3], "TRAIN_EDGE_GATE_PASSED"
    return 1.5, "NO_TRAIN_EDGE_OR_INSUFFICIENT_SAMPLE_KEEP_1_5R_BASELINE"


def trade_row(module, segment, variant, trade, fx_rate, account_equity_before=1000.0):
    entry = float(trade["entry"])
    gross = float(trade["fixed_1000_inr"]["gross_pnl_inr"])
    costs = float(trade["fixed_1000_inr"]["fees_slippage_inr"])
    net = float(trade["fixed_1000_inr"]["net_pnl_inr"])
    risk_pct = abs(entry - float(trade["stop"])) / entry
    account_net = account_equity_before * float(trade["net_return_pct"]) / 100.0
    return {
        "module": module,
        "segment": segment,
        "variant": variant,
        "side": trade["side"],
        "setup": trade.get("setup"),
        "entry_time_utc": iso_time(trade.get("entry_time")),
        "exit_time_utc": iso_time(trade.get("exit_time")),
        "entry": trade["entry"],
        "stop": trade["stop"],
        "target": trade["target"],
        "exit": trade["exit"],
        "outcome": trade["outcome"],
        "exit_reason": trade["outcome"],
        "planned_entry_rr": trade.get("entry_rr"),
        "gross_r": trade.get("gross_r"),
        "net_r": trade.get("net_r"),
        "stop_risk_pct_of_notional": round(risk_pct * 100, 5),
        "risk_inr_on_1000_notional": round(1000 * risk_pct, 4),
        "position_notional_inr": 1000.0,
        "estimated_quantity_btc_fixed_1000_notional": round(1000 / (entry * fx_rate), 10),
        "gross_pnl_inr": gross,
        "fees_slippage_inr": costs,
        "net_pnl_inr": net,
        "position_notional_10000_net_pnl_inr": trade["fixed_10000_inr"]["net_pnl_inr"],
        "starting_account_equity_inr": 1000.0,
        "account_equity_before_inr": round(account_equity_before, 2),
        "full_account_position_notional_inr": round(account_equity_before, 2),
        "full_account_estimated_quantity_btc": round(account_equity_before / (entry * fx_rate), 10),
        "full_account_gross_pnl_inr": round(account_equity_before * gross / 1000.0, 2),
        "full_account_fees_slippage_inr": round(account_equity_before * costs / 1000.0, 2),
        "full_account_net_pnl_inr": round(account_net, 2),
        "account_equity_after_inr": round(max(0.0, account_equity_before + account_net), 2),
        "bias": trade.get("bias"),
        "liquidity_source": trade.get("liquidity_source"),
        "block_type": trade.get("block_type"),
        "confluences": trade.get("confluences"),
        "fractal_alignment_score": trade.get("fractal_alignment_score"),
        "fractal_frames_available": trade.get("fractal_frames_available"),
        "fractal_trend_signature": trade.get("fractal_trend_signature"),
        "fractal_aligned": trade.get("fractal_aligned"),
        "daily_narrative_side": trade.get("daily_narrative_side"),
        "daily_narrative_reason": trade.get("daily_narrative_reason"),
        "narrative_aligned": trade.get("narrative_aligned"),
        "narrative_destination_type": trade.get("narrative_destination_type"),
        "narrative_destination_level": trade.get("narrative_destination_level"),
        "ote_aligned": trade.get("ote_aligned"),
        "ote_proxy_source": trade.get("ote_proxy_source"),
        "lecture_1_11_context_aligned": trade.get("lecture_1_11_context_aligned"),
    }


def compounded_account_metrics(trades, starting_equity=1000.0):
    """Full-account, unlevered spot illustration; one position at a time."""
    equity = float(starting_equity)
    peak = equity
    max_drawdown = 0.0
    for trade in trades:
        equity *= max(0.0, 1.0 + float(trade["net_return_pct"]) / 100.0)
        peak = max(peak, equity)
        if peak > 0:
            max_drawdown = max(max_drawdown, (peak - equity) / peak)
    return {
        "starting_equity_inr": round(starting_equity, 2),
        "ending_equity_inr": round(equity, 2),
        "net_pnl_inr": round(equity - starting_equity, 2),
        "return_pct": round((equity / starting_equity - 1) * 100, 2),
        "max_drawdown_pct": round(max_drawdown * 100, 2),
        "position_sizing": "Deploy current account equity per trade, spot/no leverage, one position at a time; equity is reset at each reported segment.",
    }


def summarise_segment(trades):
    stats = _metrics(trades)
    result = {
        key: stats[key]
        for key in (
            "trades", "wins", "losses", "win_rate_pct", "profit_factor",
            "expectancy_r", "total_net_r", "fixed_1000_inr_gross_pnl",
            "fixed_1000_inr_fees_slippage", "fixed_1000_inr_net_pnl",
            "fixed_10000_inr_net_pnl", "max_drawdown_pct", "return_method",
        )
    }
    result["compounded_account_1000_inr"] = compounded_account_metrics(trades)
    return result


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=730)
    parser.add_argument("--max-candles", type=int, default=220000)
    parser.add_argument("--timeframe", choices=("5m", "15m"), default="5m")
    parser.add_argument("--fee-bps", type=float, default=5.0,
                        help="Taker fee per side in basis points")
    parser.add_argument("--slippage-bps", type=float, default=2.0,
                        help="Slippage per side in basis points")
    parser.add_argument("--fx-inr-per-usdt", type=float,
                        default=float(os.getenv("FX_INR_PER_USDT", "92.86")))
    parser.add_argument("--output-dir", default="reports")
    args = parser.parse_args()

    base_minutes = 5 if args.timeframe == "5m" else 15
    bars_per_hour = 60 // base_minutes
    # Keep the lecture's relative windows comparable across 5m/15m charts.
    sweep_wait = 6 * bars_per_hour
    retest_wait = 8 * bars_per_hour
    max_hold = 24 * bars_per_hour

    candles = fetch_history(
        args.timeframe,
        days=args.days,
        max_candles=args.max_candles,
    )
    expected = args.days * 24 * bars_per_hour
    if len(candles) < int(expected * 0.90):
        raise RuntimeError(
            f"Incomplete BTCUSDT history: received {len(candles)} of about "
            f"{expected} expected {args.timeframe} candles (minimum 90%)."
        )

    width_ms = base_minutes * 60 * 1000
    gaps = sum(
        1 for left, right in zip(candles, candles[1:])
        if int(right["t"]) - int(left["t"]) != width_ms
    )

    # Generate every POI candidate once at 1R. RR thresholds below are then
    # evaluated without re-detecting setups or looking ahead into later bars.
    signals, diagnostics = find_poi_module_signals(
        candles,
        min_rr=1.0,
        sweep_wait=sweep_wait,
        retest_wait=retest_wait,
    )
    by_module = {
        module: [s for s in signals if s.get("poi_module") == module]
        for module in MODULES
    }

    n = len(candles)
    train_end = int(n * 0.60)
    validation_end = int(n * 0.80)
    segments = {
        "train": (0, train_end),
        "validation": (train_end, validation_end),
        "test": (validation_end, n),
    }

    report = {
        "engine": "chartlab_guardeer_poi_walk_forward_v1",
        "symbol": "BTCUSDT",
        "venue": "Binance spot public OHLCV",
        "timeframe": args.timeframe,
        "candles": n,
        "start_utc": iso_time(candles[0]["t"]),
        "end_utc": iso_time(candles[-1]["close_t"]),
        "gap_count": gaps,
        "segments": {
            name: {
                "start_index": bounds[0],
                "end_index": bounds[1],
                "start_utc": iso_time(candles[bounds[0]]["t"]),
                "end_utc": iso_time(candles[min(bounds[1] - 1, n - 1)]["close_t"]),
            }
            for name, bounds in segments.items()
        },
        "assumptions": {
            "sweep_wait_hours": 6,
            "poi_retest_wait_hours": 8,
            "max_holding_hours": 24,
            "minimum_rr_signal_generation": 1.0,
            "training_rr_threshold_grid": list(THRESHOLDS),
            "threshold_selection": (
                "Train only: select the highest-expectancy threshold only when "
                "at least 30 train trades, profit factor > 1 and expectancy > 0. "
                "Otherwise freeze the 1.5R baseline. Validation/test are not used "
                "for threshold selection."
            ),
            "fee_bps_per_side": args.fee_bps,
            "slippage_bps_per_side": args.slippage_bps,
            "round_trip_cost_pct": 2 * (args.fee_bps + args.slippage_bps) / 100,
            "fx_inr_per_usdt_assumption": args.fx_inr_per_usdt,
            "fx_note": (
                "Static configurable conversion assumption for INR illustrations; "
                "not historical candle-by-candle FX."
            ),
            "lecture_1_11_context_ablation": (
                "Reports independent fractal, daily-narrative, Premium/Discount, OTE-range-proxy, "
                "and combined context filters. Every ablation reuses the module RR threshold "
                "selected on unfiltered training signals only; no validation/test tuning."
            ),
            "ote_proxy_caveat": (
                "0.618-0.79 is projected on a rolling 20-completed-day dealing-range proxy, "
                "not a visually selected impulse leg; its result is an ablation, not an exact OTE claim."
            ),
            "inr_position_sizing": (
                "₹1,000 fixed position notional for each trade, additive/no compounding. "
                "Stop-risk INR is calculated separately from stop distance. ₹1,000 "
                "position notional is not ₹1,000 capital-at-risk."
            ),
            "execution": (
                "Completed OHLCV candles only; signals confirmed at close; market "
                "entries at next candle open; stop-first when stop and target are "
                "both touched inside the same candle; costs deducted on both sides."
            ),
            "data_limitations": [
                "BTCUSDT spot OHLCV cannot reveal order-book depth, participant identity or actual institutional orders.",
                "USDT is treated as USD for INR illustration using one static FX assumption.",
                "This is a mechanical transcription of discretionary Guardeer concepts, not a guarantee of the speaker's exact visual decisions.",
                "No funding or liquidation applies to the Binance spot SMC tests; Delta perpetual is evaluated separately.",
            ],
        },
        "diagnostics": diagnostics,
        "strategies": {},
        "fee_sensitivity_test_segment": {},
    }

    all_trade_rows = []
    for module in MODULES:
        module_signals = by_module[module]
        train_threshold_metrics = {}
        train_runs = {}
        for threshold in THRESHOLDS:
            trades = simulate_segment(
                candles, module_signals, 0, train_end, threshold,
                args.fee_bps, args.slippage_bps, max_hold,
            )
            stats = summarise_segment(trades)
            train_threshold_metrics[str(threshold)] = stats
            train_runs[threshold] = trades

        selected_threshold, selection_reason = select_training_threshold(
            train_threshold_metrics
        )
        module_out = {
            "candidate_signals_at_1r": len(module_signals),
            "training_threshold_grid": train_threshold_metrics,
            "frozen_rr_threshold": selected_threshold,
            "threshold_selection_reason": selection_reason,
            "frozen_strategy": {},
            "baseline_1_5r": {},
        }

        for variant, threshold in (
            ("frozen_train_selected", selected_threshold),
            ("baseline_1_5r", 1.5),
        ):
            variant_out = {}
            for segment in ("validation", "test"):
                start, end = segments[segment]
                trades = simulate_segment(
                    candles, module_signals, start, end, threshold,
                    args.fee_bps, args.slippage_bps, max_hold,
                )
                variant_out[segment] = summarise_segment(trades)
                account_equity = 1000.0
                for trade in trades:
                    all_trade_rows.append(
                        trade_row(
                            module, segment, variant, trade, args.fx_inr_per_usdt,
                            account_equity_before=account_equity,
                        )
                    )
                    account_equity = max(
                        0.0,
                        account_equity * (1.0 + float(trade["net_return_pct"]) / 100.0),
                    )
            module_out[
                "frozen_strategy" if variant == "frozen_train_selected"
                else "baseline_1_5r"
            ] = variant_out

        module_out["lecture_1_11_ablation"] = evaluate_lecture_ablations(
            candles, module_signals, selected_threshold, segments,
            args.fee_bps, args.slippage_bps, max_hold,
        )

        # Fee sensitivity is strictly reported on the untouched test period.
        start, end = segments["test"]
        sensitivities = {}
        for fee in (2.0, 5.0, 10.0):
            trades = simulate_segment(
                candles, module_signals, start, end, selected_threshold,
                fee, args.slippage_bps, max_hold,
            )
            sensitivities[f"{fee:g}_bps_per_side"] = summarise_segment(trades)
        module_out["frozen_strategy"]["test_fee_sensitivity"] = sensitivities
        report["strategies"][module] = module_out

    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "strategy_validation.json"
    trades_path = out_dir / "strategy_validation_trades.csv"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    fields = list(all_trade_rows[0].keys()) if all_trade_rows else [
        "module", "segment", "variant", "side", "entry_time_utc", "exit_time_utc",
        "entry", "stop", "target", "exit", "outcome", "position_notional_inr",
        "gross_pnl_inr", "fees_slippage_inr", "net_pnl_inr",
    ]
    with trades_path.open("w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields)
        writer.writeheader()
        writer.writerows(all_trade_rows)

    summary = {
        "report": str(report_path),
        "trades_csv": str(trades_path),
        "symbol": report["symbol"],
        "timeframe": report["timeframe"],
        "candles": report["candles"],
        "start_utc": report["start_utc"],
        "end_utc": report["end_utc"],
        "gap_count": gaps,
        "module_results": {
            module: {
                "candidates": data["candidate_signals_at_1r"],
                "selected_rr": data["frozen_rr_threshold"],
                "selection": data["threshold_selection_reason"],
                "test": data["frozen_strategy"]["test"],
                "baseline_test_1_5r": data["baseline_1_5r"]["test"],
                "lecture_1_11_ablation": data["lecture_1_11_ablation"],
            }
            for module, data in report["strategies"].items()
        },
    }
    print("STRATEGY_VALIDATION_SUMMARY=" + json.dumps(summary))


if __name__ == "__main__":
    main()
