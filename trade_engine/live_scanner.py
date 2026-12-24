#!/usr/bin/env python3
"""One-shot GitHub Actions / continuous local BTC research scanner."""
import argparse
import json
import os
import time
import traceback
from datetime import datetime
from config import SCAN_INTERVAL_SECONDS, HISTORY_DAYS, REPORT_DIR, IST
from market_data import load_live_timeframes, fetch_history
from strategy_engine import find_setups, find_watchlist, analyse_timeframe
from backtester import run_backtest
from market_journal import Journal
from email_alerts import send_signal, send_watchlist


def run_once(journal):
    data = load_live_timeframes()
    today = datetime.now(IST).date().isoformat()
    if journal.data.get('backtest_date') != today:
        history = fetch_history('15m', HISTORY_DAYS)
        bt = run_backtest(history)
        journal.data['backtest'] = bt
        journal.data['backtest_date'] = today
        journal.save()
        os.makedirs(REPORT_DIR, exist_ok=True)
        with open(os.path.join(REPORT_DIR, 'latest_backtest.json'), 'w', encoding='utf-8') as f:
            json.dump(bt, f, indent=2)
    bt = journal.data.get('backtest') or {'status': 'not_run', 'trades': 0}
    snapshots = {tf: analyse_timeframe(c, tf) for tf, c in data.items() if len(c) >= 80}
    journal.record_snapshot({
        'time': datetime.now(IST).isoformat(),
        'timeframes': {tf: {'price': v['price'], 'trend': v['trend'], 'bias': v['bias'], 'event': v['event']}
                       for tf, v in snapshots.items() if v}
    })

    # Confirmed trade emails remain gated by the historical baseline.
    baseline_ok = (bt.get('status') == 'complete' and bt.get('trades', 0) >= 10
                   and (bt.get('net_profit_factor') or 0) >= 1.05)
    sent_this_scan = False
    if baseline_ok:
        for signal in find_setups(data):
            if signal['rr'] < 2 or signal['score'] < 3 or not journal.can_send(signal['signal_key']):
                continue
            send_signal(signal, bt)
            journal.mark_sent(signal['signal_key'])
            sent_this_scan = True
            print('Sent confirmed trade:', signal['side'], signal['timeframe'], signal['rr'])
            break
    else:
        print('Confirmed trade emails paused by baseline gate:', bt)

    # Watchlist is a conditional WAIT alert, not an instruction to enter.
    # It shares the same daily cap and dedupe journal as trade emails.
    if not sent_this_scan:
        for idea in find_watchlist(data):
            if not journal.can_send(idea['signal_key']):
                continue
            send_watchlist(idea)
            journal.mark_sent(idea['signal_key'])
            print('Sent conditional watchlist:', idea['side'], idea['timeframe'])
            break
    print('Scan complete:', datetime.now(IST).isoformat())


def main():
    parser = argparse.ArgumentParser(description='ChartLab BTC research scanner')
    parser.add_argument('--once', action='store_true', help='run one scan and exit')
    args = parser.parse_args()
    journal = Journal()
    if args.once:
        run_once(journal)
        return
    print('ChartLab scanner started. Interval:', SCAN_INTERVAL_SECONDS, 'seconds')
    while True:
        started = time.time()
        try:
            run_once(journal)
        except Exception as exc:
            print('Scan error:', repr(exc))
            traceback.print_exc()
        time.sleep(max(5, SCAN_INTERVAL_SECONDS - (time.time() - started)))


if __name__ == '__main__':
    main()
