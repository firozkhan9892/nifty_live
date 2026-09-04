# Safety

## Core Principles

1. **Live trading is disabled by default**
2. **Paper-first**: all trading starts in simulation mode
3. **Fail safe, never fail open**: errors stop trading, never start it
4. **Explicit opt-in**: every safety-critical feature requires deliberate config

## Safety Checks

The following checks run at application startup:

| Check | Fail Behaviour |
|-------|----------------|
| Live trading disabled by default | Refuse to start if `enable_live_trading` not explicitly true |
| Required env vars present | Refuse to start in production if broker credentials missing |
| Broker config valid | Refuse to start if broker=angel_one but api_key empty |
| Telegram config | Warn if enabled but token/chat_id missing (feature degraded) |
| Audit log path writable | Refuse to start if audit log directory not writable |
| Config consistency | Refuse to start if risk limits are zero, dates inverted, etc. |

## Runtime Safeguards

- Kill switch automatically halts trading on max drawdown/daily loss
- Risk engine evaluates every signal pre-trade
- No order is submitted without risk approval
- Audit log records every decision for post-hoc analysis

## Development vs Production

| Aspect | Development | Production |
|--------|-------------|------------|
| Live orders | Forbidden | Explicit opt-in |
| Config validation | Basic | Full safety checks |
| Log level | DEBUG | INFO |
| Broker | paper | angel_one (or configured) |
| Telegram | Optional | Recommended |
