"""FeatureCalculator abstract base class.

All calculators:
    - Accept a list of Candle objects (oldest first)
    - Return a FeatureVector per candle (padded with NaN where data is insufficient)
    - Are deterministic (same candles → same features)
    - Never use future candle data
"""

from __future__ import annotations

import abc
from typing import Any

from alpha.intelligence.features.models import FeatureSchema, FeatureVector
from alpha.intelligence.market_data.models import Candle, TimeFrame


class FeatureCalculator(abc.ABC):
    """Abstract base for all feature calculators.

    Subclasses must implement:
        - ``calculate(candles) -> list[FeatureVector]``
        - ``required_lookback`` property
        - ``supported_timeframes`` property
        - ``feature_names`` property
        - ``schemas`` property
    """

    @abc.abstractmethod
    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        """Compute features from a chronologically ordered candle list.

        Returns one FeatureVector per input candle (same length).
        Early vectors are padded with NaN when lookback is insufficient.
        """

    @property
    @abc.abstractmethod
    def required_lookback(self) -> int:
        """Minimum number of candles needed to produce a non-NaN value."""

    @property
    @abc.abstractmethod
    def supported_timeframes(self) -> list[TimeFrame] | None:
        """Timeframes this calculator supports (None = all)."""

    @property
    @abc.abstractmethod
    def feature_names(self) -> list[str]:
        """Names of features this calculator produces."""

    @property
    @abc.abstractmethod
    def schemas(self) -> list[FeatureSchema]:
        """Schema metadata for every feature."""

    def _to_array(self, candles: list[Candle], attr: str) -> Any:
        import numpy as np
        return np.array([getattr(c, attr) for c in candles], dtype=np.float64)
