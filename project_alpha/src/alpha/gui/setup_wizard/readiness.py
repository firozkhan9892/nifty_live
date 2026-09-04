"""First-launch readiness check for Project Alpha.

Determines whether the Setup Wizard must run on startup. The wizard runs
only when the project ``.env`` file is missing or incomplete; otherwise
Project Alpha launches directly without re-asking for credentials.

``is_configured()`` is the single source of truth used by the smart
launcher (``alpha.gui.launcher``) and the CLI (``alpha launch``).
"""

from __future__ import annotations

from .env_writer import _env_file_path, _read_env_file

# Credentials the Setup Wizard always collects and the loader resolves
# from ``.env``. These are required for a valid configuration.
REQUIRED_BROKER_KEYS = (
    "ANGEL_ONE_API_KEY",
    "ANGEL_ONE_CLIENT_ID",
    "ANGEL_ONE_PASSWORD",
)

# Optional — Telegram may be disabled in the wizard, so these do not
# gate the first-launch decision.
OPTIONAL_TELEGRAM_KEYS = (
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
)


def env_file_exists() -> bool:
    """Return True when a project ``.env`` file exists."""
    return _env_file_path().exists()


def read_env_values() -> dict[str, str]:
    """Return the raw key/value pairs currently in ``.env``."""
    return _read_env_file(_env_file_path())


def missing_credentials() -> list[str]:
    """Return the required broker credential keys missing from ``.env``."""
    values = read_env_values()
    return [key for key in REQUIRED_BROKER_KEYS if not values.get(key)]


def is_configured() -> bool:
    """True when a valid ``.env`` exists with all required credentials."""
    return env_file_exists() and not missing_credentials()
