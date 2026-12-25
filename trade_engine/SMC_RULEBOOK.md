# ChartLab SMC Research Rulebook — Guardeer Lectures 1–9

Status: v2.1 research specification for `guardeer_smc_v2_1_pd_ablation`.
Scope: Binance BTCUSDT spot OHLCV. The original research baseline uses 15-minute execution; the Strategy Validation Engine now supports 5-minute execution for LTF POI refinement. This is an explicit mechanical approximation of the supplied lecture transcripts, not a reproduction of every discretionary chart decision or a claim of profitability.

## Lecture-to-rule mapping

### Lecture 1 — SMC foundation and liquidity
- Treat highs/lows, equal highs/lows and common pattern levels as potential liquidity pools, not automatic entries.
- Map higher-timeframe POIs and liquidity before selecting an execution.
- OHLCV only provides price-based liquidity proxies; it cannot reveal the full order book or participant identity.

### Lecture 2 — Fractal
- Analyse higher timeframe before lower timeframe.
- A lower-timeframe move can be a pullback inside a higher-timeframe trend.
- V2 uses completed Monthly/Weekly/Daily context, 4H structure and 15M execution. It does not yet test 1M/5M entry refinement.

### Lecture 3 — Structure mapping
- Three-candle swing: middle candle is a local high/low relative to neighbouring candles.
- A pivot is available only after its right-hand confirmation candle closes.
- BOS continuation uses the latest confirmed short-term swing in the active direction and requires a body close beyond it; wick-only penetration is a sweep, not BOS.
- CHoCH requires a body close through the protected intermediate swing: ITL for a bullish structure or ITH for a bearish structure. Breaking a minor STH/STL while the protected ITH/ITL remains intact is not a CHoCH.
- First qualifying counter-swing after a confirmed break is recorded as an IDM candidate.
- Keep internal swings separate from intermediate/external structure; a neutral structure does not authorize a directional setup.
- STH/STL are short-term pivots; ITH/ITL are nested pivots among confirmed short-term swings.
- Bullish conditions use the relevant ITL as the protected reference; bearish conditions use the relevant ITH.

### Lecture 4 — FVG, OB and Order Flow
- Bullish FVG: third candle low is above first candle high.
- Bearish FVG: third candle high is below first candle low.
- Inside-bar candles are grouped with their mother candle for the three-unit FVG count.
- Normal OB candidate: last relevant opposing candle/group before a displacement/structure event, with FVG confluence.
- Advanced OB (AOB) candidate may remain valid without FVG confluence.
- FVG/OB overlap and BPR are confluence evidence, not standalone trade instructions.
- The transcript's Order Flow terminology is treated as price-structure context, not footprint delta or order-book imbalance.

### Lecture 5 — External and Internal Liquidity
- External pools include PDH/PDL, significant swing highs/lows, and EQH/EQL formed by at least two confirmed near-equal swings.
- Internal pools include smaller swings within larger structure.
- Sweep candidate requires wick-through and close back across a level already known at that time; an EQH/EQL pool is unavailable until both component pivots are confirmed.
- A sweep is interpreted with higher-timeframe direction; it does not automatically reverse the trend.
- After an external PDH/PDL/EQH/EQL sweep, Lecture 5 treats the first confirmed post-sweep LTF swing break as a reversal CHoCH candidate. This is a separate exception to ordinary IDM labelling.

### Lecture 6 — Four POI modules
- POI 1 — IDM Sweep: confirmed IDM swing is wicked through and candle body closes back across it (IFSC-style reclaim); execution is next 15M open.
- POI 2 — First fresh OB beyond IDM: IDM is invalidated by body close; identify the first OB/AOB beyond that level that is known by the invalidation close (or the first later-created block if none exists), provided it has not already been touched/invalidated; wait for its first post-invalidation retest.
- POI 3 — Last OB before CHoCH: use the last relevant opposing-candle OB/AOB associated with the structure-changing CHoCH; wait for its retest.
- POI 4 — BOS/CHoCH Sweep: wick sweep and reclaim of a swing level previously used by a BOS/CHoCH event.
- POI 5 — External Sweep MSS: after PDH/PDL/EQH/EQL liquidity is swept in the HTF bias direction, break the first confirmed post-sweep LTF swing, then wait for a causal OB/AOB or OB/FVG POI retest.
- Modules are tested independently. The portfolio comparator resolves same-candle signals by a fixed, documented priority.
- Speaker-provided percentages/probabilities are not encoded as assumed win rates.

### Lecture 7 — Advanced block types
- Advanced OB: opposing candle/group without requiring an FVG.
- Mitigation: failed-swing continuation candidate with a later block retest.
- Breaker: original block fails by body close; v2 requires the lecture's two-sided liquidity sequence before the opposite-side retest (bullish: SSL then BSL; bearish: BSL then SSL).
- Rejection: wick-based POI; 15M detector requires repeated wick pivots clustered in a similar price area and uses the combined wick-zone midpoint.
- Reclaim: v2 research candidate requires a completed Daily sweep/reclaim, subsequent same-direction LTF CHoCH, and left-side OB candidate.
- Advanced block detectors are independent research modules, but Mitigation/Reclaim remain mechanical approximations requiring additional visual verification.

### Lecture 8 — Swing hierarchy and confluence
- STH/STL are confirmed three-candle short-term pivots.
- ITH/ITL are nested pivots among three confirmed STH/STL sequences.
- Protected swing references are ITL in bullish structure and ITH in bearish structure.
- BPR is an overlapping price zone between opposing FVGs.
- Double/triple PDA confluence and Last Line of Defence are recorded as contextual concepts; they are not independent v2 entry modules.

### Lecture 9 — Bias
- Bias combines Time & Price Theory, Daily Bias and Dealing Range.
- Monthly = macro, Weekly = intermediate and Daily = short-term institutional context.
- OHLC (high before low) is treated as bearish price-path evidence; OLHC (low before high) as bullish price-path evidence.
- Daily bias also considers previous-day high/low sweep and reclaim.
- Dealing range uses a rolling 20-completed-day high/low proxy with EQ/0.5, Premium and Discount.
- HTF bias and compatible 4H structure are required for both variants. Premium/Discount is reported as an ablation: raw signals are not hard-gated by PD location; a separate strict subset requires Discount for longs and Premium for shorts.
- Candle-path examples are hypotheses, not deterministic laws.

## Mechanical v2 execution rules

1. Base data is Binance BTCUSDT 15M spot OHLCV. UTC boundaries are used: 4H, Daily, Monday-start Weekly and calendar Monthly. Only completed HTF bars are exposed to the execution context.
2. Bias score is 2×Monthly direction + 2×Weekly direction + Daily direction. Score >=2 is bullish, <=-2 bearish, otherwise neutral. This weighting is an engineering proxy, not a formula explicitly supplied by Guardeer.
3. Daily dealing range is the high/low of the latest 20 completed Daily candles. This is a transparent rolling proxy, not a claim to reproduce every liquidity-anchored dealing range example.
4. POI retest uses the first fresh touch of the block range followed by a directional close beyond its midpoint. A prior touch or close through the far edge consumes/invalidates the block; a later revisit is not treated as a fresh retest. Because rejection is only known at candle close, entry is at the next execution-bar open; no retrospective midpoint fill is credited. IDM and BOS/CHoCH sweep entries also execute at the next execution-bar open. The 5M validation runner scales time windows in hours rather than reusing 15M candle counts.
5. Stops are beyond the full block or sweep extreme plus 0.10×ATR(14). Targets use the nearest known forward liquidity/range boundary. Minimum planned R:R is 1.5, and actual R:R is rechecked using the next-bar open; gaps that destroy the required R:R are rejected.
6. Same-candle stop/target ambiguity resolves stop-first. Stop gaps fill at the worse opening price. Maximum holding period is 96 15M bars.
7. Fees and slippage are deducted from every simulated trade. High cost relative to stop-risk is a diagnostic, not a blanket filter. Fee sensitivity is reported at 2/5/10 bps per side with configured slippage held constant. Fixed ₹10,000 notional P&L is additive across trades, not compounded; profit factor is undefined (null) when there are no losing trades.
8. Each module gets independent Research/Validation/Test metrics. A deterministic one-position portfolio comparator resolves same-candle signal collisions by fixed priority. Chronological 60/20/20 segments are diagnostics, not proof of edge.
9. No parameters are optimised against the final test segment.

## V2 module IDs
- `POI1_IDM_SWEEP`, `POI2_FIRST_OB_BEYOND_IDM`, `POI3_LAST_OB_BEFORE_CHOCH`, `POI4_BOS_CHOCH_SWEEP`, `POI5_EXTERNAL_SWEEP_MSS_RETEST`
- `ADV_AOB_RETEST`, `ADV_MITIGATION_RETEST`, `ADV_BREAKER_RETEST`, `ADV_REJECTION_RETEST`, `ADV_RECLAIM_RETEST`
- Each module reports raw and `pd_aligned` signals/trades separately; the portfolio also reports raw and PD-filtered results.

## Known gaps before live alert activation
- Validate exact IDM selection, OB grouping and all five POI boundaries against complete visual lecture examples.
- The external-sweep first-swing CHoCH is a deterministic approximation; verify the exact swing anchor against the lecture chart examples.
- Verify exact Mitigation and Reclaim candle-selection rules from complete video examples.
- Verify the exact liquidity-event anchors for Dealing Range and Last Line of Defence.
- Compare 5M lower-timeframe POI refinement with the original 15M baseline. 1M entry refinement remains untested.
- Validate UTC versus IST/custom daily candle boundaries as a sensitivity study.
- Extend walk-forward windows and validate realistic execution/cost assumptions. The Strategy Validation Engine now tunes RR thresholds on train data only and reports untouched validation/test segments.
- Delta perpetuals require a separate data/execution model including funding, mark price, leverage, contract sizing and liquidation. Spot results are not Delta futures validation.

## Research-only safety policy
This engine does not place orders and does not send emails. Do not enable live alerts from v2 research results alone. If trade count is low, net expectancy is negative, or walk-forward results are unstable, report failed/insufficient evidence rather than tuning until profitable.
