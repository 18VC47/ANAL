#!/usr/bin/env python3
"""One-shot GitHub Actions / continuous local BTC dual-regime research scanner."""
import argparse
import json
import os
import time
import traceback
from datetime import datetime

from config import SCAN_INTERVAL_SECONDS, HISTORY_DAYS, REPORT_DIR, IST
from market_data import load_live_timeframes, fetch_history
from regime_engine import find_regime_setups, find_regime_watchlist, run_regime_backtest
from market_journal import Journal
from email_alerts import send_signal, send_watchlist


def _strategy_stats(backtest, strategy):
    return (backtest.get("out_of_sample") or {}).get(strategy, {}).get("metrics") or {}


def _trade_gate(backtest, signal):
    """Validate each live engine against its own chronological holdout results."""
    stats = _strategy_stats(backtest, signal.get("strategy", ""))
    trades = int(stats.get("trades") or 0)
    pf = stats.get("profit_factor")
    if trades < 10:
        return False, f"only {trades} out-of-sample trades; need at least 10"
    if pf is None or float(pf) < 1.0:
        return False, f"out-of-sample profit factor is {pf}; require at least 1.0"
    return True, "strategy-specific out-of-sample gate passed"


def _email_stats(backtest, strategy):
    stats = _strategy_stats(backtest, strategy)
    return {
        "trades": stats.get("trades", 0),
        "win_rate_pct": stats.get("win_rate_pct", 0),
        "net_profit_factor": stats.get("profit_factor"),
        "net_return_pct": stats.get("net_return_pct", 0),
        "sample": "Chronological out-of-sample holdout",
    }


def _write_backtest(backtest):
    os.makedirs(REPORT_DIR, exist_ok=True)
    path = os.path.join(REPORT_DIR, "latest_backtest.json")
    with open(path, "w", encoding="utf-8") as f:
        json.dump(backtest, f, indent=2)


def run_once(journal):
    data = load_live_timeframes()
    today = datetime.now(IST).date().isoformat()
    if (journal.data.get("backtest_date") != today
            or journal.data.get("backtest_engine") != "dual_regime_v1"):
        history = fetch_history("15m", HISTORY_DAYS, max_candles=30000)
        backtest = run_regime_backtest(history)
        journal.data["backtest"] = backtest
        journal.data["backtest_date"] = today
        journal.data["backtest_engine"] = "dual_regime_v1"
        journal.save()
        _write_backtest(backtest)
    else:
        backtest = journal.data.get("backtest") or {"status": "not_run"}

    journal.record_snapshot({
        "time": datetime.now(IST).isoformat(),
        "engine": "dual_regime_v1",
        "backtest_status": backtest.get("status"),
        "timeframes": {
            tf: {
                "price": candles[-1]["c"],
                "trend": "Bullish" if candles[-1]["c"] > candles[-20]["c"] else "Bearish",
            }
            for tf, candles in data.items() if len(candles) >= 20
        },
    })

    sent_this_scan = False
    if backtest.get("status") != "complete":
        print("Trade alerts paused: dual-regime backtest unavailable:", backtest.get("reason"))
    else:
        for signal in find_regime_setups(data):
            allowed, reason = _trade_gate(backtest, signal)
            if not allowed:
                print("Confirmed trade filtered:", signal.get("strategy"), reason)
                continue
            if not journal.can_send(signal["signal_key"]):
                continue
            send_signal(signal, _email_stats(backtest, signal["strategy"]))
            journal.mark_sent(signal["signal_key"])
            sent_this_scan = True
            print("Sent confirmed regime trade:", signal["strategy"], signal["side"],
                  signal["timeframe"], "RR", signal["rr"])
            break

    # Conditional breakout watchlist is allowed even while an engine lacks
    # enough holdout observations; it is explicitly not an entry signal.
    if not sent_this_scan:
        for idea in find_regime_watchlist(data):
            if not journal.can_send(idea["signal_key"]):
                continue
            send_watchlist(idea)
            journal.mark_sent(idea["signal_key"])
            print("Sent conditional regime watchlist:", idea["strategy"], idea["side"])
            break

    print("Scan complete:", datetime.now(IST).isoformat())


def main():
    parser = argparse.ArgumentParser(description="ChartLab BTC dual-regime research scanner")
    parser.add_argument("--once", action="store_true", help="run one scan and exit")
    args = parser.parse_args()
    journal = Journal()
    if args.once:
        run_once(journal)
        return
    print("ChartLab dual-regime scanner started. Interval:", SCAN_INTERVAL_SECONDS, "seconds")
    while True:
        started = time.time()
        try:
            run_once(journal)
        except Exception as exc:
            print("Scan error:", repr(exc))
            traceback.print_exc()
        time.sleep(max(5, SCAN_INTERVAL_SECONDS - (time.time() - started)))


if __name__ == "__main__":
    main()
