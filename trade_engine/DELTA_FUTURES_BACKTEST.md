# Delta BTC Futures Backtest (Research Only)

A separate research workflow for Delta Exchange India BTCUSD perpetual futures. It does not alter the existing scanner, daily report, or `index.html`.

## Run
GitHub Actions -> **ChartLab Delta BTC Futures Backtest** -> Run workflow. Choose days and USD/INR assumption. Artifacts include a JSON summary and per-trade CSV.

## Data
Uses Delta public `GET /v2/history/candles`:
- `BTCUSD` 5m traded-price candles
- `MARK:BTCUSD` 5m mark-price history
- `FUNDING:BTCUSD` historical funding series

No API key is used. No orders are sent.

## Strategy hypothesis (mechanical ICT/SMC-inspired rules)
- 1D and 4H EMA regime filter.
- 1H liquidity sweep plus close-through-prior-candle CHoCH proxy.
- 15m displacement FVG proxy.
- 5m completed-candle breakout confirmation; next candle open entry.
- Swing/ATR stop, 2R target, four-hour maximum holding period.
These are reproducible OHLCV proxies, not claims about institutional order flow or a strategy used by all top traders.

## Portfolio model
- Starting equity scenarios: ₹1,000 / ₹2,500 / ₹5,000 / ₹10,000.
- Leverage scenarios: 1x / 2x / 3x / 5x.
- Risk sizing: 1% of current equity at stop, capped by equity × leverage.
- BTCUSD lot step: 0.001 BTC. Target INR notional is converted to BTC using entry price × USD/INR before rounding down; the executed INR notional can be below target due to lot rounding.
- Taker fee assumption 0.05% per side plus 18% GST on fee; slippage 2 bps per side.
- Funding uses historical Delta funding observations; positive funding is paid by longs and received by shorts. Confirm the series timestamp and unit semantics before relying on funding P&L.
- USD/INR is a configurable constant assumption (default 86), not a historical FX series.

## Critical limitations
This is not a broker-grade execution simulator. Higher-timeframe availability is interval-aware: 15m/1h/4h/1d candles are exposed only after their own interval closes, and aggregation drops incomplete or gapped bars. The simplified isolated-margin proxy now checks historical mark-price OHLC and applies the published base/scaled MMR formula, but it still does not reproduce Delta's exact bankruptcy price, liquidation fee, partial liquidation, or within-candle event ordering. Same-bar ambiguity is treated conservatively when mark-price liquidation and traded-price stop/target are both touched. Funding series units/timestamps and API coverage must be checked in each run's output. Minimum lot size can make ₹1,000 and ₹2,500 scenarios infeasible at some leverage levels. This Delta strategy remains a separate EMA/sweep/FVG proxy, not the Guardeer SMC POI strategy. Do not use results for live trading without independent validation, out-of-sample testing and paper trading.
