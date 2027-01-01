# Guardeer POI Path Strategy — Research v1

Status: research-only; no live alerts, order execution, or production scanner changes.

## The one setup

1. **Parent direction — 4H.** Use completed 4H structure. Bullish means confirmed nested higher highs / higher lows; bearish means lower highs / lower lows. A neutral 4H state means no trade.
2. **Map POIs — 4H first, then 1H.** Build 4H and 1H displacement-origin OB/AOB candidates. A 1H POI is eligible only when its full-block midpoint sits inside the active 4H dealing range. The 4H POI remains the primary context.
3. **Wait for the first POI touch.** Do not treat every later revisit as a fresh setup. A POI's first touch is consumed even when the context filter rejects it. Longs require a Discount-side touch; shorts require a Premium-side touch. A recent liquidity sweep is measured but is not a mandatory gate for all four Lecture 6 POIs.
4. **Confirm on 15M.** After the POI touch, wait for the first confirmed 15M swing in the setup direction. Require a completed 15M body close through that swing. Do not substitute a later swing if the first one fails the rule.
5. **Refine on 5M.** Wait for the first causal 5M FVG in the direction of the 15M MSS. Use its first retest only. The retest candle must close back through the FVG midpoint in the trade direction and close with directional body.
6. **Execute only after confirmation.** Entry is the next 5M open, not a retrospective FVG midpoint fill. Stop is beyond the more distant of the effective POI edge and MSS level, plus 0.10 × 5M ATR(14). Target is the nearest known unswept 4H swing or the previous completed day's high/low that has not already been swept that day. Reject the setup unless the planned and actual next-open reward/risk are both at least 1.5R.

## POI definitions and lifecycle

- **OB:** a grouped opposing-candle origin before a qualifying displacement/structure event, restricted to the relevant FVG-overlapping wick segment when valid FVG confluence exists.
- **AOB:** the full opposing-candle group when no qualifying FVG-overlap segment exists.
- **Fresh FVG-confluent OB:** the FVG-overlapping wick portion is the retest geometry.
- **AOB or OB after the associated FVG is fully filled:** use the full grouped block and its 50% mean threshold.
- **First touch:** the first 5M candle whose range intersects the active retest geometry, or crosses its required 50% mean threshold. A failed first touch is not re-labelled as a later fresh retest.
- **Full mitigation:** price wicks through the far edge of the complete grouped block. If this happens before a valid retest, the POI is consumed and cannot be treated as fresh. If it happens on the first touch candle, it is recorded as a full mitigation at first touch. This is separate from a close-based invalidation.
- **Invalidation:** a completed 5M close beyond the far edge of the full block before a valid touch or before the MSS/entry sequence completes.
- **Untouched:** no observed intersection within the 12-day observation window. Zones near the end of the dataset are marked as right-censored rather than counted as confirmed untouched observations.

The lifecycle CSV records the 4H/1H zone, first-touch candle, depth into the zone, 4H context at touch, MSS, 5M FVG, first retest, status, full mitigation, close invalidation and 24-hour post-touch excursions. Touch frequency is descriptive historical data, **not** a calibrated probability that a current POI will be reached.

## Backtest contract

- Venue/data: Binance BTCUSDT spot OHLCV, with 5M execution. Aggregated 15M, 30M, 1H, 4H, 1D, 1W and 1M context uses UTC-completed candles; incomplete or gapped higher-timeframe bars are excluded.
- Costs: 5 bps fee per side and 2 bps slippage per side by default. Costs are deducted on every simulated trade.
- Entry: next 5M open after the signal candle closes. Stop/target ambiguity within one 5M candle is stop-first; stop gaps fill at the worse open.
- Maximum holding time: 288 5M candles (24 hours). Trades are not truncated across train/validation/test boundaries.
- Chronology: first 60% train, next 20% validation, final 20% untouched test. Filter selection reads train only.
- A training candidate needs at least 30 trades, PF > 1.0 and positive expectancy. Independent validation and test gates each require at least 20 trades, PF >= 1.05, positive expectancy and maximum drawdown <= 20%. Failure or insufficient sample means **not eligible for paper consideration**.
- Even a passed holdout gate is only a paper candidate after manual review; it does not enable live alerts.

## Ablations — not assumed rules

EMA25/EMA50, 5M relative volume, Binance taker-buy pressure, daily candle-path direction, 30M structure alignment, and OTE proxy are separately evaluated. The 5M FVG retest also has a standalone midpoint-close-only ablation that removes only the directional-body requirement; it does not replace the strict baseline unless it independently passes both holdout gates. These filters/confirmations are not stacked into the baseline. Binance taker-buy volume is a single-venue aggressor proxy, not full order flow or resting liquidity.

## Known limitations

- OB/AOB construction is a causal OHLCV approximation. It cannot infer participant identity, institutional intent, footprint delta, or the true resting order book.
- The dealing-range and OTE levels are proxies, not a substitute for discretionary impulse-leg selection.
- Candle-level OHLC cannot reveal exact intrabar sequencing. Stop-first treatment is intentionally conservative.
- Binance spot short simulations are not ordinary spot buys; borrow/futures funding, mark-price liquidation and contract mechanics are not part of this strategy.
- Two years of 5M candles and green unit tests do not prove a persistent edge. Negative or low-sample results must remain visible.

**Research decision:** no live activation based on this report. The strategy has to demonstrate net positive validation and untouched-test results after costs, sufficient sample size and stable performance before any paper-trading decision.
