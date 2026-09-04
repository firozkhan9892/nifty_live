"""Signal strategy abstract interface.

Every strategy must implement ``generate_signal`` which receives a full
candle series and returns a ``ScoredSignal``.
"""

from __future__ import annotations

import abc

import numpy as np

from alpha.intelligence.market_data.models import Candle, TimeFrame
from alpha.intelligence.signals.scoring import ScoredSignal


class StrategyMeta:
    """Metadata describing a strategy's capabilities and requirements."""

    def __init__(
        self,
        strategy_id: str,
        name: str,
        description: str,
        required_lookback: int,
        supported_timeframes: list[TimeFrame] | None = None,
        supported_instruments: list[str] | None = None,
    ) -> None:
        self.strategy_id = strategy_id
        self.name = name
        self.description = description
        self.required_lookback = required_lookback
        self.supported_timeframes = supported_timeframes
        self.supported_instruments = supported_instruments

    def __repr__(self) -> str:
        return f"StrategyMeta({self.strategy_id})"


class SignalStrategy(abc.ABC):
    """Abstract base for all signal-generating strategies.

    Subclasses must implement:
        - ``meta`` (class or instance attribute)
        - ``generate_signal(candles, run_id, request_id) -> ScoredSignal | None``
    """

    @property
    @abc.abstractmethod
    def meta(self) -> StrategyMeta:
        """Return the strategy's metadata."""

    @abc.abstractmethod
    async def generate_signal(
        self,
        candles: list[Candle],
        run_id: str = "",
        request_id: str = "",
    ) -> ScoredSignal | None:
        """Generate a trading signal from the given candle series.

        Args:
            candles: Ordered list of candles (oldest first).
            run_id: Session identifier for correlation.
            request_id: Trace identifier for correlation.

        Returns:
            A ``ScoredSignal`` if a signal is generated, or ``None``
            if the strategy has no opinion on the current data.
        """

    @staticmethod
    def _to_array(candles: list[Candle], attr: str) -> np.ndarray:
        """Extract a numpy array from a list of Candle objects."""
        return np.array([getattr(c, attr) for c in candles], dtype=np.float64)
