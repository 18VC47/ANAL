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

