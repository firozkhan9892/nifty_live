"""Shared type aliases and constants for Project Alpha."""

from __future__ import annotations

from typing import TypeAlias

# A dictionary of feature name → value
FeatureMap: TypeAlias = dict[str, float]

# A dictionary of configuration key → value
ConfigDict: TypeAlias = dict[str, object]

# Instrument identifier (e.g. "NIFTY", "BANKNIFTY")
Instrument: TypeAlias = str

# Timestamp in ISO 8601 format
ISOTimestamp: TypeAlias = str
