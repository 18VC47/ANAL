#!/usr/bin/env python3
"""Walk-forward research validation for Guardeer Lectures 1-11 strategy v2.1."""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from research_market_data import fetch_history
from guardeer_v21 import generate_signals, build_walk_forward_report, simulate, summarise
from poi_visual_reports import (
    summarise_poi_journal, write_poi_lifecycle_csv, write_trade_charts_html,
    write_poi_touch_charts_html,
)


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()




def build_topdown_entry_matrix_report(candles, signals_by_model, fee_bps=5.0, slippage_bps=2.0):
    """Chronological 60/20/20 comparison; all context gates are selected train/validation-only."""
    n = len(candles)
    train_end, validation_end = int(n * .60), int(n * .80)
    segments = {
        "train": (0, train_end),
        "validation": (train_end, validation_end),
        "test": (validation_end, n),
    }
    report = {
        "split": {name: {"start_index": a, "end_index": b} for name, (a, b) in segments.items()},
        "models": {},
        "context_filter_models": {},
    }
    eligible = []

    def evaluate(name, candidates, destination, test_records):
        model = {"candidate_signals": len(candidates), "segments": {}}
        for segment, (start, end) in segments.items():
            trades = simulate(candles, candidates, start, end,
                              fee_bps=fee_bps, slippage_bps=slippage_bps,
                              max_hold=288, min_rr=0.95)
            stats = summarise(trades)
            model["segments"][segment] = stats
            if segment == "test":
                test_records[name] = trades
        train, validation = model["segments"]["train"], model["segments"]["validation"]
        pass_train = (
            train["trades"] >= 30 and train["win_rate_pct"] >= 50.0
            and train["profit_factor"] is not None and train["profit_factor"] > 1.0
            and train["expectancy_r"] is not None and train["expectancy_r"] > 0
            and train["fixed_10000_net_pnl_inr"] > 0
        )
        pass_validation = (
            validation["trades"] >= 10 and validation["win_rate_pct"] >= 50.0
            and validation["profit_factor"] is not None and validation["profit_factor"] > 1.0
            and validation["expectancy_r"] is not None and validation["expectancy_r"] > 0
            and validation["fixed_10000_net_pnl_inr"] > 0
        )
        model["train_gate_passed"] = pass_train
        model["validation_gate_passed"] = pass_validation
        if pass_train and pass_validation:
            eligible.append((train["expectancy_r"], train["profit_factor"], name))
        destination[name] = model

    trade_records = {}
    for name, model_signals in sorted(signals_by_model.items()):
        # Per-route variants remain independently measured without extra filters;
        # the broad entry models get an additional predeclared HTF-context ablation.
        if "__" in name:
            evaluate(name, model_signals, report["models"], trade_records)
            continue
        evaluate(name, model_signals, report["models"], trade_records)

        filters = {
            "CONT_H4_ALIGNED": lambda s: (
                not s.get("countertrend") and s.get("h4_aligned") is True
            ),
            "CONT_H4_H1_ALIGNED": lambda s: (
                not s.get("countertrend") and s.get("h4_aligned") is True
                and s.get("h1_aligned") is True
            ),
            "CONT_H4_H1_PD": lambda s: (
                not s.get("countertrend") and s.get("h4_aligned") is True
                and s.get("h1_aligned") is True and s.get("poi_location_aligned") is True
            ),
            "REVERSAL_SWEEP": lambda s: (
                s.get("countertrend") is True and s.get("recent_liquidity_sweep") is True
            ),
            "REVERSAL_SWEEP_PD": lambda s: (
                s.get("countertrend") is True and s.get("recent_liquidity_sweep") is True
                and s.get("poi_location_aligned") is True
            ),
            "DAILY_ALIGNED": lambda s: s.get("daily_aligned") is True,
            "DAILY_NOT_OPPOSING": lambda s: (
                s.get("daily_aligned") is True or s.get("daily_trend") == "NEUTRAL"
            ),
            "H4_H1_OR_SWEEP_REVERSAL": lambda s: (
                (not s.get("countertrend") and s.get("h4_aligned") is True
                 and s.get("h1_aligned") is True)
                or (s.get("countertrend") is True and s.get("recent_liquidity_sweep") is True)
            ),
            "CONTEXT_SCORE_GE3": lambda s: int(s.get("context_score") or 0) >= 3,
            "POI_PREMIUM_DISCOUNT": lambda s: s.get("poi_location_aligned") is True,
        }
        for filter_name, predicate in filters.items():
            selected = [signal for signal in model_signals if predicate(signal)]
            filtered_name = f"{name}__{filter_name}"
            evaluate(filtered_name, selected, report["context_filter_models"], trade_records)

    report["selection"] = (
        {
            "selected_on_train_and_validation": max(eligible)[2],
            "rule": "At least 30 train trades and 10 validation trades; both segments require >=50% win rate, PF >1.0, positive expectancy and positive net P&L after costs. The untouched test is never used for selection."
        }
        if eligible else
        {
            "selected_on_train_and_validation": None,
            "rule": "No model passed >=30 train trades, >=10 validation trades, >=50% win rate, PF >1.0, positive expectancy and positive net P&L after costs in both segments. Test results are diagnostic only."
        }
    )
    return report, trade_records


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=730)
    parser.add_argument("--max-candles", type=int, default=220000)
    parser.add_argument("--fee-bps", type=float, default=5.0)
    parser.add_argument("--slippage-bps", type=float, default=2.0)
    parser.add_argument("--allow-1h-reversal", action="store_true",
                        help="Enable 1H countertrend fallback only after recent sweep + 15M CHoCH")
    parser.add_argument("--topdown-entry-matrix", action="store_true",
                        help="Run independent Daily/4H/1H context with 30M/15M/5M entry matrix")
    parser.add_argument("--output-dir", default="reports/guardeer_v2_1")
    args = parser.parse_args()

    candles = fetch_history("5m", days=args.days, max_candles=args.max_candles)
    if len(candles) < 5000:
        raise RuntimeError(f"Only {len(candles)} completed 5m candles retrieved")
    signals, diagnostics = generate_signals(
        candles, allow_1h_reversal=args.allow_1h_reversal,
        enable_topdown_matrix=args.topdown_entry_matrix,
    )
    midpoint_close_signals = diagnostics.pop("midpoint_close_only_signals", [])
    mss_direct_signals = diagnostics.pop("mss_direct_signals", [])
    poi_journal = diagnostics.pop("poi_journal", [])
    topdown_matrix = diagnostics.pop("topdown_entry_matrix", {})
    topdown_report, topdown_test_trades = (
        build_topdown_entry_matrix_report(candles, topdown_matrix,
                                          fee_bps=args.fee_bps,
                                          slippage_bps=args.slippage_bps)
        if args.topdown_entry_matrix else ({}, {})
    )
    diagnostics.pop("poi_status_counts", None)
    report = build_walk_forward_report(
        candles, signals, fee_bps=args.fee_bps, slippage_bps=args.slippage_bps
    )
    midpoint_report = build_walk_forward_report(
        candles, midpoint_close_signals,
        fee_bps=args.fee_bps, slippage_bps=args.slippage_bps
    )
    mss_direct_report = build_walk_forward_report(
        candles, mss_direct_signals,
        fee_bps=args.fee_bps, slippage_bps=args.slippage_bps
    )
    report["mss_direct_ablation"] = {
        "confirmation": "15M MSS after first valid POI touch; execute next 5M open without requiring a 5M FVG retest.",
        "candidate_signals": len(mss_direct_signals),
        "report": mss_direct_report,
    }
    report["midpoint_close_only_ablation"] = {
        "confirmation": "First 5M FVG retest closes back through the FVG midpoint; candle body direction is not required.",
        "candidate_signals": len(midpoint_close_signals),
        "report": midpoint_report,
    }
    report["topdown_entry_matrix"] = topdown_report
    report["signal_mode"] = {
        "allow_1h_reversal": args.allow_1h_reversal,
        "reversal_rule": "1H POI opposite/neutral to 4H is eligible only after a recent liquidity sweep and a completed 15M CHoCH in the entry direction.",
    }
    report["poi_lifecycle"] = summarise_poi_journal(poi_journal)
    report["start_utc"] = iso(candles[0]["t"])
    report["end_utc"] = iso(candles[-1]["close_t"])
    report["diagnostics"] = diagnostics
    report["data_quality"] = {
        "candles": len(candles),
        "missing_5m_bars": sum(
            1 for a, b in zip(candles, candles[1:])
            if int(b["t"]) - int(a["t"]) != 5 * 60 * 1000
        ),
        "source": "Binance public BTCUSDT spot klines (OHLCV + quote volume + trade count + taker-buy base/quote volume)",
    }

    out = Path(args.output_dir)
    out.mkdir(parents=True, exist_ok=True)
    report_path = out / "guardeer_v2_1_report.json"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    if args.topdown_entry_matrix:
        matrix_json = out / "topdown_entry_matrix_report.json"
        matrix_json.write_text(json.dumps(topdown_report, indent=2), encoding="utf-8")
        matrix_csv = out / "topdown_entry_matrix_test_trades.csv"
        matrix_fields = [
            "model", "entry_time_utc", "exit_time_utc", "entry_tf", "setup_type",
            "side", "poi_tf", "poi_module", "poi_path", "entry", "stop", "target", "exit",
            "outcome", "net_pnl_10000", "net_pnl_for_100_inr_risk", "net_r",
            "planned_rr", "daily_aligned", "h4_aligned", "h1_aligned",
            "recent_liquidity_sweep", "context_score",
        ]
        with matrix_csv.open("w", newline="", encoding="utf-8") as handle:
            writer = csv.DictWriter(handle, fieldnames=matrix_fields, extrasaction="ignore")
            writer.writeheader()
            for model_name, trades in topdown_test_trades.items():
                for trade in trades:
                    writer.writerow({
                        "model": model_name,
                        "entry_time_utc": iso(candles[trade["entry_i"]]["t"]),
                        "exit_time_utc": iso(candles[trade["exit_i"]]["t"]),
                        **trade,
                    })

    poi_path = write_poi_lifecycle_csv(
        poi_journal, out / "guardeer_v2_1_poi_lifecycle.csv"
    )

    signal_path = out / "guardeer_v2_1_signals.csv"
    signal_fields = [
        "signal_index", "side", "poi_module", "poi_tf",
        "countertrend_1h_fallback", "analysis_range_tf", "poi_created_index",
        "touch_index", "mss_15m_index", "fvg_5m_index", "planned_rr",
        "ema_1h_aligned", "ema25_50_aligned", "ema_stack_and_price_aligned",
        "rvol_5m", "taker_buy_ratio", "taker_pressure",
        "taker_buy_pressure_aligned", "recent_liquidity_sweep",
        "volume_aligned", "volume_aligned_1_0",
        "volume_aligned_1_5", "volume_aligned_2_0",
        "liquidity_sweep_source", "volume_imbalance_confluence", "bpr_confluence",
        "daily_aligned", "macro_time_price_aligned", "ote_4h_range_aligned",
        "h4_dealing_range_low", "h4_dealing_range_high", "utc_hour",
        "h4_trend", "h1_trend", "m30_trend", "m30_aligned",
    ]
    with signal_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=signal_fields, extrasaction="ignore")
        writer.writeheader()
        for s in signals:
            writer.writerow(s)

    trades_path = out / "guardeer_v2_1_test_trades.csv"
    with trades_path.open("w", newline="", encoding="utf-8") as f:
        fields = [
            "variant", "entry_time_utc", "exit_time_utc", "side", "poi_module",
            "poi_tf", "countertrend_1h_fallback", "analysis_range_tf",
            "entry", "stop", "target", "exit", "outcome",
            "gross_pnl_1000", "costs_1000", "net_pnl_1000", "net_pnl_10000",
            "risk_inr_at_1000_notional", "stop_distance_pct",
            "position_notional_for_100_inr_risk", "net_pnl_for_100_inr_risk",
            "net_r", "rvol_5m", "taker_buy_ratio", "taker_pressure",
            "taker_buy_pressure_aligned", "recent_liquidity_sweep", "utc_hour",
            "ema_1h_aligned", "ema25_50_aligned", "ema_stack_and_price_aligned",
            "liquidity_sweep_source", "m30_trend", "m30_aligned",
        ]
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        test_start = report["split"]["test"]["start_index"]
        test_end = report["split"]["test"]["end_index"]
        for variant, variant_data in report["strategies"].items():
            for trade in variant_data["segments"]["test"]["trade_records"]:
                row = {
                    "variant": variant,
                    "entry_time_utc": iso(candles[trade["entry_i"]]["t"]),
                    "exit_time_utc": iso(candles[trade["exit_i"]]["t"]),
                    **trade,
                }
                writer.writerow(row)

    base_test_trades = (
        report.get("strategies", {}).get("SMC_BASE", {})
        .get("segments", {}).get("test", {}).get("trade_records", [])
    )
    midpoint_test_trades = (
        midpoint_report.get("strategies", {}).get("SMC_BASE", {})
        .get("segments", {}).get("test", {}).get("trade_records", [])
    )
    mss_direct_test_trades = (
        mss_direct_report.get("strategies", {}).get("SMC_BASE", {})
        .get("segments", {}).get("test", {}).get("trade_records", [])
    )
    chart_path = write_trade_charts_html(
        candles, base_test_trades, out / "guardeer_v2_1_poi_trade_charts.html"
    )
    midpoint_chart_path = write_trade_charts_html(
        candles, midpoint_test_trades,
        out / "guardeer_v2_1_midpoint_only_trade_charts.html"
    )
    mss_direct_chart_path = write_trade_charts_html(
        candles, mss_direct_test_trades,
        out / "guardeer_v2_1_mss_direct_trade_charts.html"
    )
    mss_direct_trades_path = out / "guardeer_v2_1_mss_direct_test_trades.csv"
    with mss_direct_trades_path.open("w", newline="", encoding="utf-8") as handle:
        fields = [
            "entry_time_utc", "exit_time_utc", "side", "poi_module", "poi_tf",
            "entry", "stop", "target", "exit", "outcome", "net_pnl_10000",
            "net_pnl_for_100_inr_risk", "net_r", "rvol_5m", "taker_pressure",
        ]
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for trade in mss_direct_test_trades:
            writer.writerow({
                "entry_time_utc": iso(candles[trade["entry_i"]]["t"]),
                "exit_time_utc": iso(candles[trade["exit_i"]]["t"]),
                **trade,
            })
    midpoint_trades_path = out / "guardeer_v2_1_midpoint_only_test_trades.csv"
    with midpoint_trades_path.open("w", newline="", encoding="utf-8") as handle:
        fields = [
            "entry_time_utc", "exit_time_utc", "side", "poi_module", "poi_tf",
            "entry", "stop", "target", "exit", "outcome", "net_pnl_10000",
            "net_pnl_for_100_inr_risk", "net_r", "rvol_5m", "taker_pressure",
        ]
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        for trade in midpoint_test_trades:
            writer.writerow({
                "entry_time_utc": iso(candles[trade["entry_i"]]["t"]),
                "exit_time_utc": iso(candles[trade["exit_i"]]["t"]),
                **trade,
            })
    poi_chart_path = write_poi_touch_charts_html(
        candles, poi_journal, out / "guardeer_v2_1_poi_lifecycle_charts.html"
    )

    print("GUARDEER_V2_1_SUMMARY=" + json.dumps({
        "report": str(report_path),
        "allow_1h_reversal": args.allow_1h_reversal,
        "signals_csv": str(signal_path),
        "poi_lifecycle_csv": str(poi_path),
        "test_trades_csv": str(trades_path),
        "trade_charts_html": str(chart_path),
        "midpoint_only_trade_charts_html": str(midpoint_chart_path),
        "midpoint_only_test_trades_csv": str(midpoint_trades_path),
        "mss_direct_trade_charts_html": str(mss_direct_chart_path),
        "mss_direct_test_trades_csv": str(mss_direct_trades_path),
        "mss_direct_candidate_signals": len(mss_direct_signals),
        "mss_direct_selection": mss_direct_report.get("train_only_filter_selection"),
        "mss_direct_test": {
            name: {
                key: value["segments"]["test"].get(key)
                for key in ("trades", "wins", "losses", "win_rate_pct",
                            "profit_factor", "expectancy_r",
                            "fixed_10000_net_pnl_inr", "max_drawdown_pct")
            }
            for name, value in mss_direct_report.get("strategies", {}).items()
        },
        "midpoint_close_only_candidate_signals": len(midpoint_close_signals),
        "midpoint_close_only_selection": midpoint_report.get("train_only_filter_selection"),
        "midpoint_close_only_test": {
            name: {
                key: value["segments"]["test"].get(key)
                for key in ("trades", "wins", "losses", "win_rate_pct",
                            "profit_factor", "expectancy_r",
                            "fixed_10000_net_pnl_inr", "max_drawdown_pct")
            }
            for name, value in midpoint_report.get("strategies", {}).items()
        },
        "topdown_entry_matrix_report": str(out / "topdown_entry_matrix_report.json") if args.topdown_entry_matrix else None,
        "topdown_entry_matrix_models": {name: model["segments"] for name, model in topdown_report.get("models", {}).items()},
        "topdown_context_filter_models": {name: model["segments"] for name, model in topdown_report.get("context_filter_models", {}).items()},
        "topdown_entry_matrix_selection": topdown_report.get("selection"),
        "poi_lifecycle_charts_html": str(poi_chart_path),
        "poi_lifecycle": report["poi_lifecycle"],
        "candles": len(candles),
        "diagnostics": diagnostics,
        "test": {
            name: data["segments"]["test"] | {"trade_records": f"{len(data['segments']['test']['trade_records'])} rows"}
            for name, data in report["strategies"].items()
        },
        "fee_sensitivity": report["test_fee_sensitivity"],
    }))


if __name__ == "__main__":
    main()