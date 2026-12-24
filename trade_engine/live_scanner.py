#!/usr/bin/env python3
"""BTC setup scanner. Supports continuous local mode and one-shot CI mode."""
import argparse, json, os, time, traceback
from datetime import datetime
from config import SCAN_INTERVAL_SECONDS, HISTORY_DAYS, REPORT_DIR, IST
from market_data import load_live_timeframes, fetch_history
from strategy_engine import find_setups, analyse_timeframe
from backtester import run_backtest
from market_journal import Journal
from email_alerts import send_signal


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
    bt = journal.data.get('backtest') or {'status': 'not_run', 'trades': 0, 'win_rate_pct': 0}
    snapshots = {tf: analyse_timeframe(c, tf) for tf, c in data.items() if len(c) >= 80}
    journal.record_snapshot({
        'time': datetime.now(IST).isoformat(),
        'timeframes': {
            tf: {'price': v['price'], 'trend': v['trend'], 'bias': v['bias'], 'event': v['event']}
            for tf, v in snapshots.items() if v
        }
    })
    if bt.get('status') != 'complete' or bt.get('trades', 0) < 10 or (bt.get('net_profit_factor') or 0) < 1.05:
        print('Alerts paused: historical baseline has insufficient trades or weak profit factor.', bt)
        return
    setups = find_setups(data)
    for signal in setups:
        if signal['rr'] < 2 or signal['score'] < 4:
            continue
        if not journal.can_send(signal['signal_key']):
            continue
        send_signal(signal, bt)
        journal.mark_sent(signal['signal_key'])
        print('Sent', signal['side'], signal['timeframe'], signal['rr'])
        break
    print('Scan complete:', datetime.now(IST).isoformat(), 'candidates=', len(setups))


def main():
    parser = argparse.ArgumentParser(description='ChartLab BTC research alert scanner')
    parser.add_argument('--once', action='store_true', help='run one scan and exit (for GitHub Actions)')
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
