"""Persist wizard-collected settings to the project ``.env`` file.

The existing configuration loader reads ``.env`` from the project root
and resolves ``${VAR_NAME}`` placeholders (see ``base.yaml``). Writing
wizard values to the same file lets ``load_config()`` pick them up
without duplicating any configuration logic.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

# Maps collected setup keys -> .env variable names.
_TELEGRAM_ENV = {
    "token": "TELEGRAM_BOT_TOKEN",
    "chat_id": "TELEGRAM_CHAT_ID",
}

_ANGEL_ONE_ENV = {
    "api_key": "ANGEL_ONE_API_KEY",
    "client_code": "ANGEL_ONE_CLIENT_ID",
    "password": "ANGEL_ONE_PASSWORD",
    "totp_secret": "ANGEL_ONE_TOTP_SECRET",
}


def _env_file_path() -> Path:
    from alpha.infrastructure.config.loader import _env_file_path as _loader_env_file_path

    return _loader_env_file_path()


def _read_env_file(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    values: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        values[key.strip()] = value.strip()
    return values


def _write_env_file(path: Path, values: dict[str, str]) -> None:
    lines = [f"{key}={value}" for key, value in values.items()]
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def save_setup_to_env(setup_data: dict[str, Any]) -> None:
    """Merge wizard settings into the project ``.env`` file.

    Only the keys the wizard manages are updated; unrelated entries are
    preserved.
    """
    env_values: dict[str, str] = {}

    telegram = setup_data.get("telegram", {}) or {}
    for source_key, env_name in _TELEGRAM_ENV.items():
        value = str(telegram.get(source_key, "")).strip()
        env_values[env_name] = value

    angel_one = setup_data.get("angel_one", {}) or {}
    for source_key, env_name in _ANGEL_ONE_ENV.items():
        value = str(angel_one.get(source_key, "")).strip()
        env_values[env_name] = value

    path = _env_file_path()
    current = _read_env_file(path)
    current.update(env_values)
    _write_env_file(path, current)
