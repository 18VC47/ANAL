# Guardeer V3 — BTC strategy research plan

Status: research-only. This plan does not claim that any variant is profitable. Do not connect it to the live scanner, email alerts, or order execution.

## Objective
Test whether a strictly causal, source-faithful Guardeer/SMC setup can produce a positive, repeatable net edge on BTC. Preserve the prior V2.1 baseline unchanged and evaluate additions as ablations. Never select parameters using validation or test performance.

## Source-derived core sequence
1. Build fractal context from completed Monthly/Weekly/Daily, 4H, 1H, 30M, 15M and 5M bars. Swings only become available after right-hand confirmation.
2. Classify STH/STL and nested ITH/ITL separately per timeframe. BOS is a body close beyond the continuation swing; CHoCH is a body close beyond the protected intermediate swing.
3. Distinguish external liquidity (PDH/PDL/EQH/EQL and significant external swings) from internal liquidity and IDM. A sweep requires wick-through and close-back of a level already known at that bar.
4. Do not treat an FVG/OB touch as an entry by itself. Normal OB needs the relevant displacement/FVG relation; AOB is distinct and need not have FVG confluence. Pair FVGs only with the correct IDM-to-break leg.
5. Treat mitigation, breaker, rejection and reclaim as distinct state machines. Do not label a single opposing candle as all of these. Until the full prerequisites are verified, keep these as diagnostics rather than portfolio entries.
6. A POI is eligible only while fresh/unconsumed. The first touch/failed retest consumes it. Confirm on a completed candle and fill at the next bar open; use conservative stop-first ordering on same-bar ambiguity.
7. Keep HTF daily narrative and dealing-range Premium/Equilibrium/Discount separate. OTE must be anchored to an actual confirmed impulse leg, otherwise label a rolling-range approximation clearly.
8. Killzones/Asian range/CBDR must be independently mapped to UTC and validated for BTC; do not paste Forex times into the model.

## User-requested experimental filters (not attributed to the lectures)
- EMA25/EMA50 alignment on completed 1H and 4H bars; compare price above/below both, EMA ordering, and slope.
- 5M/15M relative volume (current closed-bar volume divided by trailing mean) with thresholds frozen from training.
- Binance taker-buy base/quote volume ratio and signed taker pressure; venue-specific proxy only, not total-market order flow.
- Compare each filter alone, then carefully specified combinations, against the unfiltered structural baseline.

## Required experiment matrix
A. Baseline: V2.1 as currently committed.
B. Structure-only: HTF fractal + bias + POI/MSS/FVG sequence.
C. Add EMA25/50 (1H, 4H separately and together).
D. Add RVOL (5M, 15M separately; thresholds e.g. 1.0/1.25/1.5/2.0 tested on training only).
E. Add taker pressure separately.
F. Add EMA + RVOL; EMA + taker; RVOL + taker; all three only if enough training observations.
G. Directional and session splits are diagnostics first; only promote a filter if train selection criteria pass and it independently holds on validation and test.
H. Compare 5M execution against 15M; do not pool samples from different timeframe strategies.
I. Run a paired opposite-direction diagnostic on the same signal timestamps, mirroring stop/target distances around the actual modeled entry. Treat it as a falsification check, not an automatic strategy flip.
J. The 5M runner must activate the Lecture 6 15M POI -> first 5M swing MSS -> 5M FVG retest path; keep the 15M baseline in its own report folder.

## Validation discipline
- At least two years of completed data where possible, with strict time-ordered 60/20/20 train/validation/test.
- Filter/threshold selection on train only, minimum 30 training trades per variant, positive expectancy and net profit factor > 1 after costs; otherwise mark NO_TRAIN_EDGE.
- No repeated test peeking. After a research iteration, freeze the candidate before opening the final test report.
- Costs: exchange fee, GST where relevant, slippage, and funding/borrow cost for derivatives. Stress cost assumptions (e.g. 2/5/10 bps per side); report all separately.
- No segment-crossing positions; same-bar ambiguity and gaps handled conservatively.
- Minimum sample counts and confidence intervals reported; low-trade variants are inconclusive, not “profitable”.
- Report trade count, win rate, net PF, expectancy, drawdown, side-wise results, month/regime results, time-in-market, turnover, and fee sensitivity.
- INR output: ₹1,000 and ₹10,000 fixed notional additive P&L plus a separate explicit-risk model (e.g. ₹100 risk/trade). Notional is not risk capital. Do not compound unless the portfolio simulator truly sizes from live equity.
- Spot short simulations are not spot-executable; assess BTCUSD perpetual separately with mark-price/liquidation/funding and actual contract specs.

## Release gate
A variant can be considered a paper-trading candidate only if:
- At least 30 training trades, 20 validation trades and 20 untouched test trades (preferably more);
- Net expectancy and PF > 1 after realistic costs in both validation and test;
- No single direction/month supplies nearly all profits;
- Drawdown, fees, slippage and funding sensitivity are acceptable;
- No material look-ahead leakage in audit;
- A paper-trading period confirms signal/fill behaviour.

A green CI run means code/tests completed; it does not imply strategy profitability. No variant in this plan may activate live alerts or order placement automatically.
