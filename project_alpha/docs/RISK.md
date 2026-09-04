# Risk Management

## Rule Engine

The risk engine evaluates every signal against configured rules before execution.

### Built-in Rules

| Rule | Description |
|------|-------------|
| MaxPositionSize | Limits position size in lots |
| MaxOpenPositions | Limits concurrent open positions |
| MaxExposure | Limits total portfolio exposure |
| MaxDailyLoss | Stops trading after daily loss threshold |
| MaxDrawdown | Stops trading after drawdown threshold |
| PerTradeRisk | Limits risk per individual trade |
| Cooldown | Enforces minimum time between trades |
| KillSwitch | Emergency stop — disables all trading |

## Kill Switch

The kill switch is a last-resort safety mechanism:

- Triggered automatically on max drawdown / max daily loss
- Can be triggered manually via `KillSwitchEvent`
- Severity levels: LOW, MEDIUM, HIGH, CRITICAL
- CRITICAL closes all positions and halts all strategies
- Requires manual reset to resume trading

## Position Sizing

| Method | Description |
|--------|-------------|
| `fixed_quantity` | Fixed number of lots per trade |
| `fixed_capital` | Fixed capital amount per trade |
| `percent_risk` | Risk % of capital per trade (default) |
| `atr_based` | ATR-volatility adjusted sizing |

## Production Safety

- Live trading requires explicit config (`enable_live_trading: true`)
- All limits are enforced pre-trade, not post-trade
- Audit log records every risk decision
- Safety checks validate config before startup
