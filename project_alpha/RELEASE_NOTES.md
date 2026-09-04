# ProjectAlpha v1.0.0 — Production Release

> First tagged production release. The working tree's GUI setup wizard, Telegram
> control bot, and package-install config-directory fix are now shipped in a release
> tag.

## Critical fixes in this release

- **Runtime execution alerts + trade analytics lost on every executed trade**
  (`alpha/runtime/runner.py`, `_execute_cycle`). An undefined `sl_val`/`target_val`/
  `target2_val` raised `NameError`, which was swallowed by the broad `except`, so
  execution alerts were never sent and trades were never recorded for analytics.
  Fixed by computing SL/Target via the existing `_compute_sl_target` helper, mirroring
  the already-correct `_send_market_update` path. *(v1.0.0-rc patch)*
- **ML pipeline swallowed training errors** (`alpha/ml/pipeline.py`, `_train`).
  The `except MLError` handler referenced an unimported name, raising `NameError`
  instead of a typed `ModelTrainingError`. Added the missing import. *(v1.0.0-rc patch)*
- **Package-data `config/*.yaml` shipped but not version-controlled** — the four
  default configs are now tracked so building from the tag yields a complete package.

## Security

- Live (real-money) trading is **disabled by default** (`execution.mode = paper`,
  `angel_one.enable_live_trading = false`). Production live trading is only
  reachable after explicit configuration and passing startup safety checks.
- Telegram is **disabled by default** in config (no notifications unless configured).
- Sensitive fields (`api_key`, `token`, `password`, `pin`, `totp`,
  `access_token`, `refresh_token`) are listed for log redaction.

## What's new

### Desktop packaging
- Setup Wizard, smart launcher, branded splash screen, and the `alpha launch` /
  `alpha setup` subcommands (`alpha gui`).
- Bundled default config (`alpha/config/*.yaml`) and branded assets (`logo.png`,
  `app.ico`) shipped as package data so `pip install` works on a clean machine.
- New `alpha-launcher` console script (`alpha.gui.launcher:main`).
- `customtkinter`, `Pillow`, and `psutil` promoted to required dependencies.
- Installed mode resolves `.env` to the per-user `%LOCALAPPDATA%\ProjectAlpha`
  location via `ALPHA_CONFIG_DIR`; source-tree mode is unchanged.

### Telegram control bot
- `alpha telegram-bot`: long-polling bot with `/start`, `/stop`, `/status`, `/next`,
  `/watchlist`, `/report`, `/help`.

### CLI
- `alpha` with subcommands: `version`, `launch`, `setup`, `config validate`,
  `health check`, `paper start|stop`, `telegram-test`, `telegram-bot`, `runtime start`,
  `perf-report`, `report generate`, `ml train`, `dashboard`, `validate`.

### Core
- Single-component bootstrap: config, logger, event bus, audit logger, market data,
  SignalService, PortfolioService, RiskEngine, ExecutionService, notifier, monitoring.
- Production safety checks: env-var validation, broker config, Telegram config,
  audit-log path, config consistency.
- Signal engine: EMA crossover, RSI mean reversion, breakout, VWAP trend, indicator
  alignment; 18+ indicators and market-structure features.
- Risk management: position limits, daily-loss, drawdown, kill switch, cooldown,
  per-trade risk, position sizing (fixed / percent-risk / atr-based).
- Portfolio & execution: multi-broker positions, P&L/MTN, order/trade lifecycle,
  simulated (paper) and Angel One (live) broker adapters.
- Backtesting engine: bar-by-bar simulation with slippage and realistic fills.
- Monitoring: `HealthStatus`, `ComponentHealth`, `SystemHealthReport`,
  `MonitoringService` with WARNING/CRITICAL alerting.
- Structured logging & append-only JSONL audit trail for every business decision.
- ML foundation: `ModelRegistry`, baseline models, evaluation metrics, walk-forward
  chronological dataset splitting.
- Validation pipeline (`alpha validate`) and Streamlit research dashboard.

## Test results

- **1263 passed**, 1 pre-existing failure
  (`tests/backtest/test_engine.py::TestBacktestEngineRun::test_run_with_multiple_instruments`)
  — backtest-engine trading logic; not caused by this release, not release-blocking.
- Telegram command handlers: 41/41 passing.
- Runtime + ML pipeline (patched paths): 39 passing.
- Fresh-venv install + `alpha version`: verified.

## Installation

```bash
pip install project_alpha-1.0.0-py3-none-any.whl
alpha version
alpha launch     # Setup Wizard GUI (requires display)
alpha setup
```

## Checksums

| Asset | SHA256 |
|---|---|
| `project_alpha-1.0.0-py3-none-any.whl` | `1735bae1d3014cab2ce39122cbfc89284c15d66ddfa5e3371ef3a8eb30280692` |
| `project_alpha-1.0.0.tar.gz` | `69345147ea66ed593af29c4a73dfb6759b4baaf33dc5a006559daba04725e6c4` |

## Full changelog

See `CHANGELOG.md` ([Unreleased] + [1.0.0] sections).
