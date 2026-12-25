# ChartLab SMC Research Rulebook — Guardeer Lectures 1–9

Status: research specification for `guardeer_smc_v1_research`.
Scope: BTCUSDT spot OHLCV, initially 15-minute execution. This is an explicit mechanical approximation of the supplied lecture transcripts, not a claim to reproduce discretionary judgement or prove profitability.

## Lecture-to-rule mapping

### Lecture 1 — SMC foundation and liquidity
- Treat obvious highs/lows and common chart-pattern levels as possible liquidity pools, not automatic entries.
- Use higher-timeframe POIs and liquidity context before selecting an entry.
- Liquidity is a market-participation/order-availability concept; the engine can only infer price-based pools from OHLCV.

### Lecture 2 — Fractal
- Analyse higher timeframe before lower timeframe.
- A lower-timeframe trend may be only a pullback inside the higher-timeframe move.
- V1 uses completed Monthly/Weekly/Daily context and 15M execution; it does not yet provide 1M/5M entry refinement.

### Lecture 3 — Structure mapping
- Three-candle swing: middle candle is the local high/low relative to its neighbours.
- A pivot is not available until the right-hand candle has completed.
- BOS/CHoCH uses candle-body close through a previously confirmed swing; wick-only breaks are not confirmation.
- First qualifying counter-swing after a break is recorded as an IDM candidate.
- Keep internal swings separate from higher-level structure. ITH/ITL use a nested short-term swing hierarchy.
- Bullish structures use ITL as a protected reference; bearish structures use ITH.

### Lecture 4 — FVG, OB and order flow
- Bullish FVG: third candle low > first candle high.
- Bearish FVG: third candle high < first candle low.
- Middle/inside-bar handling is grouped with the mother candle for the three-unit FVG count.
- A normal OB candidate is the last relevant opposing candle before a displacement/structure event and has FVG confluence.
- An AOB candidate may be retained without FVG confluence.
- FVG alone is not an entry signal. V1 requires an OB/FVG overlap for its core entry.

### Lecture 5 — External/internal liquidity
- External price pools include PDH/PDL and significant swing highs/lows.
- Internal pools include smaller swings within the larger structure.
- A sweep candidate requires a wick through a known level and a close back through it.
- Interpret the sweep in the context of the higher-timeframe bias; do not reverse solely because a level was swept.
- V1 detects PDH/PDL and confirmed swing-pool sweeps.

### Lecture 6 — POIs
- The lecture presents four POI modules: IDM sweep; first OB beyond IDM; last OB before CHoCH; BOS/CHoCH sweep.
- HTF POI rejection should be followed by LTF structure confirmation and then an OB/FVG retest.
- The speaker's percentage/probability estimates are not encoded as win-rate assumptions.
- V1 currently implements a conservative combined sweep → CHoCH → overlapping OB/FVG retest path. It does not yet activate all four POI modules as independent strategies.

### Lecture 7 — Advanced blocks
- AOB: opposing candle/group can be considered without requiring FVG.
- Mitigation: failed-swing continuation candidate.
- Breaker: broken OB that may act as the opposite-side zone on retest; the full two-sided liquidity sequence still needs chart-example verification.
- Rejection: wick-based POI with a 50% wick reference.
- Reclaim: left-side swing OBs after HTF POI reversal/MSS; exact candle-selection logic needs further visual validation.
- V1 exposes mechanical AOB, mitigation, breaker and rejection candidates as research detectors; they are not independent live entry signals. Reclaim is not yet a fully validated detector.

### Lecture 8 — STH/STL/ITH/ITL and confluence
- STH/STL are three-candle short-term pivots.
- ITH/ITL are nested pivots among confirmed STH/STL sequences.
- Bias protection references ITL in bullish conditions and ITH in bearish conditions.
- BPR is an overlap of opposing FVG zones.
- Last Line of Defence and double/triple PDA confluence are contextual concepts; exact rules require more complete video examples.

### Lecture 9 — Bias
- Bias combines Time & Price Theory, Daily Bias and Dealing Range.
- Monthly = macro, Weekly = intermediate, Daily = short-term institutional context.
- OHLC path (high before low) is treated as bearish; OLHC path (low before high) as bullish.
- Daily bias also considers previous-day high/low sweep and reclaim.
- Dealing range uses an EQ/0.5 midpoint with Premium and Discount.
- The speaker's examples imply these patterns; they are not deterministic candle laws.

## Mechanical v1 choices (explicit assumptions)

1. Data is Binance BTCUSDT 15M spot OHLCV. Periods are UTC-aligned; Monthly uses calendar months, Weekly starts Monday 00:00 UTC.
2. Only fully completed 4H/Daily/Weekly/Monthly bars are exposed to an execution candle.
3. HTF bias is a transparent score: 2×Monthly path direction + 2×Weekly path direction + Daily direction. Score >= 2 is bullish, <= -2 bearish, otherwise neutral. This weighting is an engineering proxy, not a Guardeer formula.
4. Daily dealing range is the high/low of the latest 20 completed daily candles. This is a rolling proxy, not a claim that it exactly reproduces the lecture's liquidity-anchored dealing range.
5. Liquidity sweep = known level wicked through and candle closes back across the level.
6. Core setup requires a same-direction CHoCH after the sweep, followed by a same-direction FVG/OB price-zone overlap and a later retest candle closing through the zone midpoint in the trade direction.
7. Stop is beyond the more conservative of the retested zone and sweep extreme, plus 0.10×ATR(14). Target is the nearest known ahead-of-price liquidity/range boundary. Minimum planned and actual entry R:R is 1.5.
8. Entry is next 15M candle open. Same-bar stop/target resolves stop-first; stop gaps fill at the worse opening price. Round-trip estimated fees/slippage are deducted.
9. No parameter optimiser is used in v1. Chronological research/validation/test are diagnostics, not statistical proof.
10. The advanced block detectors return research labels only; they do not independently create trades.

## Known gaps before any live alert activation
- Validate exact IDM selection and the four POI modules against the missing/partial lecture video examples.
- Verify complete Mitigation/Breaker/Reclaim candle selection and two-sided liquidity sequence.
- Verify exact Dealing Range anchors and Last Line of Defence.
- Add finer 5M/1M entry refinement and test its incremental value.
- Validate UTC versus IST/custom daily candle boundaries as a sensitivity study.
- Expand out-of-sample and walk-forward coverage; include fees/slippage stress.
- Futures require a separate Delta data/execution model, funding and mark-price handling. Spot results must not be represented as Delta futures results.

## Safety policy
This research engine does not place orders and does not send emails. Do not enable live alerts based on this v1 report alone. A strategy with too few trades or negative/unstable out-of-sample expectancy must be reported as insufficient evidence or failed, not tuned until it looks profitable.
