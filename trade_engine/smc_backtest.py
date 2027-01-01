#!/usr/bin/env python3
"""Historical BTCUSDT SMC research runner. Does not send alerts or place orders."""
import argparse
import csv
import json
import os
from pathlib import Path

from market_data import fetch_history
from smc_engine import run_backtest

DEFAULT_DAYS = max(365, int(os.getenv("SMC_HISTORY_DAYS", "730")))
MAX_CANDLES = max(40000, int(os.getenv("SMC_MAX_CANDLES", "80000")))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=DEFAULT_DAYS)
    parser.add_argument("--max-candles", type=int, default=MAX_CANDLES)
    parser.add_argument("--interval", choices=("5m", "15m"),
                        default=os.getenv("SMC_INTERVAL", "15m"))
    parser.add_argument("--output-dir", default="reports")
    parser.add_argument(
        "--source", choices=("auto", "api", "archive"),
        default=os.getenv("SMC_DATA_SOURCE", "auto"),
        help="Historical data source; use archive for reproducible long backtests.",
    )
    args = parser.parse_args()

    interval_minutes = int(args.interval[:-1])
    candles_per_day = 1440 // interval_minutes
    candles = fetch_history(
        args.interval, args.days, max_candles=args.max_candles, source=args.source
    )
    minimum_candles = max(12000, int(args.days * candles_per_day * 0.97))
    if len(candles) < minimum_candles:
        raise RuntimeError(
            f"Only {len(candles)} completed {args.interval} candles fetched from {args.source}; "
            f"need at least {minimum_candles} for a reliable {args.days}-day test."
        )

    interval_ms = interval_minutes * 60 * 1000
    gaps = sum(
        1 for left, right in zip(candles, candles[1:])
        if int(right["t"]) - int(left["t"]) != interval_ms
    )
    print(
        f"Loaded {len(candles)} completed {args.interval} candles using source={args.source}; "
        f"detected {gaps} interval gaps."
    )
    report = run_backtest(candles)
    report["data_source_requested"] = args.source
    report["interval_gaps"] = gaps
    report[f"{args.interval}_interval_gaps"] = gaps
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "smc_backtest.json"
    csv_path = out_dir / "smc_trades.csv"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    trades = [trade for segment in report["trades"].values() for trade in segment]
    pd_filtered_trades = [
        trade for segment in report["pd_filtered_trades"].values() for trade in segment
    ]
    strategy_trades = [
        trade
        for module_data in report["strategies"].values()
        for segment_trades in module_data["trades"].values()
        for trade in segment_trades
    ]
    fields = [
        "side", "setup", "poi_module", "block_type", "confluences",
        "liquidity_source", "bias", "entry_mode", "entry_time", "exit_time",
        "external_sweep_index", "external_pool", "external_pool_level",
        "mss_index", "mss_swing_index", "block_source_start_index",
        "htf_poi_type", "htf_poi_created_index", "htf_poi_source_index",
        "htf_poi_touch_index", "ltf_mss_index", "ltf_mss_swing_index",
        "ltf_fvg_created_index", "idm_index", "idm_level", "sweep_index",
        "zone_created_index", "zone_source_index",
        "direction_reversed", "direction_reversed_from",
        "daily_narrative_side", "narrative_aligned", "parent_timeframe_context_aligned",
        "hierarchical_context_state", "hierarchy_countertrend_frames",
        "fractal_trend_signature", "ote_aligned",
        "entry", "stop", "target", "exit", "outcome", "gross_r", "net_r",
        "entry_rr", "net_return_pct",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(trades)

    strategy_csv_path = out_dir / "smc_strategy_trades.csv"
    with strategy_csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(strategy_trades)

    pd_csv_path = out_dir / "smc_pd_filtered_trades.csv"
    with pd_csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(pd_filtered_trades)

    reverse_trades = [
        trade
        for segment_trades in report["direction_reversal_diagnostic"]["trades"].values()
        for trade in segment_trades
    ]
    reverse_csv_path = out_dir / "smc_reversed_trades.csv"
    with reverse_csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(reverse_trades)

    def brief(stats):
        keys = (
            "trades", "wins", "losses", "win_rate_pct", "profit_factor",
            "expectancy_r", "total_net_r", "net_return_pct", "max_drawdown_pct",
        )
        return {key: stats[key] for key in keys}

    print("SMC_BACKTEST_SUMMARY=" + json.dumps({
        "engine": report["engine"],
        "timeframe": report["timeframe"],
        "direction_reversal_diagnostic": report["direction_reversal_diagnostic"]["segments"],
        "candles": report["candles"],
        "signals": report["signals"],
        "selected_portfolio_signals": report["selected_portfolio_signals"],
        "diagnostics": report["diagnostics"],
        "strategy_summary": {
            module: {
                "candidate_signals": data["candidate_signals"],
                "pd_aligned_signals": data["pd_aligned_signals"],
                "research": brief(data["segments"]["research"]),
                "validation": brief(data["segments"]["validation"]),
                "test": brief(data["segments"]["test"]),
                "pd_aligned": {
                    "candidate_signals": data["pd_aligned"]["candidate_signals"],
                    "research": brief(data["pd_aligned"]["segments"]["research"]),
                    "validation": brief(data["pd_aligned"]["segments"]["validation"]),
                    "test": brief(data["pd_aligned"]["segments"]["test"]),
                },
                "eligible_fills": data["fill_audit"]["eligible_entries"],
                "high_cost_fills": data["fill_audit"]["eligible_high_cost_entries"],
            }
            for module, data in report["strategies"].items()
        },
        "pd_filtered_segments": report["pd_filtered_segments"],
        "direction_reversal_test": report["direction_reversal_diagnostic"]["segments"]["test"],
        "reverse_trades_csv": str(reverse_csv_path),
        "pd_filtered_fee_sensitivity_test_segment": report["pd_filtered_fee_sensitivity_test_segment"],
        "fee_sensitivity_test_segment": report["fee_sensitivity_test_segment"],
        "fill_audit": {
            "candidate_signals": report["fill_audit"]["candidate_signals"],
            "eligible_entries": report["fill_audit"]["eligible_entries"],
            "eligible_high_cost_entries": report["fill_audit"]["eligible_high_cost_entries"],
            "rejected_by_reason": report["fill_audit"]["rejected_by_reason"],
            "actual_entry_rr": report["fill_audit"]["actual_entry_rr"],
            "estimated_cost_R": report["fill_audit"]["estimated_cost_R"],
        },
        "pd_filtered_fill_audit": {
            "candidate_signals": report["pd_filtered_fill_audit"]["candidate_signals"],
            "eligible_entries": report["pd_filtered_fill_audit"]["eligible_entries"],
            "eligible_high_cost_entries": report["pd_filtered_fill_audit"]["eligible_high_cost_entries"],
            "rejected_by_reason": report["pd_filtered_fill_audit"]["rejected_by_reason"],
        },
        "segments": report["segments"],
        "report": str(report_path),
        "trades_csv": str(csv_path),
        "strategy_trades_csv": str(strategy_csv_path),
        "pd_filtered_trades_csv": str(pd_csv_path),
    }))


if __name__ == "__main__":
    main()
