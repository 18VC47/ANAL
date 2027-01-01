# Multi-Timeframe POI Reversal Research v1

Status: isolated research only. This branch does not change the production scanner, alerts, or order execution.

## Why this branch exists

The earlier baseline rejected every 1H POI whose direction did not match the current 4H trend. That removed both legitimate reversals and failed countertrend setups before their outcomes could be compared. This experiment keeps the 4H continuation path and adds a separately-labelled 1H reversal path.

## Candidate rules

### 4H continuation (existing baseline)

- Use only completed 4H structure and its active dealing range.
- Prefer 4H OB/AOB POIs; 1H OB/AOB zones are admitted only when their midpoint is inside the 4H range.
- Wait for the first POI touch, then the existing 15M MSS and 5M FVG-retest sequence.
- Keep the original stop, liquidity-target, planned-RR and walk-forward execution rules.

### 1H reversal fallback (new experimental path)

- Only 1H OB/AOB POIs may use this fallback.
- A 1H setup is considered countertrend when its direction differs from the completed 4H trend, including a neutral 4H state.
- It must have a recent 15M swing or previous-day high/low liquidity sweep in the trade direction around the first POI touch.
- The POI is evaluated against its own 1H dealing range (Discount for longs, Premium for shorts), not forced inside the 4H dealing range.
- After the touch, the entry direction must obtain a completed 15M CHoCH. A simple 15M swing break is not enough for this countertrend path.
- Entry alternatives remain separately measured: next 5M open after 15M CHoCH (direct ablation), or the existing 5M FVG first-retest confirmation path.
- The stop remains beyond the effective POI invalidation edge plus the configured ATR buffer. Targets prefer the nearest unswept 4H external swing / previous-day extreme; the direct-entry path may fall back to the nearest valid 1H external swing. Planned and actual RR must remain at least 1.5.

## Current detector scope and known gaps

- This experiment currently detects standard OB and Advanced OB (AOB) groups on 4H and 1H, including inside-bar grouping and the Lecture 7 FVG-overlap / mean-threshold distinction already implemented in the engine.
- FVG, BPR and volume-imbalance zones are currently used as confluence features. They are not all promoted to standalone tradable POIs in this experiment.
- Dedicated Breaker, Mitigation, Rejection and Reclaim block detectors are **not yet implemented**. Their separate definitions and invalidation rules must be translated from the supplied lectures before adding them; they must not be approximated by simply renaming an OB.
- The 4H continuation and 1H reversal paths are reported with separate metadata so the reversal path cannot silently contaminate the baseline.

## Validation contract

- Source: completed Binance BTCUSDT spot 5-minute candles, aggregated causally to 15M / 1H / 4H and daily context.
- Costs: 5 bps fee plus 2 bps slippage per side.
- Entries: next 5M open after a confirmed signal; conservative stop-first handling on same-candle stop/target collisions.
- Split: chronological train / validation / untouched test; variant selection is train-only.
- No strategy is labelled profitable unless the independent holdout has adequate sample size, positive expectancy after costs, PF at least 1.05 and acceptable drawdown. Thin samples remain inconclusive.
- A successful test suite confirms software behavior, not trading profitability.

## First full-run findings (2025-01-01 to 2026-12-31)

Workflow run: https://github.com/18VC47/ANAL/actions/runs/53187137833

- Dataset: 210,007 completed 5M candles.
- POI detector: 432 zones total (378 1H OB, 293 1H AOB, 54 4H OB and 41 4H AOB were reported by the engine's zone counters; note that these counters overlap zone-generation stages and are not an exclusive final-POI count).
- The strict 5M FVG-retest strategy produced only 5 signals overall. All 5 came from 1H POIs; none came from a 4H POI.
- The strict baseline had 2 train trades, 1 validation trade and 0 untouched-test trades. It cannot be evaluated as profitable.
- The separate 15M MSS-direct ablation produced 31 candidate signals: 19 train trades, 6 validation trades and 5 test trades.
- MSS-direct untouched test: 2 wins / 3 losses, 40% win rate, PF 1.0707, expectancy +0.0193R, max drawdown 3.315%, and net +₹30.57 on a fixed ₹10,000 position notional after the configured fees/slippage.
- The same MSS-direct variant was negative in train (PF 0.7523, expectancy -0.5353R, net -₹314.25 per ₹10,000 notional) and validation (PF 0.0071, expectancy -0.9786R, net -₹473.53 per ₹10,000 notional). The small positive test result is not evidence of a durable edge.
- Recent 10-day POI journal (22–31 Dec 2026 IST): 7 first-touch events, all from 1H POIs. Five failed the premium/discount context check; one short AOB was a midpoint-only FVG retest candidate, and one short AOB failed midpoint reclaim. The 27 Dec candidate showed +4.21% favourable and +1.30% adverse excursion over the observation window, but it was not a valid strict-entry trade. The 30 Dec short AOB showed only +0.06% favourable against +7.45% adverse excursion. Excursions are not trade P&L.
- Interpretation: the new reversal path is too sparse to validate, and the strict pipeline still produces no 4H-originated trade signals. Adding EMA/RVOL filters at this stage only reduces sample size further.

## Decision and next engineering priorities

**Decision: NOT PROFITABLE / NOT VALIDATED. Do not enable alerts for live execution or trade real money from this version.**

1. Audit why the 4H OB/AOB zones do not become trade signals. Build a zone-by-zone rejection report by source timeframe and replay the last 10 days as chart-linked examples.
2. Fix the POI lifecycle/entry path before adding more confluence filters. Distinguish: touch through mean, full mitigation at touch, close invalidation, no post-touch CHoCH/MSS, FVG invalidation, midpoint reclaim failure and poor RR.
3. Implement the lecture-defined Breaker / Mitigation / Rejection / Reclaim block types as separate detectors, each with unit tests and example fixtures from the supplied lecture material.
4. Re-run a larger chronological sample after the above corrections. Require a materially larger holdout (at least 30 trades, preferably 50+) and positive train, validation and test expectancy after costs; then paper-trade before any real-money decision.
