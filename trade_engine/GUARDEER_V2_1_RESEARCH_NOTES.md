# Guardeer Lectures 1–11: V2.1 research specification

**Status:** isolated research branch only. Not production/live scanner logic.  
**Base market:** Binance BTCUSDT spot klines, 5m.  
**Purpose:** test a corrected, causal transcription of the lecture concepts. This cannot guarantee profits or capture every discretionary chart decision.

## Lecture-by-lecture interpretation

| Lecture | Core teaching | Research implementation |
|---|---|---|
| 1 | Liquidity and inducement explain why structure/POI patterns matter | No naked FVG / OB touch is an entry |
| 2 | Fractal / multiple timeframe structure | Completed monthly/weekly/daily, 4H, 1H, 30m, 15m and 5m contexts; no incomplete higher-timeframe bars |
| 3 | BOS, CHoCH and IDM are different structural events | BOS needs a body close beyond the continuation swing; CHoCH needs a body close beyond protected structure; the first internal counter-swing in a leg is tagged as IDM, distinct from protected external/IT swings |
| 4 | FVG / OB only make sense inside the structure map | OB-to-FVG pairing is now restricted to the IDM-to-break leg rather than scanning arbitrary recent gaps in the trend; inside bars are compressed |
| 5 | External liquidity sweep changes the lower-timeframe sequence | PDH/PDL external raid is recorded separately from an ordinary internal/IDM sweep; ordinary HTF POI setups are no longer globally rejected just because they lack a recent generic sweep |
| 6 | POI1–4 are distinct entry models; HTF POI -> LTF confirmation | Composite HTF POI -> first 15m MSS -> first causal 5m FVG retest; first POI touch still consumes the zone |
| 7 | AOB, mitigation, breaker, rejection and reclaim are separate patterns | OB/AOB geometry is defined; separate MB/BB/RB candidate families are documented but not yet used as independent entries pending a source-faithful, independently tested state machine |
| 8 | ITH/ITL/STH/STL, BPR and fractal nesting | 4H ITH/ITL built from confirmed short-term pivots; BPR is opposing FVG overlap; volume imbalance gap is not treated as actual traded-volume delta |
| 9 | Bias includes monthly/weekly/daily time-price behaviour, OHLC/OLHC | Current period opens and completed prior-period candles retained; 4H dealing range is a mechanical proxy, not discretionary anchor reconstruction |
| 10 | Narrative, bias, killzones, Asian range, CBDR and OTE | Narrative / time-price / OTE proxies are reported separately; Forex-specific killzones and CBDR boundaries are not blindly copied to BTC |
| 11 | Fractal, Bias, Structure and Liquidity are interdependent | One combined setup context, not four unconnected checkbox signals |

## V2.1 changes against V2

1. **No universal sweep gate:** the old V2 demanded a generic sweep for every HTF POI touch. That conflated Lecture 5's external-PDH/PDL reversal sequence with other Lecture 6 POIs. V2.1 records `recent_liquidity_sweep` and tests it as a separate ablation rather than rejecting all other POIs.
2. **IDM-anchored FVG/OB pairing:** for each BOS/CHoCH displacement, `idm_fvg_windows()` finds the first confirmed internal counter-swing since the previous same-direction break. FVGs before that IDM are excluded from that event's OB/FVG pairing; if no confirmed IDM anchor exists, a recent FVG is not attached and the opposing group remains AOB.
3. **Longer retest window:** the first causal 5m FVG receives up to 72 completed 5m candles (6 hours) for its first retest, instead of only 24 bars (2 hours). A broken/failed first retest still consumes the zone.
4. **Actual Binance aggressor-volume fields:** the isolated `research_market_data.py` fetcher retains quote volume, trade count, taker-buy base volume and taker-buy quote volume. The signal CSV records taker-buy ratio and signed taker pressure as a single-venue proxy. The shared `market_data.py` used by other tooling is untouched.
5. **EMA and volume are experiments, not lecture rules:** EMA25/EMA50 on completed 1H/4H, 5m RVOL, and taker-buy pressure are evaluated as separate filters and combinations. They are not credited to the lecturer.
6. **Diagnostic counters:** V2.1 records whether a setup reached first POI touch, first 15m MSS, causal 5m FVG, first FVG retest, rejection, RR gate, and signal creation. This exposes where a zero-trade result comes from instead of silently reporting an empty strategy.

## Advanced blocks: source-faithful distinctions

The supplied Lecture 7 PDF cuts off before all advanced-block mechanics. A longer machine-generated subtitle transcript was reviewed as a secondary aid; it is not a human-verified transcript and must not override the lecture PDF/video.

- **AOB:** last opposing candle or grouped opposing candles without an associated FVG; use the complete group and the 50% mean threshold. Inside bars can be grouped with the mother candle.
- **Normal OB:** last opposing candle/group with the relevant FVG overlap; use the specific wick/FVG overlap. If the associated FVG is fully filled before the OB retest, use the complete block and its mean threshold.
- **Mitigation block:** swing failure while the broader trend continues, an opposing OB is body-closed through (therefore fails), then price retests that failed block and continues. It is not simply “the last opposing candle”.
- **Breaker block:** separate from mitigation. The lecture's bearish example takes buy-side liquidity and then sell-side liquidity before retesting the block and moving down; bullish is the opposite sequence. The order of the two raids matters.
- **Rejection block:** wick-based swing zone; its threshold/validity depends on the wick midpoint and whether later bodies close beyond it.
- **Reclaim block:** linked to the market-maker buy/sell model and a multi-leg “two-curve” path. This remains too discretionary to encode as a reliable standalone POI with the current machine-readable source.

V2.1 does not pretend that the advanced families above are already proven entry signals. Their separate detection/validation should be added only with tests that encode the full swing/raid/failure/retap sequence; a label alone is not a setup.

## Walk-forward validation

- 730 calendar days of completed Binance BTCUSDT 5m candles; aggregate complete 15m/30m/1h/4h/1d bars and completed weekly/monthly bars.
- Chronological 60/20/20 train / validation / test; no shuffle.
- Any filter may be selected only on training, with minimum 30 trades, profit factor > 1 and positive expectancy; otherwise report `NO_TRAIN_EDGE`.
- 5 bps fee + 2 bps slippage per side; test fee sensitivity at 2/5/10 bps per side.
- Completed-bar signal, next 5m open fill; stop-first on same-bar ambiguity; gap-through stop is modelled conservatively.
- Single position, 24-hour max hold; no segment-crossing trades.
- INR reports include fixed ₹1,000 and ₹10,000 position-notional views (additive), and fully deployed, unlevered ₹1,000 compounding account view. Position notional is not amount at risk.
- Short trades on spot data are linear simulations, not ordinary spot buys or fully modelled perpetuals; no funding, liquidation or borrow cost in the spot simulator.

## What this model cannot know

Binance kline taker-buy volume is venue-specific and not equivalent to cross-exchange order flow or order-book depth. OHLCV does not reveal resting liquidity or participant identity. A deterministic interpretation cannot reproduce discretionary selection of every swing, POI, narrative, or session setup. CI success means the pipeline ran; it does not mean profitability.