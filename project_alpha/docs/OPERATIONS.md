# Operations

## Modes

| Mode | Description | Live Orders |
|------|-------------|-------------|
| `development` | Full debug logging, all features | No |
| `backtest` | Historical simulation | No |
| `paper` | Simulated trading with market data | No |
| `production` | Live trading (requires explicit enable) | Yes |

## Starting Paper Trading

```bash
alpha paper start
```

This wires all components in paper mode. No real orders are placed.

## Health Checks

```bash
alpha health check
```

Checks:
- Event bus subscriber count
- Broker adapter connectivity
- Market data provider
- Audit logger status
- Config validity
- ML pipeline (optional)

## Logs

Structured JSON logs are written to `logs/{mode}/` by default.

## Audit Log

Business-critical events are recorded in append-only JSONL format:

- Signal generation
- Risk decisions (approved/rejected)
- Order submission, fills, rejections
- Position opens/closes
- Kill switch activations

## Monitoring

- WARNING alerts for degraded components
- CRITICAL alerts for component failures
- Telegram notifications (if configured)
- MonitoringEvent published to event bus

## Troubleshooting

| Symptom | Check |
|---------|-------|
| Config not loading | Validate YAML syntax, check env vars |
| Broker connection | Verify API key, network, rate limits |
| No market data | Check provider config, instrument symbols |
| Telegram silent | Verify bot token, chat_id, enabled flag |
