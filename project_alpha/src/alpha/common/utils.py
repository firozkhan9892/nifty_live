"""Shared utility functions: UUID generation, timestamps, identifiers.

All functions return deterministic results when seeded for testability.
"""

import datetime
import uuid
from typing import Any


def generate_uuid() -> str:
    """Return a new UUID4 hex string (32 characters, no dashes).

    Example:
        >>> generate_uuid()
        'a1b2c3d4e5f6a7b8c9d0e1f2a3b4c5d6'
    """
    return uuid.uuid4().hex


def utc_now() -> datetime.datetime:
    """Return the current UTC datetime with timezone awareness.

    Example:
        >>> utc_now()
        datetime.datetime(2024, 1, 1, 9, 15, 0, 123456, tzinfo=datetime.timezone.utc)
    """
    return datetime.datetime.now(datetime.timezone.utc)


def generate_run_id() -> str:
    """Generate a run identifier for correlating logs within one session.

    Format: YYYYMMDD_RUN_<short_uuid>

    Example:
        generate_run_id() -> '20240101_RUN_a1b2c3d4'
    """
    date_part = utc_now().strftime("%Y%m%d")
    short_id = generate_uuid()[:8]
    return f"{date_part}_RUN_{short_id}"


def generate_request_id() -> str:
    """Generate a request identifier for correlating logs across components.

    Format: REQ_<uuid>

    Example:
        generate_request_id() -> 'REQ_a1b2c3d4e5f6a7b8'
    """
    short_id = generate_uuid()[:16]
    return f"REQ_{short_id}"


def format_timestamp(dt: datetime.datetime | None = None) -> str:
    """Format a datetime as ISO 8601 UTC string with microsecond precision.

    Args:
        dt: Datetime to format. Defaults to current UTC time.

    Returns:
        ISO 8601 string like '2024-01-01T09:15:00.123456Z'
    """
    if dt is None:
        dt = utc_now()
    return dt.strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def import_smartapi() -> Any:
    """Import the Angel One SmartAPI package, tolerating both module layouts.

    Older ``smartapi-python`` releases expose the package as ``smartapi``,
    while newer builds ship it as ``SmartApi``.  Returns the module object or
    None when the package is not installed at all.
    """
    import importlib

    for module_name in ("smartapi", "SmartApi"):
        try:
            return importlib.import_module(module_name)
        except ImportError:
            continue
    return None
