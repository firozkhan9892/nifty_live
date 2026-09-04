"""Production safety checks.

Validates environment, configuration, and system state before allowing
any trading operations. These checks run before the application starts.
"""

from __future__ import annotations

from pathlib import Path

from alpha.common.errors import ConfigError
from alpha.infrastructure.config.models import AlphaConfig


class SafetyResult:
    """Result of a safety check."""

    def __init__(self, passed: bool, message: str = "") -> None:
        self.passed = passed
        self.message = message

    def __bool__(self) -> bool:
        return self.passed


def run_safety_checks(config: AlphaConfig) -> list[SafetyResult]:
    """Run all production safety checks.

    Args:
        config: The application configuration.

    Returns:
        List of SafetyResult, one per check.

    Raises:
        ConfigError: If any check fails.
    """
    checks: list[SafetyResult] = []

    checks.append(_check_live_trading(config))
    checks.append(_check_required_env_vars(config))
    checks.append(_check_broker_config(config))
    checks.append(_check_telegram_config(config))
    checks.append(_check_audit_log_path(config))
    checks.append(_check_config_consistency(config))

    failures = [c for c in checks if not c.passed]
    if failures:
        msg = "\n".join(f"  - {f.message}" for f in failures)
        raise ConfigError(f"Safety checks failed:\n{msg}")

    return checks


def _check_live_trading(config: AlphaConfig) -> SafetyResult:
    """Live trading must be explicitly enabled."""
    if config.system.mode == "production":
        if not config.angel_one.enable_live_trading:
            return SafetyResult(
                False,
                "Live trading requires angel_one.enable_live_trading = true and mode = 'production'",
            )
    return SafetyResult(True)


def _check_required_env_vars(config: AlphaConfig) -> SafetyResult:
    """Validate that essential env vars are present when needed."""
    missing: list[str] = []
    if config.angel_one.api_key and not config.angel_one.api_key.strip():
        missing.append("ANGEL_ONE_API_KEY")
    if config.angel_one.client_code and not config.angel_one.client_code.strip():
        missing.append("ANGEL_ONE_CLIENT_ID")
    # Only check credentials in production or when broker is configured
    if config.system.mode == "production" and config.execution.broker != "paper":
        for key, var in [
            ("api_key", "ANGEL_ONE_API_KEY"),
            ("client_code", "ANGEL_ONE_CLIENT_ID"),
        ]:
            val = getattr(config.angel_one, key, "")
            if not val or not val.strip():
                missing.append(var)
    if missing:
        return SafetyResult(
            False,
            f"Missing required environment variables: {', '.join(missing)}",
        )
    return SafetyResult(True)


def _check_broker_config(config: AlphaConfig) -> SafetyResult:
    """Validate broker configuration."""
    if config.execution.mode == "live" and not config.angel_one.enable_live_trading:
        return SafetyResult(
            False,
            "Execution mode is 'live' but angel_one.enable_live_trading is false",
        )
    if config.execution.broker == "angel_one":
        if not config.angel_one.api_key:
            return SafetyResult(
                False,
                "Broker 'angel_one' configured but api_key is empty",
            )
    return SafetyResult(True)


def _check_telegram_config(config: AlphaConfig) -> SafetyResult:
    """Validate Telegram config only when enabled."""
    if config.notifications.telegram.enabled:
        if not config.notifications.telegram.bot_token:
            return SafetyResult(
                False,
                "Telegram enabled but bot_token is empty",
            )
        if not config.notifications.telegram.chat_id:
            return SafetyResult(
                False,
                "Telegram enabled but chat_id is empty",
            )
    return SafetyResult(True)


def _check_audit_log_path(config: AlphaConfig) -> SafetyResult:
    """Validate that the audit log path is writable."""
    try:
        log_path_str = config.logging.file_path
        log_path = Path(log_path_str.format(mode=config.system.mode, component="safety", date="check"))
        parent = log_path.parent
        if not parent.exists():
            parent.mkdir(parents=True, exist_ok=True)
        test_file = parent / ".safety_write_test"
        test_file.write_text("")
        test_file.unlink()
        return SafetyResult(True)
    except Exception as e:
        return SafetyResult(False, f"Audit log path not writable: {e}")


def _check_config_consistency(config: AlphaConfig) -> SafetyResult:
    """Validate internal config consistency."""
    issues: list[str] = []

    # Risk limits should be reasonable
    if config.risk.max_daily_loss_pct <= 0:
        issues.append("max_daily_loss_pct must be > 0")
    if config.risk.max_portfolio_exposure_pct > 100:
        issues.append("max_portfolio_exposure_pct must be <= 100")

    # Backtest dates
    if config.backtest.start_date and config.backtest.end_date:
        if config.backtest.start_date > config.backtest.end_date:
            issues.append("backtest start_date is after end_date")

    if issues:
        return SafetyResult(False, "; ".join(issues))
    return SafetyResult(True)
