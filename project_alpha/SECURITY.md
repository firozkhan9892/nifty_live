# Security Policy

## Supported Versions

| Version | Supported |
|---------|-----------|
| 1.0.x   | Yes       |
| < 1.0   | No        |

## Reporting a Vulnerability

Project Alpha is a quantitative trading research platform. Security is taken seriously
because financial systems and API credentials are involved.

**Do not open public issues for security vulnerabilities.**

Instead, report via email or a private vulnerability reporting mechanism if available.

### What to include

- Description of the vulnerability
- Steps to reproduce
- Potential impact
- Suggested fix (if known)

### What happens next

1. We will acknowledge receipt within 48 hours.
2. We will investigate and provide a timeline for a fix.
3. A fix will be released and announced in the changelog.
4. You will be credited (if desired) once the fix is public.

## Security Guidelines for Users

- **Never commit `.env` files** — they contain broker API keys and Telegram tokens.
- **Never hardcode secrets** — use environment variables or `.env` files.
- **Live trading requires explicit opt-in** — verify `enable_live_trading: true` is intentional.
- **Paper mode** before live — always validate strategies in paper or backtest first.
- **Kill switch** — configure risk limits to automatically halt trading on adverse conditions.
- **Audit logs** — monitor `logs/audit/` for unexpected activity.

## Known Security Features

- Live trading disabled by default
- Production safety checks run at startup
- Bot tokens are redacted in logs
- No order is placed without risk approval
- Audit log is append-only and immutable by the application
- Environment variables for all secrets
- Config validation via Pydantic v2

For more details, see [docs/SAFETY.md](docs/SAFETY.md).
