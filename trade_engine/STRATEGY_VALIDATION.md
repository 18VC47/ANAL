# ChartLab Strategy Validation Engine

## Purpose

This workflow independently evaluates Guardeer-inspired POI modules on Binance BTCUSDT spot OHLCV. It is research only: it does not use private account endpoints, place orders, alter the live scanner, or edit index.html.

The primary validation chart is **BTCUSDT 5-minute** over approximately two years. The prior 15-minute research run remains available for comparison. Module results are kept separate; they are not blended into a single strategy.

## Modules and Lecture 1–11 context

- POI1 — IDM sweep and reclaim (IFSC-style body close back through the level).
- POI2 — IDM invalidation followed by the first fresh OB/AOB beyond IDM and its rejection retest.
- POI3 — last relevant OB associated with the structure-changing CHoCH, then its retest.
- POI4 — sweep/reclaim of a level referenced by BOS/CHoCH structure.
- POI5 — external PDH/PDL/EQH/EQL sweep, first post-sweep swing break (Lecture 5 CHoCH/MSS exception), then OB/AOB or OB-FVG POI retest.
- POI HTF-to-LTF refinement — 15-minute OB/AOB/FVG POI tap, first confirmed 5-minute swing break (MSS/CHoCH), then a fresh 5-minute FVG retest with the stop beyond the higher-timeframe POI.
- Lecture 10 context — daily narrative (liquidity/rebalance plus next known destination), dealing-range Premium/Discount, and a separately reported 0.618–0.79 OTE proxy. Session/Killzone/CBDR windows are not hard-coded until exact timezone and AM/PM interpretation are verified.
- Lecture 11 context — completed 1D/4H/1H/30M/15M fractal structure snapshots and a weighted alignment score. These are context tags, not standalone entry signals.

The lecture's first four POIs are kept distinct from the Lecture 5 external-liquidity reversal sequence. Advanced block candidates are reported by the SMC research engine but are not substituted for these POI modules.

## Data and causality

- Source: Binance public BTCUSDT spot klines, 5-minute execution chart.
- Higher-timeframe Monthly / Weekly / Daily bias and 4H structure use only completed bars.
- Three-candle pivots become available after the right-hand candle closes.
- Sweep signals need a wick through and a close back across a previously known level.
- Rejection is confirmed at candle close; execution is the next candle open.
- POI zones are treated as single-use: an earlier touch or a close through the far side invalidates the later retest. The first zone touch must produce a directional rejection; subsequent revisits are not cherry-picked.
- Same-candle stop/target ambiguity resolves stop-first. A gap through a stop uses the worse opening price.
- At 5m, the time windows are 6 hours to confirm a sweep/structure sequence, 8 hours to retest a POI, and a 24-hour maximum holding period. The 15m comparison scales these same elapsed-time windows.

## Walk-forward protocol

The chronological candle series is divided once:
- First 60%: training only.
- Next 20%: validation.
- Last 20%: untouched test.

Candidate signals are generated once from the full causal candle series at a permissive 1R setup threshold. The training period compares 1.0R, 1.25R, 1.5R and 2.0R execution thresholds. A threshold is selected only when training has at least 30 trades, profit factor above 1.0 and positive expectancy; among eligible thresholds the highest training expectancy wins. Otherwise the 1.5R baseline is retained and labelled as no demonstrated training edge / insufficient sample. The frozen threshold is then reported on validation and test. Test performance is not used to choose the threshold.

Each POI1–POI5 and the separate HTF-to-LTF refinement module are simulated independently with one open position at a time. Per-module Lecture 1–11 context ablations are also reported separately. The refinement module requires 5-minute execution and is reported as unavailable in the 15-minute comparator. This answers which module is contributing or failing rather than allowing one module to hide another's results.

## Lecture 1–11 ablations

For each POI module the report now includes:
- Fractal-aligned only.
- Daily-Narrative-aligned only.
- Premium/Discount-aligned only.
- OTE 0.618–0.79 on the rolling 20-completed-day range proxy.
- Fractal + Daily Narrative.
- Four-Pillar context (the POI signal already supplies its structure/liquidity setup; the filter adds aligned Fractal and Daily Narrative context).
- Full context + Premium/Discount + OTE proxy.

All ablations reuse the module's RR threshold selected on unfiltered training data only. The added filters are not re-tuned on Validation or the untouched Test segment. Small or zero trade counts are reported as insufficient evidence, not as proof that a concept does not work.

## Costs and INR examples

Default Binance spot research assumptions:
- Taker fee: 5 bps per side.
- Slippage: 2 bps per side.
- Costs are charged on entry and exit.
- Fee sensitivity is reported at 2 / 5 / 10 bps per side with slippage unchanged.

For simple rupee interpretation, every trade is translated as a **fixed ₹1,000 position notional** and ₹10,000 notional. This additive view does not compound. The report also provides a separate illustration of a ₹1,000 starting spot account that deploys its current full balance per sequential trade, with no leverage and no overlapping positions; its equity compounds and resets independently at the start of each validation/test segment. It shows gross P&L, estimated fees/slippage and net P&L, plus the estimated amount at risk if the stop is hit. A ₹1,000 position is **not** ₹1,000 at risk; stop-risk depends on the stop distance.

USDT-to-INR is a static, configurable assumption (--fx-inr-per-usdt, default 92.86) for illustrative quantities only, not a historical FX series. No leverage or funding is applied to the Binance spot POI model.

## Separate Delta futures benchmark

The workflow also runs the existing 180-day Delta BTCUSD perpetual research model. It uses Delta's own traded-price, mark-price and funding data with its own contract, lot, fee and simplified liquidation assumptions. It is a separate futures hypothesis, **not** a Guardeer POI implementation and not directly interchangeable with Binance BTCUSDT spot results. Inspect delta/delta_btc_futures_backtest.json and its trade CSV separately.

## Reports

The GitHub Actions artifact contains:
- strategy_validation.json: module-wise training grid, frozen thresholds, validation/test results and fee sensitivity.
- strategy_validation_trades.csv: trade-by-trade entry/stop/target/exit, fixed-₹1,000-notional rupee P&L, and ₹1,000 starting-account equity trace.
- delta/delta_btc_futures_backtest.json: separate Delta futures benchmark.
- delta/delta_btc_futures_trades.csv: Delta per-trade INR accounting.

## Interpretation

A green workflow means the code and data pipeline completed; it does not mean the strategy is profitable. Do not activate live alerts from these research results alone. If train sample size is small, the strategy has negative expectancy, the validation/test periods disagree, or costs consume the move, classify it as insufficient evidence or failed—not as a strategy to deploy. The transcript examples come from discretionary Bank Nifty chart readings; a deterministic OHLCV test on BTCUSDT cannot reveal actual order-book intent or reproduce every human judgement.
