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
    parser.add_argument("--output-dir", default="reports")
    args = parser.parse_args()

    candles = fetch_history("15m", args.days, max_candles=args.max_candles)
    if len(candles) < 12000:
        raise RuntimeError(
            f"Only {len(candles)} completed 15m candles fetched; "
            "need at least 12000 for HTF bias and chronological tests."
        )

    report = run_backtest(candles)
    out_dir = Path(args.output_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    report_path = out_dir / "smc_backtest.json"
    csv_path = out_dir / "smc_trades.csv"
    report_path.write_text(json.dumps(report, indent=2), encoding="utf-8")

    trades = [trade for segment in report["trades"].values() for trade in segment]
    fields = [
        "side", "setup", "poi_module", "liquidity_source", "bias",
        "entry_time", "exit_time", "entry", "stop", "target", "exit",
        "outcome", "gross_r", "net_r", "entry_rr", "net_return_pct",
    ]
    with csv_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(trades)

    print("SMC_BACKTEST_SUMMARY=" + json.dumps({
        "engine": report["engine"],
        "candles": report["candles"],
        "signals": report["signals"],
        "fill_audit": {
            "candidate_signals": report["fill_audit"]["candidate_signals"],
            "eligible_entries": report["fill_audit"]["eligible_entries"],
            "rejected_by_reason": report["fill_audit"]["rejected_by_reason"],
            "actual_entry_rr": report["fill_audit"]["actual_entry_rr"],
            "estimated_cost_R": report["fill_audit"]["estimated_cost_R"],
        },
        "segments": report["segments"],
        "report": str(report_path),
        "trades_csv": str(csv_path),
    }))


if __name__ == "__main__":
    main()
