# Project Alpha — User Guide

Version 1.0.0 · Python 3.10+ · Windows / macOS / Linux

This guide walks a new user through **installing**, **configuring**, and
**using** Project Alpha day-to-day — from first launch through running the
Telegram control bot and troubleshooting common issues.

---

## Table of Contents

1. [Before You Begin](#before-you-begin)
2. [Installation](#installation)
3. [First Launch — The Setup Wizard](#first-launch--the-setup-wizard)
4. [Re-Configuring Credentials](#re-configuring-credentials)
5. [Validating Your Setup](#validating-your-setup)
6. [Paper Trading (No Risk)](#paper-trading-no-risk)
7. [Running the Production Runtime](#running-the-production-runtime)
8. [The Telegram Control Bot](#the-telegram-control-bot)
9. [Configuration Reference](#configuration-reference)
10. [Troubleshooting](#troubleshooting)

---

## Before You Begin

- An **Angel One** trading account is required for live/paper market data and
  brokerage. Create a free account at [angelone.in](https://angelone.in/) and
  obtain API credentials from the [SmartAPI console](https://smartapi.cloud/).
- A **Telegram bot** is optional but recommended for alerts and remote control.
  Create one via `@BotFather`.
- **Never share your password or TOTP secret.** Project Alpha stores them only
  locally in your `.env` file — never on a server.

## Installation

### Windows (recommended — released wheel)

```powershell
# Create an isolated virtual environment
python -m venv .venv
.\.venv\Scripts\activate

# Install from the released wheel (includes GUI assets + default config)
pip install .
```

Console commands `alpha` and `alpha-launcher` are installed on your `PATH`.

### From source (for contributors)

```bash
git clone https://github.com/project-alpha/project-alpha.git
cd project-alpha
pip install -e ".[dev]"
```

### Verifying the install

```bash
alpha version
alpha config validate
```

## First Launch — The Setup Wizard

`alpha launch` (or double-click `alpha-launcher`) is a **smart launcher**:

- **No configuration present** → the **Setup Wizard** opens automatically.
- **Already configured** → skips the wizard, shows a splash, and launches the
  runtime.

### Wizard steps

| Step | What it does |
|------|--------------|
| 1. Welcome | Introduces the wizard. |
| 2. Telegram | Paste your Bot Token and Chat ID (you can disable this). |
| 3. Broker | Confirm Angel One as your broker. |
| 4. Angel One | Enter API key, client code, password, and TOTP secret. |
| 5. Test | Send a live test message through Telegram. |
| 6. Summary | Review everything, then **Finish** to save and launch. |

> **Tip:** The wizard pre-fills every field from your existing `.env`, so
> re-running `alpha setup` acts as a **Settings** screen — you only update
> what changed.

On **Finish**, settings are written to your `.env` file and the application
launches behind a branded splash screen.

```
Where does my .env get written?
  • From a source checkout → ./env (project root)
  • From an installed wheel   → %LOCALAPPDATA%\ProjectAlpha\.env

Override either with the ALPHA_CONFIG_DIR environment variable.
```

## Re-configuring Credentials

```bash
alpha setup      # or right-click → "Reconfigure" in a future shortcut
```

This forces the wizard open regardless of current configuration.

## Validating Your Setup

```bash
alpha config validate
```

This runs the startup **safety checks**:

- Live trading must be explicitly enabled to place real orders.
- Telegram, if enabled, must have a token and chat ID.
- Angel One broker config must be present for live/paper modes.
- Audit-log directory must be writable.
- Config consistency (modes, symbols, timeframes).

Expected output (healthy machine):

```
Configuration valid
  Mode: development
  Broker: paper
  Notifications: enabled
```

If a check fails, the command prints the problem and exits non-zero — fix the
hint and re-run.

## Paper Trading (No Risk)

Paper mode evaluates live market data with a **simulated broker** (`PaperBrokerAdapter`). No real orders are placed.

```bash
# A single market snapshot + signal evaluation for all symbols:
alpha paper start
```

> `alpha paper stop` is reserved for a future continuous-loop mode. To stop a
> continuous paper/live run, use `Ctrl+C` on the runtime process and confirm the
> "Bot stopped." / "Trading loop stopped." message in Telegram.

### Continuous paper/live run

```bash
alpha runtime start --mode paper --interval 60 --symbols NIFTY,BANKNIFTY
```

- `--mode` accepts `development`, `backtest`, `paper`, or `production`.
- `--interval` is in seconds (15, 30, 60, or 300).
- The runtime only trades during market hours (NSE) and shuts down
  automatically after the market closes when `runtime.auto_shutdown` is set.

## Running the Production Runtime

> ⚠️ **Production mode can place REAL ORDERS.** Enable `enable_live_trading =
> true` only when you understand the risk. See [docs/SAFETY.md](docs/SAFETY.md).

```bash
alpha runtime start --mode production --interval 60
```

Or use the GUI launcher on an already-configured machine:

```bash
alpha launch
```

### Graceful shutdown

Press `Ctrl+C`, or send `/stop` from Telegram. The runtime:

1. Cancels the current cycle,
2. Flushes the audit log, and
3. Sends a final "Bot stopped." notification (if Telegram is enabled).

## The Telegram Control Bot

Start the bot in its own process (long-polling):

```bash
alpha telegram-bot
```

### Commands

| Command | Description |
|---------|-------------|
| `/start` | Begin the trading/signaling cycle. |
| `/stop` | Stop the running cycle. |
| `/status` | Runtime status, broker, Telegram, market, watchlist, system health (CPU/RAM, uptime). |
| `/next` | Run one market scan now and send a snapshot per symbol. |
| `/watchlist` | Current tracked symbols with signals, confidence, and market score. |
| `/report` | Last 30 days of performance (trades, win rate, P&L, profit factor, Sharpe). |
| `/help` | List all commands. |

> Only the configured **Chat ID** can control the bot — messages from other
> chats are ignored.

### Quick test (no bot process required)

```bash
alpha telegram-test     # prints a single test alert to your chat
```

## Configuration Reference

### Files & precedence (later wins)

1. `config/base.yaml` then `config/<mode>.yaml` (bundled with the install;
   edit copies in your project or use `ALPHA_CONFIG_DIR`).
2. Environment variables referenced as `${VAR}` inside YAML.
3. `ALPHA_*` overrides — e.g. `ALPHA_RISK__MAX_DRAWDOWN_PCT=15` overrides
   `risk.max_drawdown_pct`. Double underscore = nesting. Only overrides keys
   already present in the merged config.
4. CLI / global `--mode`.

### Core sections (see `config/base.yaml`)

- `system` — name, version, mode.
- `execution` — broker (`paper`/`simulator`/`live` mappings), mode, order type.
- `angel_one` — API key, client code, password, TOTP, exchange,
  `enable_live_trading`, `symbol_mapping_csv`.
- `notifications.telegram` — `enabled`, `bot_token`, `chat_id`, alert flags,
  `daily_summary_enabled`.
- `signals` — `min_confidence` and per-strategy toggles (all **enabled** by
  default).
- `signal_quality` — SL/Target ATR multiplier and risk:reward.
- `risk` — limits, max drawdown, kill switch, position sizing.
- `runtime` — `enabled`, `interval_seconds`, `symbols`, `auto_shutdown`,
  `send_daily_summary`.

### Common env vars

| Variable | Purpose |
|----------|---------|
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID` | Telegram notification bot. |
| `ANGEL_ONE_API_KEY`, `ANGEL_ONE_CLIENT_ID`, `ANGEL_ONE_PASSWORD`, `ANGEL_ONE_TOTP_SECRET` | Broker credentials. |
| `ALPHA_MODE` | Force a mode (`development`/`paper`/`backtest`/`production`). |
| `ALPHA_CONFIG_DIR` | Override the config/`.env` location. |

## Troubleshooting

**"Configuration error: … Safety checks failed" (`alpha config validate` exits 1)**
- Telegram is enabled but `TELEGRAM_BOT_TOKEN` is missing or empty → set it in
  `.env`, or disable Telegram.
- Angel One fields are empty in a mode that needs them → fill them or switch to
  `paper`/`development` mode.
- Audit-log path not writable → ensure `logs/` exists and is writable (or
  change `logging.file_path`).

**Wizard cannot send the Telegram test message**
- Confirm the token format `123456:ABC-...`.
- Confirm the chat ID is correct (use `@userinfobot`).
- Your device may block popups/network at corporate firewalls; retry on a
  different network.

**`alpha launch` opens a terminal but nothing else (headless server / WSL)**
- The desktop GUI requires a graphical session. On a headless machine use
  `alpha setup` only if a display is forwarded, or edit `.env` directly.

**Market snapshot shows "Market data not available"**
- `alpha paper start` needs 5-minute NSE candles under `data/raw/`. The
  bundled CLI snapshot is a quick preview; for full data, configure the
  market data source in `config/base.yaml` under `data.nse`.

**Forgotten `.env` location**
```powershell
# Dev/source install
alpha config validate    # prints which config is loaded

# Installed: check %LOCALAPPDATA%\ProjectAlpha\.env
Get-ChildItem $env:LOCALAPPDATA\ProjectAlpha
```

**Still stuck?** Open a bug — see [SUPPORT.md](SUPPORT.md).
