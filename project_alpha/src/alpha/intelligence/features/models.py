"""Feature domain models.

FeatureValue   — single named value at a point in time.
FeatureVector  — all features computed for one timestamp.
FeatureSet     — ordered collection of FeatureVectors for an instrument.
FeatureSchema  — declares name, dtype, range, and grouping for a feature.
FeatureMetadata — grouping + generation info attached to a FeatureSet.
"""

from __future__ import annotations

import datetime
from collections.abc import Iterator
from enum import Enum
from typing import Any

import numpy as np
import numpy.typing as npt
from pydantic import BaseModel, Field, field_validator

# ---------------------------------------------------------------------------
# FeatureValue — one value at one timestamp
# ---------------------------------------------------------------------------


class FeatureValue(BaseModel):
    """A single computed feature value at a specific timestamp.

    ``value`` is a plain float.  Use ``is_valid`` to distinguish
    NaN / inf from legitimate zeros.
    """

    name: str = Field(..., description="Feature name (e.g. 'log_return_1')")
    value: float = Field(..., description="Computed numeric value")
    timestamp: datetime.datetime = Field(..., description="Candle open timestamp (UTC)")

    @property
    def is_valid(self) -> bool:
        """True if the value is not NaN and not infinity."""
        return bool(np.isfinite(self.value))

    @field_validator("value", mode="before")
    @classmethod
    def _coerce_numpy(cls, v: Any) -> float:
        if isinstance(v, (np.floating, np.integer)):
            return float(v)
        return float(v)


# ---------------------------------------------------------------------------
# FeatureVector — all features at a single timestamp
# ---------------------------------------------------------------------------


class FeatureVector(BaseModel):
    """All feature values computed for one point in time.

    Features are stored as a dict keyed by name for O(1) lookup.
    """

    timestamp: datetime.datetime = Field(..., description="Candle open timestamp (UTC)")
    features: dict[str, float] = Field(
        default_factory=dict,
        description="Feature name → value mapping",
    )

    def add(self, value: FeatureValue) -> None:
        self.features[value.name] = float(value.value)

    def get(self, name: str, default: float = float("nan")) -> float:
        return self.features.get(name, default)

    def __getitem__(self, name: str) -> float:
        return self.features[name]

    def __contains__(self, name: str) -> bool:
        return name in self.features

    def __len__(self) -> int:
        return len(self.features)

    @property
    def names(self) -> list[str]:
        return list(self.features.keys())

    @property
    def values(self) -> list[float]:
        return list(self.features.values())

    def to_array(self, names: list[str] | None = None) -> npt.NDArray[np.float64]:
        names = names or self.names
        return np.array([self.features.get(n, float("nan")) for n in names], dtype=np.float64)

    def to_dict(self) -> dict[str, float]:
        return dict(self.features)


# ---------------------------------------------------------------------------
# FeatureSet — ordered collection of FeatureVectors
# ---------------------------------------------------------------------------


class FeatureSet(BaseModel):
    """A time-ordered collection of feature vectors for one instrument.

    ``vectors`` must be sorted chronologically (oldest first).
    """

    instrument: str = Field(..., description="Instrument identifier")
    timeframe: str = Field(..., description="Candle timeframe (e.g. '1d', '1h')")
    vectors: list[FeatureVector] = Field(
        default_factory=list,
        description="Chronologically ordered feature vectors, oldest first",
    )

    @field_validator("vectors")
    @classmethod
    def _check_timestamp_order(cls, v: list[FeatureVector]) -> list[FeatureVector]:
        for i in range(1, len(v)):
            if v[i].timestamp < v[i - 1].timestamp:
                raise FeatureValidationError(
                    f"FeatureVector at index {i} has timestamp {v[i].timestamp} "
                    f"before index {i - 1} ({v[i - 1].timestamp})"
                )
        return v

    def add_vector(self, vector: FeatureVector) -> None:
        if self.vectors and vector.timestamp < self.vectors[-1].timestamp:
            raise FeatureValidationError(
                f"Cannot add vector with timestamp {vector.timestamp} "
                f"before last vector timestamp {self.vectors[-1].timestamp}"
            )
        self.vectors.append(vector)

    def __len__(self) -> int:
        return len(self.vectors)

    def __getitem__(self, index: int) -> FeatureVector:
        return self.vectors[index]

    def __iter__(self) -> Iterator[FeatureVector]:  # type: ignore[override]
        return iter(self.vectors)

    @property
    def feature_names(self) -> list[str]:
        seen: set[str] = set()
        names: list[str] = []
        for v in self.vectors:
            for n in v.names:
                if n not in seen:
                    seen.add(n)
                    names.append(n)
        return names

    @property
    def start_time(self) -> datetime.datetime | None:
        return self.vectors[0].timestamp if self.vectors else None

    @property
    def end_time(self) -> datetime.datetime | None:
        return self.vectors[-1].timestamp if self.vectors else None

    def to_dataframe(self) -> Any:
        """Return a pandas DataFrame (feature columns + timestamp index)."""
        import pandas as pd

        rows = []
        for v in self.vectors:
            row = {"timestamp": v.timestamp}
            row.update(v.features)  # type: ignore[arg-type]
            rows.append(row)

        df = pd.DataFrame(rows)
        if not df.empty:
            df = df.set_index("timestamp")
        return df


# ---------------------------------------------------------------------------
# FeatureSchema — metadata for one feature
# ---------------------------------------------------------------------------


class FeatureGroup(str, Enum):
    PRICE = "price"
    RETURN = "return"
    TECHNICAL = "technical"
    MARKET_STRUCTURE = "market_structure"
    VOLATILITY = "volatility"
    VOLUME = "volume"
    NEWS = "news"
    CUSTOM = "custom"


class FeatureSchema(BaseModel):
    """Declares the properties of a single feature."""

    name: str = Field(..., description="Unique feature name")
    group: FeatureGroup = Field(default=FeatureGroup.CUSTOM, description="Feature category")
    description: str = Field(default="", description="Human-readable description")
    min_value: float | None = Field(default=None, description="Valid minimum (inclusive)")
    max_value: float | None = Field(default=None, description="Valid maximum (inclusive)")
    unit: str = Field(default="", description="Unit of measurement (e.g. '%', 'points', 'ratio')")
    requires_lookback: int = Field(default=1, ge=1, description="Minimum candles needed")


# ---------------------------------------------------------------------------
# FeatureMetadata — attached to each generated FeatureSet
# ---------------------------------------------------------------------------


class FeatureMetadata(BaseModel):
    """Grouping and generation info attached to a FeatureSet."""

    instrument: str = Field(..., description="Instrument identifier")
    timeframe: str = Field(..., description="Base timeframe")
    feature_schemas: list[FeatureSchema] = Field(
        default_factory=list,
        description="Schemas for every feature in the set",
    )
    n_vectors: int = Field(default=0, ge=0, description="Number of feature vectors")
    n_features: int = Field(default=0, ge=0, description="Number of distinct feature names")
    generated_at: datetime.datetime = Field(
        default_factory=datetime.datetime.now,
        description="When this metadata was created",
    )
    data_start: datetime.datetime | None = Field(default=None, description="Earliest vector timestamp")
    data_end: datetime.datetime | None = Field(default=None, description="Latest vector timestamp")


# ---------------------------------------------------------------------------
# Local imports
# ---------------------------------------------------------------------------

from alpha.intelligence.features.exceptions import FeatureValidationError

__all__ = [
    "FeatureGroup",
    "FeatureValue",
    "FeatureVector",
    "FeatureSet",
    "FeatureSchema",
    "FeatureMetadata",
]
