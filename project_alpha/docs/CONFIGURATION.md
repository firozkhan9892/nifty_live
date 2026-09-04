# Configuration

Project Alpha uses YAML-based configuration with environment variable overrides.

## Config Files

| File | Purpose |
|------|---------|
| `config/base.yaml` | Shared defaults for all environments |
| `config/development.yaml` | Development overrides |
| `config/backtest.yaml` | Backtest-specific overrides |
| `config/paper.yaml` | Paper trading overrides |

## Environment Variables

Copy `.env.template` to `.env` and fill in values:

```bash
# .env
ANGEL_ONE_API_KEY=your_api_key
ANGEL_ONE_CLIENT_ID=your_client_id
ANGEL_ONE_PASSWORD=your_password
ANGEL_ONE_TOTP_SECRET=your_totp_secret
TELEGRAM_BOT_TOKEN=your_bot_token
TELEGRAM_CHAT_ID=your_chat_id
```

### Nested Config Overrides

Use `ALPHA_` prefix with `__` for nesting:

```bash
export ALPHA_MODE=production
export ALPHA_RISK__MAX_POSITION_SIZE_LOTS=50
export ALPHA_LOG__LEVEL=DEBUG
```

## Config Structure

```yaml
system:
  mode: "development"       # development | backtest | paper | production

execution:
  broker: "paper"            # paper | angel_one
  mode: "paper"              # paper | live | backtest

risk:
  max_daily_loss_pct: 3.0
  max_position_size_lots: 100
  kill_switch_enabled: true

notifications:
  telegram:
    enabled: false
    bot_token: "${TELEGRAM_BOT_TOKEN}"
    chat_id: "${TELEGRAM_CHAT_ID}"
```

## Validation

- All config is validated at load time via Pydantic v2
- Missing optional sections get safe defaults
- Invalid values raise `ConfigError` at startup
- Environment variable references `${VAR_NAME}` resolve automatically
