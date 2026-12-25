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


def _strategy_stats(backtest, strategy, section):
    return (backtest.get(section) or {}).get(strategy, {}).get("metrics") or {}


def _segment_gate(stats):
    drawdown = stats.get("max_drawdown_pct")
    return (
        int(stats.get("trades") or 0) >= 8
        and float(stats.get("profit_factor") or 0) >= 1.05
        and float(stats.get("expectancy_r") or 0) > 0
        and drawdown is not None and float(drawdown) <= 20.0
    )


def _trade_gate(backtest, signal):
    """Require selected training params plus separate validation and untouched-test edge."""
    strategy = signal.get("strategy", "")
    if not backtest.get("selected_params", {}).get(strategy):
        return False, "no training candidate passed the positive expectancy / PF selection filter"
    validation = _strategy_stats(backtest, strategy, "validation")
    test = _strategy_stats(backtest, strategy, "test")
    if not _segment_gate(validation):
        return False, f"validation gate failed: trades={validation.get('trades')}, PF={validation.get('profit_factor')}, expectancy={validation.get('expectancy_r')}R"
    if not _segment_gate(test):
        return False, f"untouched test gate failed: trades={test.get('trades')}, PF={test.get('profit_factor')}, expectancy={test.get('expectancy_r')}R"
    return True, "training, validation and untouched-test gates passed"


def _email_stats(backtest, strategy):
    stats = _strategy_stats(backtest, strategy, "test")
    validation = _strategy_stats(backtest, strategy, "validation")
    return {
        "trades": stats.get("trades", 0),
        "win_rate_pct": stats.get("win_rate_pct", 0),
        "net_profit_factor": stats.get("profit_factor"),
        "net_return_pct": stats.get("net_return_pct", 0),
        "sample": (
            f"Untouched final test: PF {stats.get('profit_factor')}, "
            f"expectancy {stats.get('expectancy_r')}R, {stats.get('trades')} trades. "
            f"Prior validation: PF {validation.get('profit_factor')}, "
            f"expectancy {validation.get('expectancy_r')}R, {validation.get('trades')} trades."
        ),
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
            or journal.data.get("backtest_engine") != "dual_regime_v3_train_validate_test"):
        history = fetch_history("15m", HISTORY_DAYS, max_candles=30000)
        backtest = run_regime_backtest(history)
        journal.data["backtest"] = backtest
        journal.data["backtest_date"] = today
        journal.data["backtest_engine"] = "dual_regime_v3_train_validate_test"
        journal.save()
        _write_backtest(backtest)
    else:
        backtest = journal.data.get("backtest") or {"status": "not_run"}

    journal.record_snapshot({
        "time": datetime.now(IST).isoformat(),
        "engine": "dual_regime_v3_train_validate_test",
        "backtest_status": backtest.get("status"),
        "timeframes": {
            tf: {
                "price": candles[-1]["c"],
                "trend": "Bullish" if candles[-1]["c"] > candles[-20]["c"] else "Bearish",
            }
            for tf, candles in data.items() if len(candles) >= 20
        },
    })

    for strategy, research in (backtest.get("optimisation") or {}).items():
        training = research.get("training_metrics") or {}
        print(
            "Strategy research:", strategy,
            "status=", research.get("status"),
            "train_trades=", training.get("trades"),
            "validation_pass=", research.get("validation_pass"),
            "test_pass=", research.get("test_pass"),
        )

    sent_this_scan = False
    if backtest.get("status") != "complete":
        print("Trade alerts paused: dual-regime backtest unavailable:", backtest.get("reason"))
    else:
        selected_params = backtest.get("selected_params") or {}
        for signal in find_regime_setups(data, selected_params):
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
        selected = backtest.get("selected_params") or {}
        optimisation = backtest.get("optimisation") or {}
        validated_params = {
            strategy: params for strategy, params in selected.items()
            if (optimisation.get(strategy) or {}).get("live_gate_pass")
        }
        for idea in find_regime_watchlist(data, validated_params):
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
