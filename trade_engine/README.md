# ChartLab BTC Regime Strategy Research

This research-only BTCUSDT alert engine contains two independently evaluated strategy hypotheses. It leaves index.html, daily_analysis.py, and .github/workflows/daily-btc-report.yml unchanged.

## Engines

### Trend breakout + retest
- 4H and 1H EMA50/EMA200 direction must agree.
- 4H ADX(14) must exceed the candidate threshold.
- A completed 1H close must break the prior Donchian high/low.
- A later completed 15M candle must revisit the level and close back in the breakout direction.
- Stop is beyond the recent 4-bar 15M swing plus ATR buffer; target is a candidate 1.5R or 2R.

### Range mean reversion
- 4H ADX and EMA50/EMA200 separation must both indicate a range.
- A completed 15M candle trades outside Bollinger(20, candidate deviation) and closes back inside.
- RSI(14) confirms the reversal; target is the Bollinger midpoint.
- Stop is beyond the signal candle extreme plus ATR buffer; minimum signal-close reward/risk is configurable.

## Parameter research and anti-overfit controls
- Candidate grids are deliberately small: 32 trend combinations and 48 mean-reversion combinations.
- The first 65% of candles is used to select parameters. Selection requires at least 12 training trades, PF >= 1, positive expectancy, and training drawdown <= 20%.
- The next 17.5% is a separate validation segment. The final 17.5% is an untouched test segment.
- Validation and final test each require at least 8 trades, PF >= 1.05, positive expectancy, and max drawdown <= 20% before confirmed trade alerts are enabled.
- Parameters are ranked using training data only. Validation/test outcomes do not select or tune parameters.
- Metrics include separate LONG/SHORT results, win rate, profit factor, expectancy in R, total net R, return and drawdown.
- Entry is the next 15M candle open after the signal close. The simulator rechecks actual next-open R:R and rejects fills below the engine's minimum. It also rejects trades where estimated round-trip fees + slippage exceed 0.25R.
- Same-bar stop/target uses stop-first logic; stop gaps fill at the worse opening price. Backtest trades are closed after at most 96 15M bars.

## Costs and limitations
- Historical input is Binance public BTCUSDT spot OHLCV (default 300 days; maximum 30,000 candles).
- Default costs are 5 bps fee and 2 bps slippage per side.
- Funding, open interest, liquidation data, futures contract mechanics and leverage are not modelled. These results are not Delta futures validation.
- If no training candidate qualifies or either validation/test gate fails, both confirmed trade alerts and conditional watchlists stay disabled for that strategy.
- A positive historical test is not proof of future edge. Recheck on new periods, include realistic futures funding/fees before using perpetuals, and paper-trade before risking capital.

## Run
From trade_engine/:

    python live_scanner.py --once

The scanner writes reports/latest_backtest.json and persists the journal. Scheduled GitHub Actions runs are best-effort, not a guaranteed daemon.


## Guardeer-inspired SMC research engine (separate, no live alerts)

The first mechanical SMC research implementation is in \`smc_engine.py\`. Its lecture-to-rule mapping and known approximations are documented in \`SMC_RULEBOOK.md\`.

V1 core setup:
- Completed UTC Monthly/Weekly/Daily context and a rolling 20-day dealing-range proxy.
- OHLC/OLHC intraperiod path for completed HTF bars; Daily PDH/PDL sweep-and-reclaim bias.
- Confirmed three-candle STH/STL pivots, nested ITH/ITL candidates, body-close BOS/CHoCH and first post-break IDM candidates.
- External/internal liquidity sweep candidate, then same-direction CHoCH.
- Three-candle FVG and displacement-origin OB/AOB candidate; core entry requires OB/FVG overlap and a later retest.
- Resting POI-midpoint limit-entry assumption on the retest candle, conservative stop-first handling, fees/slippage and INR P&L examples.

Run the research backtest from \`trade_engine/\`:

    python smc_backtest.py --days 730 --max-candles 80000 --output-dir reports

The GitHub Actions workflow \`smc-research.yml\` runs the full pytest suite and a 730-day BTCUSDT spot research backtest. Reports are uploaded as an Actions artifact. This workflow is research-only: it does not send emails, modify the existing scanner, or place orders.

Important v1 limitations:
- It is a conservative, mechanical approximation, not a verbatim recreation of every discretionary lecture example.
- The four Lecture 6 POI modules and advanced block types are not all independent entry strategies yet. See the rulebook for exact coverage and gaps.
- Execution is 15M only; 1M/5M refinement is not implemented in v1.
- Research/validation/test segments are chronological diagnostics with fixed rules, not proof of profitability.
- Data is Binance BTCUSDT spot OHLCV. This is not Delta perpetual validation; funding, mark-price, leverage and liquidation mechanics are excluded.
- No SMC alerts are enabled by this workflow. A low/negative/insufficient out-of-sample result must remain a failed/insufficient result, not be tuned until it looks profitable.
