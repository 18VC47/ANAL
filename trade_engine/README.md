# ChartLab BTC Dual-Regime Research Alerts

This research-only alert engine supports two independent BTCUSDT strategies and leaves index.html, daily_analysis.py, and .github/workflows/daily-btc-report.yml unchanged.

## Strategy engines

### 1. Trend breakout + retest
- 4H and 1H EMA50/EMA200 must be directionally aligned.
- 4H ADX(14) must be at least 18.
- A completed 1H close must break the previous 20 completed 1H candles' high/low.
- Entry confirmation requires a later completed 15M retest and rejection in the breakout direction.
- Initial stop is beyond the recent 4-bar 15M swing plus 0.1 ATR; target is 2R.

### 2. Range mean reversion
- 4H ADX(14) must be below 22 and 4H EMA50/EMA200 separation no more than 1.2%.
- A completed 15M candle must trade outside Bollinger(20, 2) and close back inside.
- RSI(14) confirmation: 38 or lower for long; 62 or higher for short.
- Target is the Bollinger midpoint; stop is beyond the signal candle extreme plus 0.1 ATR.
- The setup is ignored unless the signal-close reward/risk is at least 1.2R.

## Validation and alert rules
- regime_engine.py backtests each strategy independently using completed 15M candles and aggregated UTC-aligned 1H/4H context.
- Entry is the next 15M candle open, not the signal candle close.
- When stop and target are both touched in one bar, the backtest assumes stop first.
- Results include full-sample and chronological 75/25 holdout metrics: trade count, win rate, profit factor, expectancy in R, total net R, return and drawdown.
- Confirmed live alerts are gated by the matching strategy's own holdout: at least 10 OOS trades and profit factor at least 1.0. The old standalone EMA20/EMA50 backtest is not used to gate these strategies.
- If an engine lacks enough holdout trades or has a holdout profit factor below 1.0, confirmed trade emails are paused for that engine. Conditional breakout watchlist messages may still be sent.
- At most one alert is sent per workflow run; the shared cap remains four emails per IST day with journal deduplication.

## Data and costs
- Historical data comes from Binance public BTCUSDT spot OHLCV.
- Default history is 300 days (bounded by the fetcher to 30,000 candles).
- Backtest assumes 5 bps fee and 2 bps slippage per side unless configured otherwise.
- Funding, open interest, liquidation data, leverage, and futures contract mechanics are not included. Do not treat these spot results as Delta futures validation.
- Backtests are research evidence, not a guarantee of future performance. The chronological holdout can still be overfit through repeated strategy selection. Paper-test and independently review before risking capital.

## Running locally
From trade_engine/ run:

    python live_scanner.py --once

The scanner writes reports/latest_backtest.json and persists its scan journal. GitHub Actions scheduled runs are best-effort, not a guaranteed five-minute daemon.
