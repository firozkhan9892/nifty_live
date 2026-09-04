# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- **Desktop packaging** (`alpha gui`): the Setup Wizard, smart launcher, branded
  splash screen, and `alpha launch`/`alpha setup` subcommands. *(not yet
  present in a tagged release — ships with the working tree)*
  - Bundled default config (`alpha/config/*.yaml`) and branded assets
    (`logo.png`, `app.ico`) shipped as package data so a `pip install .` works
    on a clean machine.
  - New `alpha-launcher` console script (`alpha.gui.launcher:main`).
  - `customtkinter`, `Pillow`, and `psutil` promoted to required dependencies.
  - Installed mode resolves `.env` to the per-user `%LOCALAPPDATA%\ProjectAlpha`
    location via `ALPHA_CONFIG_DIR`; source-tree mode is unchanged.
- **Telegram control bot** (`alpha telegram-bot`): long-polling bot with
  `/start`, `/stop`, `/status`, `/next`, `/watchlist`, `/report`, `/help`.
- **Release readiness audit** (`docs/RELEASE_READINESS_AUDIT.md`): Sprint 4
  severity-grouped release-readiness findings.

### Fixed

- Configuration loader no longer resolves the `.env` or config dir into
  read-only package directories when running from an installed wheel.

## [1.0.0] — 2026-06-30

### Security

- Live (real-money) trading is **disabled by default** (`execution.mode = paper`,
  `angel_one.enable_live_trading = false`). Production live trading is only
  reachable after explicit configuration and passing startup safety checks.
- Telegram is **disabled by default** in config (no notifications unless
  configured).
- Sensitive fields (`api_key`, `token`, `password`, `pin`, `totp`,
  `access_token`, `refresh_token`) are listed for log redaction.

### Added

- **CLI application** (`alpha`) with subcommands: `version`, `launch`, `setup`,
  `config validate`, `health check`, `backtest run`, `paper start|stop`,
  `telegram-test`, `telegram-bot`, `runtime start`, `perf-report`,
  `report generate`, `ml train`, `dashboard`, `validate`.
- **Application bootstrap** — single component graph: config, logger, event bus,
  audit logger, market data, SignalService, PortfolioService, RiskEngine,
  ExecutionService, notifier, monitoring.
- **Production safety checks** — env var validation, broker config, Telegram
  config, audit-log path, config consistency.
- **Signal engine** — EMA crossover, RSI mean reversion, breakout, VWAP trend,
  indicator alignment; 18+ technical indicators and market-structure features.
- **Feature Engineering** — `FeatureCalculator` ABC, price/return/indicator
  features, `FeaturePipeline`, `FeatureStorage`.
- **Risk Management** — position limits, daily-loss, drawdown, kill switch,
  cooldown, per-trade risk, position sizing (fixed/percent-risk/atr-based).
- **Portfolio & Execution** — multi-broker positions, P&L/MTM, order/trade
  lifecycle, simulated (paper) and Angel One (live) broker adapters.
- **Backtesting engine** — bar-by-bar simulation with slippage and realistic
  fills; metrics and tearsheet reporting.
- **Monitoring** — `HealthStatus`, `ComponentHealth`, `SystemHealthReport`,
  `MonitoringService` with WARNING/CRITICAL alerting.
- **Notifications** — `TelegramNotifier` with message formatting for
  SignalEvent, RiskDecisionEvent, ExecutionEvent, summaries, errors; plus a
  Telegram bot for remote control.
- **Structured logging & audit trail** — JSON logging and append-only JSONL
  audit records for every business decision.
- **Machine Learning foundation** — `ModelRegistry`, baseline models,
  evaluation metrics, walk-forward/chronological dataset splitting.
- **Validation pipeline** — `alpha validate` for threshold sweeps over
  configurable year ranges with Markdown/HTML export.
- **Dashboard** — Streamlit research dashboard (`alpha dashboard`).
- **Packaging** — `pyproject.toml` with `src` layout, `alpha` entry point,
  project metadata, README, docs, LICENSE, CHANGELOG.
- **Documentation** — `ARCHITECTURE.md`, `CONFIGURATION.md`, `OPERATIONS.md`,
  `RISK.md`, `SAFETY.md`, `BACKTESTING.md`, `PROJECT_SUMMARY.md`,
  `CODE_OF_CONDUCT.md`, `CONTRIBUTING.md`, `SECURITY.md`.
- **Test suite** — 1263 tests across CLI, bootstrap, safety, config, risk,
  execution, portfolio, backtest, signals, and notifications.

### Fixed

- Bootstrap wiring: `RiskEngine`, `ExecutionService`, and `PortfolioService` now
  receive the correct constructor arguments (were silently returning `None` due
  to a `TypeError` caught by a bare `except`).
- Bootstrap wiring: `PortfolioService` now receives its `audit_logger` and
  `config` arguments.
- CLI `main()` now invokes `run_safety_checks()` on every config-using command
  (the safety-check call was previously dead code).
- CI: `mypy` type checking is now enforced (removed `|| true` suppressor); 46
  type errors across 9 files resolved.
- CI: `mypy` config uses explicit pragmatic flags with per-module overrides for
  optional integrations (replaced `strict = true`).
- `AuditLogger`: the file handle is now kept open across writes (previously
  open/close/fsync per call) with date-rollover handling.
- `RiskEngine`: the rule-evaluation loop now isolates per-rule exceptions (one
  failing rule no longer crashes the whole evaluation).
- `ExecutionService`: fire-and-forget tasks now log their exceptions via a
  done-callback; an event-bus publish failure no longer blocks the audit trail.
- `OrderRequest.validate()` renamed to `validate_request()` to avoid shadowing
  Pydantic v2's `BaseModel.validate()`.
- Backtest engine: enum comparison fixed to use `OrderStatus` consistently.
- `portfolio/service.py`: removed an unused `was_open` local variable.
- `paper_broker.py`: fixed a forward reference to the inner class `_OrderRecord`.
- CLI `backtest` and `paper` subcommands clarified as "planned for v1.1" with
  Python-API guidance.
- Added `src/alpha/__main__.py` for `python -m alpha` support.
- Removed ~76 unused imports project-wide (ruff `F401`).
- Bumped the Python target from 3.12 to **3.10** to match the runtime
  requirement.

## [0.1.0] — 2026-06-15

Initial internal foundations: broker adapters, base types, config, logging,
error handling, strategy engine, data layer, execution & accounting,
backtesting, live trading system, ML and feature-engineering scaffolding,
portfolio & deployment templates.

---

## How to classify a change

| Type | When to use |
|------|-------------|
| **Security** | Mitigations or fixes that affect safety defaults, credentials, or live-trading gates. |
| **Added** | New features, CLI subcommands, config sections, public API, or docs. |
| **Changed** | Changes to existing functionality that is neither a fix nor a security change. |
| **Fixed** | Bug fixes to existing features. |
| **Removed** | Anything removed or no longer supported. |
| **Deprecated** | Soon-to-be-removed features. |
