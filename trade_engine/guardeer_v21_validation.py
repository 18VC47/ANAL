#!/usr/bin/env python3
"""Walk-forward research validation for Guardeer Lectures 1-11 strategy v2.1."""
from __future__ import annotations

import argparse
import csv
import json
from datetime import datetime, timezone
from pathlib import Path

from research_market_data import fetch_history
from guardeer_v21 import generate_signals, build_walk_forward_report
from poi_visual_reports import (
    summarise_poi_journal, write_poi_lifecycle_csv, write_trade_charts_html,
    write_poi_touch_charts_html,
)


def iso(ms: int) -> str:
    return datetime.fromtimestamp(ms / 1000, timezone.utc).isoformat()


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--days", type=int, default=730)
    parser.add_argument("--max-candles", type=int, default=220000)
    parser.add_argument("--fee-bps", type=float, default=5.0)
    parser.add_argument("--slippage-bps", type=float, default=2.0)
    parser.add_argument("--allow-1h-reversal", action="store_true",
                        help="Enable 1H countertrend fallback only after recent sweep + 15M CHoCH")
    parser.add_argument("--output-dir", default="reports/guardeer_v2_1")
    args = parser.parse_args()

    candles = fetch_history("5m", days=args.days, max_candles=args.max_candles)
    if len(candles) < 5000:
        raise RuntimeError(f"Only {len(candles)} completed 5m candles retrieved")
    signals, diagnostics = generate_signals(
        candles, allow_1h_reversal=args.allow_1h_reversal
    )
    midpoint_close_signals = diagnostics.pop("midpoint_close_only_signals", [])
    mss_direct_signals = diagnostics.pop("mss_direct_signals", [])
    poi_journal = diagnostics.pop("poi_journal", [])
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