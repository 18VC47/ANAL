# ChartLab BTC — GitHub Actions patch

This patch adds a one-shot mode to the existing research scanner and a separate GitHub Actions workflow. It does not include or modify `index.html`, `daily_analysis.py`, or the existing daily report workflow.

## Files in this patch

- `.github/workflows/btc-trade-alerts.yml` — scheduled/manual scanner workflow.
- `trade_engine/live_scanner.py` — adds `--once` for CI while preserving continuous local mode.
- `trade_engine/README.md` — setup instructions and limitations.

See `trade_engine/README.md` for Gmail secrets and activation steps.

**Important:** GitHub's five-minute schedule is best-effort, not guaranteed continuous execution. The current strategy uses documented mechanical proxies; it does not reliably detect Advanced Order Blocks or Mitigation Blocks. The historical backtest is a coarse baseline filter, not validation of every live signal. Treat alerts as research candidates and verify them manually.
