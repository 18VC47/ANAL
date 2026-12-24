# ChartLab BTC Research Alerts

This add-on leaves `index.html`, `daily_analysis.py`, and `.github/workflows/daily-btc-report.yml` unchanged.

## Alert types
- `TRADE`: only when completed-candle confirmation, a structural stop/target, minimum 1:2 RR, and the historical baseline gate all pass.
- `WATCHLIST / WAIT`: conditional POI, trigger, invalidation and context. It is not an entry instruction and does not include a fabricated SL/TP.

The scanner sends at most one alert per workflow run and shares the existing maximum-four-per-IST-day cap and deduplication journal. It does not guarantee 3–4 alerts daily; no valid candidate means no email.

## Analysis heuristics
The scanner checks multi-timeframe EMA trend, swing structure/BOS candidates, liquidity sweeps, equal highs/lows, FVGs, displacement order-block proxies, breaker-block proxies, Fibonacci premium/discount, Doji, hammer/shooting-star and engulfing candle shapes. These are objective OHLCV approximations, not authoritative ICT interpretation. Advanced Order Blocks and Mitigation Blocks are not fully or reliably identified by this implementation.

## Important limitations
- The historical baseline remains a 15m EMA pullback backtest; it is not validation of the live ICT/SMC setup logic. A weak baseline pauses confirmed trade emails, but watchlist emails may still be sent.
- This patch does not add a validated walk-forward backtest of each new heuristic. Paper-test and independently review every candidate.
- GitHub Actions scheduled execution is best-effort and may be delayed or skipped; it is not a guaranteed five-minute daemon.
- No exchange orders are placed. Historical outcomes do not guarantee future performance.
