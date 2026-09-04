"""Tests for configuration Pydantic models."""

from __future__ import annotations

import pydantic
import pytest

from alpha.infrastructure.config.models import (
    AlphaConfig,
    ExecutionConfig,
    LoggingConfig,
    RiskConfig,
    SystemConfig,
)


class TestSystemConfig:
    """SystemConfig validation."""

    def test_default_mode_is_development(self) -> None:
        config = SystemConfig()
        assert config.mode == "development"

    def test_invalid_mode_raises_error(self) -> None:
        with pytest.raises(pydantic.ValidationError):
            SystemConfig(mode="invalid_mode")


class TestRiskConfig:
    """RiskConfig validation."""

    def test_default_values(self) -> None:
        config = RiskConfig()
        assert config.max_daily_loss_pct == 3.0
        assert config.max_drawdown_pct == 20.0
        assert config.per_trade_risk_pct == 1.0

    def test_zero_daily_loss_raises_error(self) -> None:
        with pytest.raises(pydantic.ValidationError):
            RiskConfig(max_daily_loss_pct=0.0)

    def test_negative_position_size_raises_error(self) -> None:
        with pytest.raises(pydantic.ValidationError):
            RiskConfig(max_position_size_lots=-1)

    def test_new_risk_fields_defaults(self) -> None:
        config = RiskConfig()
        assert config.max_open_positions == 5
        assert config.cooldown_minutes == 30
        assert config.kill_switch_enabled is True
        assert config.circuit_breaker_drop_pct == 5.0

    def test_sizing_config_defaults(self) -> None:
        config = RiskConfig()
        assert config.sizing.method == "percent_risk"
        assert config.sizing.default_quantity == 1
        assert config.sizing.default_capital == 50000.0
        assert config.sizing.risk_per_trade_pct == 1.0
        assert config.sizing.atr_multiplier == 2.0
        assert config.sizing.lot_size == 1


class TestLoggingConfig:
    """LoggingConfig validation."""

    def test_default_level_is_info(self) -> None:
        config = LoggingConfig()
        assert config.level == "INFO"

    def test_invalid_level_raises_error(self) -> None:
        with pytest.raises(pydantic.ValidationError):
            LoggingConfig(level="TRACE")

    def test_redact_fields_defaults(self) -> None:
        config = LoggingConfig()
        assert "api_key" in config.redact_fields


class TestExecutionConfig:
    """ExecutionConfig validation."""

    def test_default_broker(self) -> None:
        config = ExecutionConfig()
        assert config.broker == "paper"

    def test_invalid_order_type_raises_error(self) -> None:
        with pytest.raises(pydantic.ValidationError):
            ExecutionConfig(order_type="STOP")


class TestAlphaConfig:
    """AlphaConfig validation (root config)."""

    def test_default_config_creates_successfully(self) -> None:
        config = AlphaConfig()
        assert config.system.name == "Project Alpha"
        assert config.system.mode == "development"
        assert config.risk.max_daily_loss_pct == 3.0
        assert config.execution.broker == "paper"

    def test_custom_values_override_defaults(self) -> None:
        config = AlphaConfig(
            system=SystemConfig(mode="production"),
            risk=RiskConfig(max_daily_loss_pct=2.0),
        )
        assert config.system.mode == "production"
        assert config.risk.max_daily_loss_pct == 2.0

    def test_features_defaults(self) -> None:
        config = AlphaConfig()
        assert config.features.momentum.rsi_period == 14
        assert config.features.volatility.atr_period == 14
        assert config.features.volume.vwap_period == "session"

    def test_signal_config_defaults(self) -> None:
        config = AlphaConfig()
        assert config.signals.min_confidence == 85.0
        assert config.signals.ema_crossover.enabled is True
        assert config.signals.ema_crossover.fast_period == 12
        assert config.signals.ema_crossover.slow_period == 26
        assert config.signals.rsi_reversion.enabled is True
        assert config.signals.rsi_reversion.period == 14
        assert config.signals.rsi_reversion.oversold == 30
        assert config.signals.rsi_reversion.overbought == 70
        assert config.signals.breakout.enabled is True
        assert config.signals.breakout.lookback == 20
        assert config.signals.breakout.volume_factor == 1.5
        assert config.signals.vwap_trend.enabled is True
        assert config.signals.vwap_trend.min_bars == 5
        assert config.signals.vwap_trend.deviation_pct == 0.5

    def test_signal_config_custom_values(self) -> None:
        config = AlphaConfig(
            signals={
                "min_confidence": 50.0,
                "ema_crossover": {"fast_period": 8, "slow_period": 20},
                "rsi_reversion": {"period": 10, "oversold": 25, "overbought": 75},
                "breakout": {"lookback": 15, "volume_factor": 2.0},
                "vwap_trend": {"min_bars": 8, "deviation_pct": 1.0},
            }
        )
        assert config.signals.min_confidence == 50.0
        assert config.signals.ema_crossover.fast_period == 8
        assert config.signals.rsi_reversion.oversold == 25
        assert config.signals.breakout.lookback == 15
        assert config.signals.vwap_trend.min_bars == 8
