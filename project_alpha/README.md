<div align="center">

# Project Alpha ⚡

**Quantitative Trading Research Platform for Indian Markets**

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
[![Version](https://img.shields.io/badge/version-1.0.0-orange.svg)](https://github.com/project-alpha/project-alpha/releases)
[![Code style](https://img.shields.io/badge/code%20style-ruff-purple.svg)](https://github.com/astral-sh/ruff)

</div>

> **⚠️ Safety First:** Live (real-money) trading is **disabled by default** and is never enabled accidentally. Project Alpha is designed for research, backtesting, and paper trading. Real-money trading requires explicit configuration and is only executed through the production runtime after the built-in safety checks pass. See [Safety](#safety) and [docs/SAFETY.md](docs/SAFETY.md).

---

## Table of Contents

1. [Overview](#overview)
2. [Features](#features)
3. [Screenshots](#screenshots)
4. [Installation](#installation)
5. [Quick Start](#quick-start)
6. [Configuration](#configuration)
7. [Telegram Setup](#telegram-setup)
8. [Angel One Setup](#angel-one-setup)
9. [CLI Commands](#cli-commands)
10. [Paper Trading](#paper-trading)
11. [FAQ](#faq)
12. [Documentation](#documentation)
13. [Testing](#testing)
14. [Contributing](#contributing)
15. [License](#license)

---

## Overview

Project Alpha is a research-first quantitative trading platform for the Indian
markets. It provides a complete, type-safe stack for developing, testing, and
evaluating algorithmic trading strategies — from feature engineering and signal
generation through risk management and execution — without risking capital
until you explicitly switch to live trading.

It ships with two interfaces:

- A **CLI** (`alpha`) for headless operation, automation, and servers.
- A **desktop GUI** (Setup Wizard + branded splash) for first-run configuration
  and launching, started via `alpha launch` / `alpha setup`.

## Features

- **Desktop Launcher** — branded Setup Wizard and splash screen with logo &
  Windows icon, first-run detection, and `--reconfigure` settings path.
- **Backtesting Engine** — bar-by-bar simulation with slippage, commission, and
  realistic fill logic.
- **Paper Trading** — live market snapshots and signal evaluation with a
  simulated broker (no capital risk).
- **Signal Strategies** — EMA crossover, RSI mean reversion, breakout, VWAP
  trend, and indicator alignment.
- **Feature Engineering** — an extensible `FeatureCalculator` framework with 18
  default feature calculators (price, returns, technical indicators like RSI/EMA/
  VWAP/ATR/volume, market structure, and news sentiment) and a multi-timeframe
  alignment pipeline.
- **Machine Learning** — label generation, dataset building, baseline models,
  evaluation, and a `ModelRegistry`.
- **Risk Management** — configurable rules (position size, exposure, daily loss,
  drawdown, cooldown) and an automatic kill switch.
- **Portfolio Management** — positions, P&L tracking, MTM, and position sizing.
- **Event-Driven Architecture** — decoupled components communicate via EventBus.
- **Telegram Alerts & Control** — signal alerts, risk decisions, execution
  updates, error notifications, status, and a polling bot
  (`/start /stop /status /next /watchlist /report /help`).
- **System Monitoring** — health checks for all components, WARNING/CRITICAL
  alerting.
- **Production Runtime** — `alpha runtime start` with market-hours lifecycle,
  async scheduling, and graceful shutdown.
- **Structured Logging** — JSON logs with an append-only audit trail for every
  business decision.
- **Export & Reporting** — Markdown/HTML backtest reports, performance analytics
  with CSV/XLSX/JSON/Markdown export.

## Screenshots

> Screenshots are located in `docs/screenshots/`. Replace the placeholders below
> with real captures for the website/GitHub readme.

| Setup Wizard — Welcome | Setup Wizard — Telegram |
| --- | --- |
| ![Welcome](docs/screenshots/wizard_welcome.png) | ![Telegram](docs/screenshots/wizard_telegram.png) |

| Setup Wizard — Angel One | Splash / Loading screen |
| --- | --- |
| ![Angel One](docs/screenshots/wizard_angelone.png) | ![Splash](docs/screenshots/splash.png) |

| Telegram bot — `/status` | Telegram bot — `/report` |
| --- | --- |
| ![Status](docs/screenshots/telegram_status.png) | ![Report](docs/screenshots/telegram_report.png) |

## Installation

### Prerequisites

- **Python 3.10+** ([download](https://www.python.org/downloads/))
- **Git**

### Option A — PyPI / wheel (recommended for users)

The released wheel is a single self-contained install that includes the default
configuration and the branded GUI assets:

```bash
pip install .
```

This installs the `alpha` and `alpha-launcher` console commands. On first run,
`alpha launch` opens the Setup Wizard automatically.

### Option B — From source (for contributors)

```bash
git clone https://github.com/project-alpha/project-alpha.git
cd project-alpha

# Isolated virtual environment
python -m venv .venv
source .venv/bin/activate      # .\venv\Scripts\activate on Windows

# Install with dev extras
pip install -e ".[dev]"
```

### Optional extras

| Extra            | Install                                   | Used for                      |
|------------------|-------------------------------------------|-------------------------------|
| `ml`             | `pip install -e ".[ml]"`                  | ML training pipelines         |
| `broker`         | `pip install -e ".[broker]"`              | Angel One live broker bridge  |
| `notifications`  | `pip install -e ".[notifications]"`       | Telegram bot (long-polling)     |
| `market`         | `pip install -e ".[market]"`              | yfinance market data          |
| `news`           | `pip install -e ".[news]"`                | News headlined + sentiment    |
| `dashboard`      | `pip install -e ".[dashboard]"`           | Streamlit research dashboard  |

The GUI (`customtkinter`, `Pillow`, `psutil`) and core trading deps are part of
the default install and are required.

## Quick Start

### 1. Launch the Setup Wizard

```bash
alpha launch          # or: alpha-launcher
```

On a machine with no configuration yet, the branded **Setup Wizard** opens
automatically. Follow the steps to connect Telegram and Angel One, then click
**Finish** to save and launch.

### 2. Validate your configuration

```bash
alpha config validate
```

This runs the startup safety checks (env vars, broker config, Telegram config,
audit-log path, config consistency). It exits non-zero if anything fails.

### 3. Run a quick market snapshot (paper mode, no credentials required)

```bash
alpha paper start
```

### 4. Run the test suite

```bash
pytest
```

## Configuration

Project Alpha loads configuration in this order (later overrides earlier):

1. **`config/base.yaml`** (and an optional mode file: `development.yaml`,
   `paper.yaml`, `backtest.yaml`).
2. **Environment variables** referenced in YAML as `${VAR_NAME}`.
3. **`ALPHA_*` overrides** — e.g. `ALPHA_RISK__MAX_DRAWDOWN_PCT=15` (double
   underscore = nesting). Only overrides keys already present in the config.
4. **`--mode`** / CLI flags.

### Where configuration lives

- **Running from source (a checkout):** the project `config/` directory and
  `.env` live at the repository root.
- **Installed (`pip install .`):** the default YAML config is **bundled inside
  the package**, and `.env` is read from the per-user location
  `%LOCALAPPDATA%\ProjectAlpha\.env` on Windows (so no admin rights are needed).

You can override the config directory at any time with `ALPHA_CONFIG_DIR`.

### Environment variables (place these in `.env` or your shell)

| Variable                    | Description                              |
|-----------------------------|------------------------------------------|
| `TELEGRAM_BOT_TOKEN`        | Bot token from @BotFather                |
| `TELEGRAM_CHAT_ID`          | Recipient chat ID                        |
| `ANGEL_ONE_API_KEY`         | Angel One SmartAPI key                   |
| `ANGEL_ONE_CLIENT_ID`       | Angel One client code / user ID          |
| `ANGEL_ONE_PASSWORD`        | Angel One trading password               |
| `ANGEL_ONE_TOTP_SECRET`     | TOTP secret for 2FA (optional)           |
| `ALPHA_MODE`                | Override system mode (dev/paper/backtest/production) |

A template is shipped as `.env.example`.

## Telegram Setup

1. Open Telegram and message **@BotFather**.
2. Send `/newbot`, give it a name, and copy the **Bot Token**.
3. Message **@userinfobot** (or your own bot) and send `/getid` to obtain your
   **Chat ID**.
4. Paste both into the wizard (Telegram step) or into `.env`:

```env
TELEGRAM_BOT_TOKEN=<bot-token-from-botfather>
TELEGRAM_CHAT_ID=<your-numeric-chat-id>          # e.g. -1001234567890
```

> The token always looks like `<digits>:<letters-and-digits>` (e.g.
> `XXXXXXXXX:XXXXXXXXXXXXXXXXXXXX`). The chat ID is a number, often negative
> (e.g. `-1001234567890`).

5. Run `alpha config validate` to confirm Telegram is reachable.

## Angel One Setup

1. Log in to the [Angel One SmartAPI](https://smartapi.cloud/) developer console.
2. Create an app to obtain your **API Key**.
3. Collect your **Client Code / User ID**, **Trading Password**, and **TOTP
   Secret** (for 2FA).
4. Paste them into the wizard (Angel One step) or into `.env`:

```env
ANGEL_ONE_API_KEY=your-api-key
ANGEL_ONE_CLIENT_ID=your-client-code
ANGEL_ONE_PASSWORD=your-password
ANGEL_ONE_TOTP_SECRET=your-totp-secret
```

> **Note:** `enable_live_trading` is **false** by default. Live order placement
> only occurs in `production`/`live` mode after a deliberate configuration
> change and a passing safety check.

## CLI Commands

Global options: `--mode {development,backtest,paper,production}`, `--config`,
`-v/--verbose`.

| Command | Description |
|---------|-------------|
| `alpha version` | Show version information. |
| `alpha launch` | Smart launch: Setup Wizard on first run, runtime otherwise. |
| `alpha setup` | Open the Setup Wizard to reconfigure credentials. |
| `alpha config validate` | Run safety checks and validate configuration. |
| `alpha health check` | Run a system-wide component health check. |
| `alpha backtest run` | Run a backtest *(CLI integration is in progress — use the Python API, see below).* |
| `alpha paper start` | Take a live market snapshot + signals for all symbols and exit. |
| `alpha perf-report ...` | Performance analytics from recorded trades. |
| `alpha report generate <path>` | Generate a report from a backtest JSON result. |
| `alpha ml train ...` | Train an ML model on historical data. |
| `alpha runtime start ...` | Run the production runtime (market-hours lifecycle). |
| `alpha telegram-test` | Send a test Telegram notification. |
| `alpha telegram-bot` | Start the long-polling Telegram control bot. |
| `alpha dashboard` | Start the Streamlit research dashboard. |
| `alpha validate ...` | Run the historical validation pipeline. |

### Running a backtest (Python API)

CLI backtest execution is currently staged behind the Python API:

```python
from alpha.backtest.engine import BacktestEngine
from alpha.backtest.models import BacktestConfig

engine = BacktestEngine(config=BacktestConfig(symbols=["NIFTY"], timeframe="1d"))
result = engine.run(candles={"NIFTY": [...]})
```

## Paper Trading

- `alpha paper start` fetches the latest market data and signals for every
  configured symbol and prints (and optionally forwards to Telegram) a market
  update, then exits. It does **not** run a continuous loop.
- Continuous live/paper execution that respects market hours, scheduling, and
  graceful shutdown is provided by the production runtime (`alpha runtime start`
  or `alpha launch` on an already-configured machine).
- Paper mode uses the simulated `PaperBrokerAdapter` — no orders reach a broker.

## FAQ

**Is my capital at risk during backtesting / paper mode?**
No. Backtesting is historical simulation, and paper mode uses a simulated
broker (`PaperBrokerAdapter`) that never places real orders. Only
`production` mode can place live orders, and only after `enable_live_trading`
is set to `true`.

**Can I disable Telegram?**
Yes. Either omit the token/chat ID or set `notifications.telegram.enabled =
false` in config / `.env`. The bot degrades gracefully and never blocks startup.

**Where does my `.env` / config get written when installed?**
On Windows, `%LOCALAPPDATA%\ProjectAlpha\.env`. Override the location with
`ALPHA_CONFIG_DIR`. The bundled default YAML config is read-only.

**How many strategies run by default?**
EMA crossover, RSI mean reversion, breakout, VWAP trend, and indicator
alignment are all enabled in `base.yaml` — five strategies simultaneously.

**What markets/instruments are supported?**
NSE cash and derivatives for `NIFTY` and `BANKNIFTY` by default; the symbol
list and timeframes are configurable in `config/base.yaml`.

**Do you collect any data?**
No usage telemetry. All config, logs, and audit data stay on your machine.

## Documentation

| Document | Description |
|----------|-------------|
| [Architecture](docs/ARCHITECTURE.md) | System architecture, layers, dependency rules |
| [Configuration](docs/CONFIGURATION.md) | Config files, env vars, nesting |
| [Operations](docs/OPERATIONS.md) | Modes, startup, logs, troubleshooting |
| [User Guide](USER_GUIDE.md) | Step-by-step setup and day-to-day usage |
| [Release Checklist](RELEASE_CHECKLIST.md) | Pre-release verification checklist |
| [Release Readiness Audit](docs/RELEASE_READINESS_AUDIT.md) | Sprint 4 release-readiness findings |
| [Risk Management](docs/RISK.md) | Risk rules, kill switch, position sizing |
| [Safety](docs/SAFETY.md) | Safety checks and design principles |
| [Backtesting](docs/BACKTESTING.md) | Engine, parameters, metrics |
| [License Guide](docs/LICENSE_GUIDE.md) | MIT license, commercial use, support |
| [Support](SUPPORT.md) | Contact, bug reporting, feature requests |
| [Project Summary](docs/PROJECT_SUMMARY.md) | Full sprint history and roadmap |

## Testing

The project ships **1263 passing tests** across all modules, covering the CLI,
bootstrap wiring, safety checks, config, risk, execution, portfolio, backtest,
signals, and notifications.

```bash
# Run all tests
pytest

# With coverage
pytest --cov=alpha

# A specific module
pytest tests/cli/
pytest tests/notifications/
pytest tests/monitoring/
```

## Contributing

Contributions are welcome. Please read [CONTRIBUTING.md](CONTRIBUTING.md) and
the [code of conduct](CODE_OF_CONDUCT.md) first.

## License

Project Alpha is released under the **MIT License** — see [LICENSE](LICENSE).
The license is also summarized in [docs/LICENSE_GUIDE.md](docs/LICENSE_GUIDE.md).

---

<div align="center">
Built for the Indian quantitative trading community.
</div>
