# ChartLab BTC Trade Research Engine

This add-on is separate from the existing chart and daily report. It does not change `index.html`, `daily_analysis.py`, or `.github/workflows/daily-btc-report.yml`.

## GitHub Actions setup

1. Copy `.github/workflows/btc-trade-alerts.yml` from this patch into the same path in the repository.
2. Replace `trade_engine/live_scanner.py` with the version in this patch.
3. In GitHub, open **Settings → Secrets and variables → Actions → New repository secret** and add:
   - `GMAIL_SENDER`: Gmail address used to send alerts.
   - `GMAIL_APP_PASSWORD`: Google App Password (not the normal Gmail password).
   - `REPORT_TO`: destination email address.
4. Open **Actions** and enable workflows if GitHub asks.
5. Run **ChartLab BTC Trade Alerts → Run workflow** once to test.

The schedule requests a scan every five minutes, but GitHub scheduled workflows are best-effort and can be delayed or skipped. It is not a guaranteed real-time 5-minute daemon. Each run performs one scan and exits. The journal and daily backtest are committed back to `main` so alert deduplication and the daily cap persist between runs.

## Existing scanner logic and limitations

- Uses completed Binance BTCUSDT candles and the existing multi-timeframe setup engine.
- Sends at most four emails per IST day and deduplicates signal keys.
- Requires the existing baseline backtest gate to pass before alerts are sent.
- The backtest is a baseline 15m EMA pullback test, not a full walk-forward validation of the live strategy.
- BOS/CHoCH/FVG/OB labels are mechanical proxies. Advanced Order Blocks and Mitigation Blocks are not reliably implemented in this version.
- No exchange orders are placed. Review every alert manually; historical performance does not guarantee future results.

## Local Windows mode

The existing `run_scanner_windows.bat` continues to run the scanner continuously. To run exactly one scan manually, use `py -3 live_scanner.py --once` from this directory.
