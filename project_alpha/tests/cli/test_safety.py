"""Tests for production safety checks."""
from __future__ import annotations

import pytest

from alpha.cli.safety import (
    _check_audit_log_path,
    _check_broker_config,
    _check_config_consistency,
    _check_live_trading,
    _check_required_env_vars,
    _check_telegram_config,
    run_safety_checks,
)
from alpha.common.errors import ConfigError
from alpha.infrastructure.config.models import AlphaConfig


class TestLiveTradingCheck:
    def test_development_passes(self) -> None:
        config = AlphaConfig()
        config.system.mode = "development"
        result = _check_live_trading(config)
        assert result.passed is True

    def test_production_fails_without_enable(self) -> None:
        config = AlphaConfig()
        config.system.mode = "production"
        result = _check_live_trading(config)
        assert result.passed is False

    def test_production_passes_with_enable(self) -> None:
        config = AlphaConfig()
        config.system.mode = "production"
        config.angel_one.enable_live_trading = True
        result = _check_live_trading(config)
        assert result.passed is True


class TestRequiredEnvVars:
    def test_passes_with_defaults(self) -> None:
        config = AlphaConfig()
        result = _check_required_env_vars(config)
        assert result.passed is True

    def test_fails_in_production_with_missing_credentials(self) -> None:
        config = AlphaConfig()
        config.system.mode = "production"
        config.execution.broker = "angel_one"
        result = _check_required_env_vars(config)
        assert result.passed is False  # api_key and client_code are empty

    def test_fails_when_api_key_absent_in_production(self) -> None:
        config = AlphaConfig()
        config.system.mode = "production"
        config.execution.broker = "angel_one"
        config.angel_one.api_key = ""
        config.angel_one.client_code = ""
        result = _check_required_env_vars(config)
        assert result.passed is False


class TestBrokerConfig:
    def test_paper_broker_passes(self) -> None:
        config = AlphaConfig()
        result = _check_broker_config(config)
        assert result.passed is True

    def test_live_mode_without_enable_fails(self) -> None:
        config = AlphaConfig()
        config.execution.mode = "live"
        result = _check_broker_config(config)
        assert result.passed is False

    def test_live_mode_with_enable_passes(self) -> None:
        config = AlphaConfig()
        config.execution.mode = "live"
        config.angel_one.enable_live_trading = True
        result = _check_broker_config(config)
        assert result.passed is True

    def test_angel_one_missing_api_key_fails(self) -> None:
        config = AlphaConfig()
        config.execution.broker = "angel_one"
        config.angel_one.api_key = ""
        result = _check_broker_config(config)
        assert result.passed is False


class TestTelegramConfig:
    def test_disabled_passes(self) -> None:
        config = AlphaConfig()
        result = _check_telegram_config(config)
        assert result.passed is True

    def test_enabled_with_token_and_chat_passes(self) -> None:
        config = AlphaConfig()
        config.notifications.telegram.enabled = True
        config.notifications.telegram.bot_token = "token"
        config.notifications.telegram.chat_id = "chat"
        result = _check_telegram_config(config)
        assert result.passed is True

    def test_enabled_missing_token_fails(self) -> None:
        config = AlphaConfig()
        config.notifications.telegram.enabled = True
        config.notifications.telegram.bot_token = ""
        config.notifications.telegram.chat_id = "chat"
        result = _check_telegram_config(config)
        assert result.passed is False

    def test_enabled_missing_chat_id_fails(self) -> None:
        config = AlphaConfig()
        config.notifications.telegram.enabled = True
        config.notifications.telegram.bot_token = "token"
        config.notifications.telegram.chat_id = ""
        result = _check_telegram_config(config)
        assert result.passed is False


class TestAuditLogPath:
    def test_writable_path_passes(self) -> None:
        config = AlphaConfig()
        config.logging.file_path = "data/logs/test_{date}.log"
        result = _check_audit_log_path(config)
        assert result.passed is True


class TestConfigConsistency:
    def test_consistent_passes(self) -> None:
        config = AlphaConfig()
        result = _check_config_consistency(config)
        assert result.passed is True

    def test_negative_daily_loss_fails(self) -> None:
        config = AlphaConfig()
        config.risk.max_daily_loss_pct = 0.0
        result = _check_config_consistency(config)
        assert result.passed is False

    def test_backtest_date_inversion_fails(self) -> None:
        config = AlphaConfig()
        config.backtest.start_date = "2024-06-01"
        config.backtest.end_date = "2024-01-01"
        result = _check_config_consistency(config)
        assert result.passed is False


class TestRunSafetyChecks:
    def test_all_pass_in_development(self) -> None:
        config = AlphaConfig()
        results = run_safety_checks(config)
        assert len(results) > 0
        assert all(r.passed for r in results)

    def test_raises_on_failure(self) -> None:
        config = AlphaConfig()
        config.system.mode = "production"
        with pytest.raises(ConfigError, match="Safety checks failed"):
            run_safety_checks(config)
