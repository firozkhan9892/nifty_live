"""Configuration loader with YAML + environment variable support.

Load order (later overrides earlier):
  1. base.yaml
  2. environment-specific YAML (e.g. development.yaml)
  3. Environment variables
  4. CLI arguments (reserved for future)

Environment variables referenced in YAML as ${VAR_NAME} are resolved
during loading. Missing required variables raise ConfigError.
"""

from __future__ import annotations

import os
import re
from pathlib import Path
from typing import Any

import yaml

from alpha.common.errors import ConfigError
from alpha.infrastructure.config.models import AlphaConfig

_SOURCE_CONFIG_DIR = Path(__file__).resolve().parents[4] / "config"
_BUNDLED_CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def _config_dir() -> Path:
    """Resolve the configuration directory.

    Priority:
      1. ``$ALPHA_CONFIG_DIR`` (explicit override)
      2. The source-tree ``config/`` dir (running from a checkout)
      3. The default config bundled with the installed package
    """
    override = os.environ.get("ALPHA_CONFIG_DIR")
    if override:
        return Path(override)
    if (_SOURCE_CONFIG_DIR / "base.yaml").exists():
        return _SOURCE_CONFIG_DIR
    return _BUNDLED_CONFIG_DIR


def _user_data_dir() -> Path:
    """Writable per-user data directory (used when running from an install)."""
    base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    return base / "ProjectAlpha"


def _env_file_path() -> Path:
    """Location of the ``.env`` file, next to the active config directory."""
    override = os.environ.get("ALPHA_CONFIG_DIR")
    if override:
        return Path(override).parent / ".env"
    if (_SOURCE_CONFIG_DIR / "base.yaml").exists():
        return _SOURCE_CONFIG_DIR.parent / ".env"
    return _user_data_dir() / ".env"


_CONFIG_DIR = _config_dir()


def _resolve_env_vars(value: str) -> str:
    """Replace ${VAR_NAME} placeholders with environment variable values.

    Returns empty string for missing variables (graceful fallback for
    optional features like notifications that are disabled by default).
    """
    def _replacer(match: re.Match) -> str:
        var_name = match.group(1)
        return os.environ.get(var_name, "")

    return re.sub(r"\$\{(\w+)\}", _replacer, value)


def _resolve_env_vars_recursive(obj: Any) -> Any:
    """Recursively resolve ${VAR_NAME} placeholders in strings within nested structures."""
    if isinstance(obj, str):
        return _resolve_env_vars(obj)
    if isinstance(obj, dict):
        return {k: _resolve_env_vars_recursive(v) for k, v in obj.items()}
    if isinstance(obj, list):
        return [_resolve_env_vars_recursive(item) for item in obj]
    return obj


def _load_yaml(filename: str) -> dict[str, Any]:
    """Load and parse a YAML file from the config directory.

    Returns empty dict if the file does not exist.
    """
    filepath = _CONFIG_DIR / filename
    if not filepath.exists():
        return {}
    with open(filepath, encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return data if data is not None else {}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge override dict into base dict.

    Keys in override overwrite keys in base. Nested dicts are merged recursively.
    """
    result = base.copy()
    for key, value in override.items():
        if key in result and isinstance(result[key], dict) and isinstance(value, dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = value
    return result


def _load_env_file() -> dict[str, str]:
    """Load .env file from the active config directory's parent if it exists."""
    env_path = _env_file_path()
    if not env_path.exists():
        return {}

    env_vars: dict[str, str] = {}
    with open(env_path, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, _, value = line.partition("=")
            env_vars[key.strip()] = value.strip().strip("\"'")

    return env_vars


def _apply_env_overrides(config: dict[str, Any], env_prefix: str = "ALPHA_") -> dict[str, Any]:
    """Apply environment variable overrides matching the given prefix.

    Converts ALPHA_RISK_MAX_POSITION_SIZE=50 to config["risk"]["max_position_size"] = "50".
    Only overrides keys that already exist in the config dict.
    """
    prefix_len = len(env_prefix)
    for env_key, env_value in os.environ.items():
        if not env_key.startswith(env_prefix):
            continue
        # Remove prefix and split on double underscore for nested keys
        relative_key = env_key[prefix_len:].lower()
        parts = relative_key.split("__")

        # Navigate the config dict to find the parent
        target = config
        for part in parts[:-1]:
            if part not in target or not isinstance(target[part], dict):
                break
            target = target[part]
        else:
            leaf_key = parts[-1]
            if leaf_key in target:
                # Try to preserve the original type
                orig_value = target[leaf_key]
                if isinstance(orig_value, bool):
                    target[leaf_key] = env_value.lower() in ("true", "1", "yes")
                elif isinstance(orig_value, int):
                    target[leaf_key] = int(env_value)
                elif isinstance(orig_value, float):
                    target[leaf_key] = float(env_value)
                else:
                    target[leaf_key] = env_value
    return config


def load_config(mode: str | None = None) -> AlphaConfig:
    """Load, merge, validate, and return the application configuration.

    Args:
        mode: Override system mode ('development', 'backtest', 'paper', 'production').
              If None, uses the value from merged config or 'development' default.

    Returns:
        Validated AlphaConfig instance.

    Raises:
        ConfigError: If config loading or validation fails.
    """
    try:
        # 1. Load .env file if present
        env_file_vars = _load_env_file()
        for key, value in env_file_vars.items():
            os.environ.setdefault(key, value)

        # 2. Load base config
        config = _load_yaml("base.yaml")

        # 3. Determine mode and load environment-specific config
        env_mode = os.environ.get("ALPHA_MODE", mode)
        if env_mode:
            env_config = _load_yaml(f"{env_mode}.yaml")
            config = _deep_merge(config, env_config)
            # Force the mode into config (user parameter takes precedence over file)
            config["system"] = config.get("system", {})
            config["system"]["mode"] = env_mode

        # 4. Resolve ${VAR_NAME} placeholders
        config = _resolve_env_vars_recursive(config)

        # 5. Apply ALPHA_* environment variable overrides
        config = _apply_env_overrides(config)

        # 6. Validate and return via Pydantic
        return AlphaConfig(**config)

    except ConfigError:
        raise
    except Exception as e:
        raise ConfigError(f"Failed to load configuration: {e}") from e
