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


## Guardeer-inspired SMC v2 research engine (separate, no live alerts)

The separate engine is `smc_engine.py`; the lecture-to-rule mapping and explicit approximations are documented in `SMC_RULEBOOK.md`.

V2 evaluates these modules independently:
- Lecture 6: `POI1_IDM_SWEEP`, `POI2_FIRST_OB_BEYOND_IDM`, `POI3_LAST_OB_BEFORE_CHOCH`, `POI4_BOS_CHOCH_SWEEP`.
- Lecture 7: `ADV_AOB_RETEST`, `ADV_MITIGATION_RETEST`, `ADV_BREAKER_RETEST`, `ADV_REJECTION_RETEST`, `ADV_RECLAIM_RETEST`.
- Lecture 8/9: STH/STL, ITH/ITL, protected swing candidates, Monthly/Weekly/Daily bias, PDH/PDL sweep-reclaim, Premium/Discount and BPR confluence.

Run a 2-year research test from `trade_engine/`:

    python smc_backtest.py --days 730 --max-candles 80000 --output-dir reports

The `smc-research.yml` workflow runs the full pytest suite and BTCUSDT spot backtest. It uploads:
- `smc_backtest.json` — overall portfolio, all independent modules, chronological metrics, fill audit and fee sensitivity.
- `smc_trades.csv` — deterministic one-position portfolio trades.
- `smc_strategy_trades.csv` — trade-level output for each POI and advanced-block module separately.
- `smc_pd_filtered_trades.csv` — strict Premium/Discount-aligned portfolio trades.

Important:
- Long setups require bullish HTF bias and Discount; shorts require bearish bias and Premium. Opposing 4H structure blocks a candidate.
- High estimated cost relative to stop-risk is not used as a blanket filter. Fees/slippage are deducted from every trade; cost-in-R is reported and fee sensitivity is tested.
- The four POIs and advanced blocks use explicit mechanical approximations. Review the rulebook before treating a detector as a faithful recreation of discretionary video examples.
- No SMC live alerts are enabled by this research workflow. It does not modify the existing email scanner or daily BTC report and does not place orders.
- Binance BTCUSDT spot results are not Delta perpetual results; funding, mark-price, leverage and liquidation are excluded.
