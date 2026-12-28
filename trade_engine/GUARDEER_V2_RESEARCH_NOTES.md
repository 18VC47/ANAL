# Guardeer Lectures 1–11: V2 research specification

**Status:** isolated research implementation; not production/live logic.  
**Purpose:** make the rules causal and testable, not to assert that a discretionary lecture can be perfectly automated.

## Source fidelity and limitations

The V2 implementation is based on the supplied lecture transcript PDFs and the available source examples. Several TurboScribe transcripts explicitly end at roughly 30 minutes. The Lecture 7 transcript does not contain complete mechanics for all the named advanced blocks. Therefore V2 does **not** invent a standalone mitigation-, breaker-, rejection-, or reclaim-block entry rule. Those names are retained as concepts to revisit when the full visual/audio material can be inspected. A named label is not enough to encode a deterministic rule.

The supplied examples are mainly Bank Nifty / Nifty and XAUUSD. Applying the ideas to 24/7 BTCUSDT is a market transfer, not a claim that the speaker's market-specific timings or examples are identical for Bitcoin.

## Lecture map and implementation

| Lecture | Source concept | V2 treatment |
|---|---|---|
| 1 | Liquidity, inducement, big-player execution and HTF POI context | Confirmed liquidity pools are required context; no naked pattern entry. |
| 2 | Fractal / nested timeframe structure | Completed 4H and 1H structures are mapped causally; 30m context is measured separately. |
| 3 | BOS, CHoCH, IDM; major vs internal swings | Body-close breaks; 4H intermediate pivots distinguish protected structure from short-term continuation; 15m MSS is separately confirmed. |
| 4 | OB, FVG, orderflow | Three-unit FVG; grouped inside bars; OB must be the opposing candle group before confirmed displacement and have a relevant wick/FVG overlap. |
| 5 | External and internal liquidity | 15m swing liquidity and previous completed UTC-day high/low sweep-and-reclaim flags; pivots only usable after right-hand candle confirmation. |
| 6 | Four POIs and HTF-to-LTF entry | V2 uses a combined 4H/1H OB-or-AOB POI → first post-touch 15m MSS → first 5m FVG retest. The four Lecture 6 POIs remain distinct in the V1 comparator; V2 is not falsely described as an exact POI1–4 replay. |
| 7 | AOB, OB threshold, FVG overlap and advanced block family | AOB = opposing group without a qualifying FVG overlap; full group and 50% threshold. For normal OB with fresh FVG overlap, use the specific wick/FVG overlap. If the associated FVG is fully filled before the POI touch, use the complete block and 50% threshold. Advanced block names lacking full transcript mechanics are not used as standalone signals. |
| 8 | ITH/ITL, STH/STL, BPR, volume imbalance | 4H ITH/ITL are nested among confirmed STH/STL; BPR is overlapping opposing FVGs; volume imbalance is prior candle close-to-current open gap, not traded volume or order-book delta. |
| 9 | Bias, dealing range, monthly/weekly/daily time-price and OHLC/OLHC paths | Complete monthly/weekly/daily bars and current period opens are retained. Active 4H swing dealing range is a mechanical proxy for the speaker's discretionary dealing-range anchors. |
| 10 | Daily narrative, liquidity, imbalance/OB, MSS, OTE, Killzones/CBDR | Daily path/liquidity and HTF POI are context and target candidates. 0.618–0.79 OTE is tested only as an active-4H-range proxy. Forex-specific Killzones/Asian-range/CBDR boundaries are not hard-coded onto BTC. UTC signal-hour distribution is reported instead. |
| 11 | Fractal, Bias, Structure, Liquidity as interdependent pillars | Treated as one coherent setup sequence, not four independent indicator checkboxes. |

## V2 execution sequence

1. Use completed monthly/weekly/daily context and current period opens.
2. Map completed 4H nested structure (ITH/ITL) and active dealing range.
3. Find 4H and 1H opposing-candle groups associated with confirmed structure displacement. A 1H POI midpoint must be inside the active 4H range at first touch.
4. Wait for the first geometric touch of that POI. It is consumed at first touch even if context fails; later revisits are not fresh entries.
5. Require a same-direction liquidity sweep/reclaim near the POI touch.
6. Require the first confirmed post-touch 15m swing break (MSS); do not substitute a later swing if the first fails.
7. Require the first causal 5m FVG after MSS and take only its first valid retest/rejection. Signal is evaluated on completed bar; simulated fill is next 5m open.
8. Stop is beyond the HTF POI / MSS reference with a small ATR buffer. Target is nearest unmitigated confirmed 4H external swing or prior-day liquidity pool. Reject planned RR below 1.5.

This is a conservative, testable interpretation. It is not the only possible discretionary implementation of the lectures.

## OB / FVG lifecycle details

- Inside bars are compressed into their mother-candle range for FVG units and opposing-candle group detection.
- The normal OB zone is the intersection of the relevant opposing-candle wick and the associated FVG, not the entire candle by default.
- AOB has no qualifying FVG overlap and uses the complete opposing-candle group.
- If the associated FVG is only partially touched, it remains unmitigated. Full fill means price reaches the far boundary of the gap.
- If the associated FVG has been fully filled before the OB is retested, the complete OB group and its 50% mean threshold become the retest geometry.
- Main-threshold/body-close failure invalidates the candidate. A first touch that fails another required context condition still consumes the POI.
- Volume imbalance and BPR are recorded as confluence/context, never independent entries.

## EMA and volume experiments requested by user

These are explicitly labelled **research extensions**, not rules attributed to the lecturer.

- EMA 25/50 stack on completed 1H, completed 4H, and price-vs-EMA alignment are tested as separate filters.
- 5m relative volume compares the FVG displacement candle's base-asset volume with the mean of the preceding 20 completed 5m bars. Thresholds 1.0x, 1.2x, 1.5x and 2.0x are tested separately.
- A 30m structure-alignment ablation measures the intermediate fractal layer.
- Combined EMA + RVOL + daily/time-price filter is also measured. No filter is assumed to improve returns.

## Validation controls

- Binance public BTCUSDT spot OHLCV, 5m base bars, 730-day request; aggregate only complete 15m/30m/1h/4h/1d bars, then complete UTC weeks/months.
- Chronological 60/20/20 train / validation / test. No random shuffle.
- Filter variants are predeclared. One may be selected only on training if it has at least 30 trades, profit factor > 1 and positive expectancy. If none pass, report **NO TRAIN EDGE**; do not pick the best validation/test line.
- Baseline target multiple is fixed at 1.5R; no test-segment optimisation.
- Default simulated cost: 5 bps fee + 2 bps slippage per side; test fee sensitivity at 2/5/10 bps per side.
- Completed-bar signal, next-bar-open fill; stop-first if stop and target both occur in one OHLC bar; gap-through stop receives the worse opening price.
- One position at a time, max holding 288 5m bars (24 hours), no trade crosses a segment boundary.
- INR reports show additive fixed ₹1,000 and ₹10,000 position notional P&L, costs, plus a separate fully-deployed unlevered ₹1,000 compounding illustration. Position notional is not capital at risk. Also show theoretical ₹100 stop-risk sizing; gap-through can exceed planned risk.
- Short entries on spot OHLCV are modelled as linear short exposure only, not directly executable spot trades; no futures funding, liquidation or borrow costs are simulated.

## What the model cannot observe

OHLCV does not reveal actual participant identity, resting limit orders, queue position, order-book depth or institutional intent. A candle-level OHLC simulation cannot determine intrabar event ordering beyond the conservative stop-first rule. It cannot reproduce the lecturer's discretionary choice of swing anchors perfectly.

A 2025 cross-exchange crypto intraday study reported broad activity/volume and volatility peaks around 16:00–17:00 UTC, but this does not establish directional edge or convert Forex Killzones into BTC rules. The workflow therefore reports UTC-hour buckets rather than forcing FX session boundaries onto a 24/7 market. See: *The crypto world trades at tea time: intraday evidence from centralized exchanges across the globe* (2025).

**Interpretation rule:** successful CI means code and data pipeline ran. It does not mean the strategy is profitable. A profitable-looking test-only variant is not a valid discovery.