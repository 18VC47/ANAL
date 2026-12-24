# ChartLab BTC Trade Research Engine

This is an **add-on** to the existing ChartLab chart and daily report. It does not modify the chart HTML or replace `daily_analysis.py`.

## What it does

- Scans completed Binance BTCUSDT candles on 5m, 15m, 30m, 1h, 2h, 4h and 1d; 45m is aggregated from 15m candles.
- Uses 1h + 4h trend agreement, an execution-timeframe FVG / displacement-OB proxy retest, and completed-candle confirmation to identify candidates.
- Requires a structurally observed opposing 1h swing target and at least 1:2 estimated reward/risk. It prefers 1:3+ when the actual structure supports it; it does not fabricate a distant target to force a ratio.
- Sends at most four emails per IST day and avoids repeat alerts for the same signal key.
- Stores compact market snapshots, sent-alert keys and the daily backtest in `state/market_journal.json`.
- Backtests a clearly-labelled baseline 15m EMA20/EMA50 pullback strategy on up to `HISTORY_DAYS` days of historical candles, including assumed fees and slippage. The live scanner pauses alerts unless the baseline has at least 10 trades and profit factor above 1.05.

## Important limitations

- SMC terms such as BOS, CHoCH, FVG, order block, mitigation block and advanced order block have discretionary definitions. This first implementation only calculates explicitly documented mechanical proxies; it does **not** claim to detect institutional orders or reliably classify advanced/mitigation blocks.
- The backtest is a baseline filter, not proof that the separate live setup strategy has a profitable edge. It is not a full walk-forward validation. Review `reports/latest_backtest.json` before relying on alerts.
- A historical 1:2 target is not guaranteed. Fees, slippage, spread, funding and fast-market execution can change results. No orders are placed.
- The scanner requires an always-on machine/VPS. GitHub scheduled workflows can be delayed and are not a dependable five-minute daemon. On Windows, keep the scanner terminal open or run it on an always-on VPS.
- Public Binance market-data endpoints are used. If they are unavailable in your region/network, the scan logs the error and retries on the next cycle.

## Setup (Windows)

1. Install Python 3.10+.
2. Set environment variables `GMAIL_SENDER`, `GMAIL_APP_PASSWORD`, and `REPORT_TO`. Use a Google App Password, not your normal Gmail password.
3. Optional: set `SCAN_INTERVAL_SECONDS=300`, `MAX_EMAILS_PER_DAY=4`, `HISTORY_DAYS=120`.
4. Double-click `run_scanner_windows.bat`.
5. Keep the terminal open. The scanner will fetch historical candles for the backtest on first run, then scan continuously.

No third-party Python packages are required. The first historical download can take a few minutes. The `state/` and `reports/` folders are created automatically.

## Run one-off backtest

From this folder:

```bash
py -3 -c "from market_data import fetch_history; from backtester import run_backtest; import json; print(json.dumps(run_backtest(fetch_history('15m', 120)), indent=2))"
```

## Existing daily report

Keep the root-level `daily_analysis.py` and its existing workflow/secrets as-is. It remains independent of this scanner.
