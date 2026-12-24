# ChartLab BTC — Existing Chart + Daily Report + Trade Alert Engine

This bundle keeps the existing chart and daily email report, and adds a separate research-based BTC alert scanner.

## What was preserved

- `index.html` is copied byte-for-byte from the uploaded `index(1).html`. No chart, drawing, replay, candle-fetching, or UI code was changed.
- `daily_analysis.py` is retained as the existing daily report generator.
- The existing daily GitHub Actions workflow is retained at `.github/workflows/daily-btc-report.yml`.
- The chart launcher `run_windows.bat` is unchanged.

## New trade-alert engine

See `trade_engine/README.md` for details. It adds separate modules for data retrieval, market-structure candidates, strategy filtering, historical baseline backtesting, persistent journal, email formatting, and live scanning.

### Start the scanner

1. Install Python 3.10+.
2. Configure environment variables `GMAIL_SENDER`, `GMAIL_APP_PASSWORD`, and `REPORT_TO` on the machine/VPS. Use a Google App Password.
3. Run `run_trade_scanner_windows.bat` and keep the terminal open, or run `python live_scanner.py` from `trade_engine/`.
4. It scans on a configurable interval (default 5 minutes), sends only qualifying new setups, and caps emails at four per IST day.

**Important:** A five-minute scanner needs an always-on computer or VPS. GitHub Actions scheduled runs are not a reliable continuous daemon and may be delayed. The daily report workflow remains separate.

## Safety / research limitations

- No exchange orders are placed; this is an alert/research tool only.
- The current SMC labels are mechanical proxies, not authoritative interpretations of discretionary concepts. In particular, Advanced Order Blocks and Mitigation Blocks are not claimed to be reliably detected.
- The historical backtest is a baseline 15m EMA pullback test with assumed fees/slippage. It is a coarse quality gate, not a validated backtest of every live multi-timeframe setup. Review the JSON result before acting. This first build should be treated as a research prototype and paper-tested before real-money use.
- Minimum estimated R:R is 1:2. The scanner will not force a trade when the actual opposing swing target does not support it. 1:3 or 1:4 is preferred only when structure permits.
- Historical performance does not guarantee future results. Verify every entry, stop and target on the chart yourself.

## Credentials

Never put Gmail passwords or API keys into source code. Add them as environment variables or GitHub repository secrets. `.env.example` contains placeholders only.
