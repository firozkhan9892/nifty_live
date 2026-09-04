"""Errors used by the safety state persistence layer."""

from __future__ import annotations


class StateCorruptionError(Exception):
    """Safety state snapshot is missing, corrupt, or otherwise unusable.

    Fail-closed: when state cannot be trusted, execution is blocked rather
    than silently resetting safety-critical state (P0-6).
    """

    pass
