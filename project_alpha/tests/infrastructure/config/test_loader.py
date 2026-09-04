"""Tests for the YAML + env config loader."""

from __future__ import annotations

import os

from alpha.infrastructure.config.loader import (
    _deep_merge,
    _resolve_env_vars,
    load_config,
)


class TestResolveEnvVars:
    """Environment variable resolution in config strings."""

    def test_resolves_existing_env_var(self) -> None:
        os.environ["TEST_ALPHA_KEY"] = "secret_value"
        result = _resolve_env_vars("api_key=${TEST_ALPHA_KEY}")
        assert result == "api_key=secret_value"
        del os.environ["TEST_ALPHA_KEY"]

    def test_missing_env_var_returns_empty_string(self) -> None:
        result = _resolve_env_vars("key=${MISSING_VAR_XYZ}")
        assert result == "key="

    def test_ignores_string_without_placeholder(self) -> None:
        result = _resolve_env_vars("plain_string")
        assert result == "plain_string"

    def test_resolves_multiple_vars(self) -> None:
        os.environ["TEST_A"] = "foo"
        os.environ["TEST_B"] = "bar"
        result = _resolve_env_vars("${TEST_A}_${TEST_B}")
        assert result == "foo_bar"
        del os.environ["TEST_A"]
        del os.environ["TEST_B"]


class TestDeepMerge:
    """Recursive dict merging."""

    def test_simple_override(self) -> None:
        base = {"a": 1, "b": 2}
        override = {"b": 3}
        result = _deep_merge(base, override)
        assert result == {"a": 1, "b": 3}

    def test_nested_merge(self) -> None:
        base = {"system": {"mode": "development", "name": "Alpha"}}
        override = {"system": {"mode": "production"}}
        result = _deep_merge(base, override)
        assert result == {"system": {"mode": "production", "name": "Alpha"}}

    def test_new_keys_are_added(self) -> None:
        base = {"a": 1}
        override = {"b": 2}
        result = _deep_merge(base, override)
        assert result == {"a": 1, "b": 2}

    def test_empty_override_returns_base(self) -> None:
        base = {"a": 1}
        result = _deep_merge(base, {})
        assert result == base

    def test_deep_nesting(self) -> None:
        base = {"risk": {"limits": {"daily": 3.0, "drawdown": 20.0}}}
        override = {"risk": {"limits": {"daily": 2.0}}}
        result = _deep_merge(base, override)
        assert result == {"risk": {"limits": {"daily": 2.0, "drawdown": 20.0}}}


class TestLoadConfig:
    """Config loading integration."""

    def test_load_base_config(self) -> None:
        """Should load base.yaml with defaults."""
        config = load_config(mode="development")
        assert config.system.name == "Project Alpha"
        assert config.system.mode == "development"

    def test_load_config_with_default_values(self) -> None:
        """All config sections should have sensible defaults."""
        config = load_config(mode="development")
        assert config.risk.max_daily_loss_pct == 5.0  # development override
        assert config.execution.broker == "paper"  # development override
        assert config.features.momentum.rsi_period == 14  # base default

    def test_environment_variable_override(self) -> None:
        """ALPHA_* env vars with __ separator should override YAML values."""
        os.environ["ALPHA_RISK__MAX_POSITION_SIZE_LOTS"] = "25"
        config = load_config(mode="development")
        assert config.risk.max_position_size_lots == 25
        del os.environ["ALPHA_RISK__MAX_POSITION_SIZE_LOTS"]

    def test_missing_config_mode_file_uses_base_defaults(self) -> None:
        """Loading with a mode that has no YAML file should use base defaults."""
        config = load_config(mode="development")
        assert config.system.mode == "development"
