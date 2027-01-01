# ChartLab SMC Research Rulebook — Guardeer Lectures 1–11

Status: Lecture 1–11 research specification for the research-only Guardeer-inspired engine. Earlier v2.1 POI modules remain separate baselines; the new multi-pillar context is evaluated through ablations.
Scope: Binance BTCUSDT spot OHLCV. The research runner compares separate 15-minute baseline and 5-minute execution variants over the same historical period. The 5-minute variant enables the Lecture 6 15M POI -> first 5M swing MSS -> 5M FVG retest path. This is an explicit mechanical approximation of the supplied lecture transcripts, not a reproduction of every discretionary chart decision or a claim of profitability.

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
- Daily bias also considers previous-day high/low sweep and reclaim. Daily imbalance destinations are included only until their first subsequent Daily touch; first-touch indices are precomputed to avoid repeated historical rescans.
- Dealing range uses a rolling 20-completed-day high/low proxy with EQ/0.5, Premium and Discount.
- HTF bias and compatible 4H structure are required for both variants. Premium/Discount is reported as an ablation: raw signals are not hard-gated by PD location; a separate strict subset requires Discount for longs and Premium for shorts.
- Candle-path examples are hypotheses, not deterministic laws.

### Lecture 10 — Market Narrative, Killzones, CBDR and OTE
- Maintain two separate narratives: (1) the Daily-chart story and (2) the current dealing-range location (Premium, Equilibrium or Discount).
- The Daily story asks whether liquidity was taken/reclaimed and whether an imbalance/PDA (FVG, volume imbalance, gap imbalance, OB or related block) was rebalanced. From the completed information, identify the next known liquidity or still-unmitigated PDA destination in the opposite direction.
- A reaction at a destination is not an entry by itself. Wait for rejection and a lower-timeframe structure change; the speaker also discusses MSS as an additional narrative clue.
- OTE is shown with Fibonacci retracement levels 0.618, 0.705 and 0.79; 0.5 is the dealing-range equilibrium reference. These levels require a correctly selected impulse leg. The engine's 20-completed-day dealing-range OTE band is only a proxy, not the lecture's discretionary impulse-leg OTE.
- The daily narrative is a price-action story: record the prior liquidity action and the current dealing-range location separately. Do not treat a nearby POI as the final destination automatically; the lecturer describes POIs as way-points within a larger liquidity journey.
- The lecture introduces the 3B daily-bias framework, but the available L10 PDF stops at 30 minutes and its online transcript source is an AI-generated summary with inconsistent time/acronym details. B1/B2/B3 wording and exact decision sequence therefore remain qualitative and are not hard-coded.
- Killzones, Asian range and CBDR are session-context concepts. The video examples use a New York-time chart and the lecture slide displays a 3:30–8 entry window; a secondary AI summary reports a 2–8 PM CBDR range. Because these are instrument/timezone-specific and the available sources do not reconcile the exact AM/PM/DST convention, this version does not hard-code them as BTC filters.
- Risk/funds discussion is not a signal: position sizing, stop-risk and psychology remain separate execution controls.

### Lecture 11 — Fractal Nature, Bias, Structure and Liquidity
- Treat Fractal, Bias, Market Structure and Liquidity as interdependent pillars, not four independent entry signals.
- Higher timeframes are the parent context: Weekly/Daily direction and POIs frame the journey; 4H/1H structure and lower-timeframe liquidity help form and refine the path. The transcript repeatedly warns against treating a lower-timeframe break as an automatic higher-timeframe reversal when the parent timeframe still has an uncompleted objective.
- A lower-timeframe counter-trend move can be a pullback or liquidity-building phase inside the parent direction. Record it as nested context; do not let a simple weighted vote of 1H/30M/15M overturn Weekly/Daily bias.
- A swing must stay attached to its own timeframe. Preserve separate STH/STL and ITH/ITL references on each frame. A 3-candle swing break gives a possibility of a change, not certainty without higher-timeframe support.
- Lower-timeframe liquidity can act as fuel toward a higher-timeframe POI or liquidity objective. A valid POI, higher-timeframe bias, and completed liquidity event should be assessed together; no one sweep or structure label is sufficient.
- The engine retains the weighted multi-frame score as a legacy diagnostic, but adds a separate parent-timeframe alignment ablation. It records lower-timeframe counter-trend states rather than automatically rejecting them.
- EMA25/EMA50 and volume indicators are not prescribed as mandatory entry filters in the Lecture 11 transcript. They remain separate user-requested ablation experiments, not lecture-derived rules.

## Mechanical v2 execution rules

1. Base data is Binance BTCUSDT 5M or 15M spot OHLCV. UTC boundaries are used for 15M/30M/1H/4H, Daily, Monday-start Weekly and calendar Monthly. Only completed higher-timeframe bars are exposed to the execution context.
2. The existing bias score remains 2×Monthly direction + 2×Weekly direction + Daily direction. Score >=2 is bullish, <=-2 bearish, otherwise neutral. The weighted Fractal score from completed 1D/4H/1H/30M/15M swings is retained as a diagnostic only. A separate Lecture 11 parent-context ablation requires the daily narrative and 4H structure not to conflict with the parent bias; lower-frame counter-trend conditions are labelled, not treated as parent reversals. These are engineering tests, not numerical formulas explicitly supplied by Guardeer.
3. Daily dealing range is the high/low of the latest 20 completed Daily candles. This is a transparent rolling proxy, not a claim to reproduce every liquidity-anchored dealing range example.
4. POI retest uses the first fresh touch of the block range followed by a directional close beyond its midpoint. A prior touch or close through the far edge consumes/invalidates the block; a later revisit is not treated as a fresh retest. Because rejection is only known at candle close, entry is at the next execution-bar open; no retrospective midpoint fill is credited. IDM and BOS/CHoCH sweep entries also execute at the next execution-bar open. The 5M validation runner scales time windows in hours rather than reusing 15M candle counts.
5. Stops are beyond the full block or sweep extreme plus 0.10×ATR(14). Targets use the nearest known forward liquidity/range boundary. Minimum planned R:R is 1.5, and actual R:R is rechecked using the next-bar open; gaps that destroy the required R:R are rejected.
6. Same-candle stop/target ambiguity resolves stop-first. Stop gaps fill at the worse opening price. Maximum holding period is held constant at 24 hours: 96 bars for 15M execution and 288 bars for 5M execution. Entry/IDM/retest wait windows are scaled by bar duration so the timeframe comparison does not accidentally change the clock horizon.
7. Fees and slippage are deducted from every simulated trade. High cost relative to stop-risk is a diagnostic, not a blanket filter. Fee sensitivity is reported at 2/5/10 bps per side with configured slippage held constant. Fixed ₹10,000 notional P&L is additive across trades, not compounded; profit factor is undefined (null) when there are no losing trades.
8. Each module gets independent Research/Validation/Test metrics. A deterministic one-position portfolio comparator resolves same-candle signal collisions by fixed priority. Chronological 60/20/20 segments are diagnostics, not proof of edge.
9. No parameters are optimised against the final test segment.

## Lecture 1–11 module IDs
- `POI1_IDM_SWEEP`, `POI2_FIRST_OB_BEYOND_IDM`, `POI3_LAST_OB_BEFORE_CHOCH`, `POI4_BOS_CHOCH_SWEEP`, `POI5_EXTERNAL_SWEEP_MSS_RETEST`
- `ADV_AOB_RETEST`, `ADV_MITIGATION_RETEST`, `ADV_BREAKER_RETEST`, `ADV_REJECTION_RETEST`, `ADV_RECLAIM_RETEST`
- Each POI module reports raw results and separate Lecture 1–11 ablations: Fractal-aligned, Daily-Narrative-aligned, Premium/Discount, OTE range proxy, Fractal+Narrative, Four-Pillar context and full context+PD+OTE. Ablations reuse the module's threshold selected from unfiltered training data; no Validation/Test optimisation occurs.

## Known gaps before live alert activation
- Validate exact IDM selection, OB grouping and all five POI boundaries against complete visual lecture examples.
- The external-sweep first-swing CHoCH is a deterministic approximation; verify the exact swing anchor against the lecture chart examples.
- Verify exact Mitigation and Reclaim candle-selection rules from complete video examples.
- Verify the exact liquidity-event anchors for Dealing Range and Last Line of Defence.
- The first 5M versus 15M comparison is now included in the research workflow. 1M entry refinement remains untested because no 1M source candles are used.
- Direction reversal is included only as a paired diagnostic: it retains each original signal timestamp and context while mirroring stop/target distances around the actual modeled entry. It is not eligible for promotion unless it passes separate train/validation/test and regime stability gates.
- Verify exact Killzone/Asian-range/CBDR session boundaries and timezone against the full Lecture 10 video before adding any hard session filters.
- The OTE band currently uses the 20-day dealing-range proxy; validate the correct impulse-leg anchor and OTE direction before treating it as a true entry model.
- Review the new parent-timeframe alignment ablation against the weighted-fractal diagnostic; neither numerical threshold is specified by the lecturer.
- Verify the complete Lecture 10 3B sequence and session mechanics from a faithful transcript before adding Killzone/Asian-range/CBDR filters to BTC.
- Validate UTC versus IST/custom daily candle boundaries as a sensitivity study.
- Extend walk-forward windows and validate realistic execution/cost assumptions. The Strategy Validation Engine now tunes RR thresholds on train data only and reports untouched validation/test segments.
- Delta perpetuals require a separate data/execution model including funding, mark price, leverage, contract sizing and liquidation. Spot results are not Delta futures validation.

## Research-only safety policy
This engine does not place orders and does not send emails. Do not enable live alerts from v2 research results alone. If trade count is low, net expectancy is negative, or walk-forward results are unstable, report failed/insufficient evidence rather than tuning until profitable.
