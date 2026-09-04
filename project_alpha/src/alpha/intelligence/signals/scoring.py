"""Signal scoring utilities.

Maps raw strategy outputs into a standardised confidence score (0–100),
direction (bullish / bearish / neutral), and a machine-readable reason code.
"""

from __future__ import annotations

from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class SignalDirection(str, Enum):
    BULLISH = "BULLISH"
    BEARISH = "BEARISH"
    NEUTRAL = "NEUTRAL"


class ReasonCode(str, Enum):
    """Standardised machine-readable reason codes for every generated signal."""

    # Trend-following
    EMA_BULLISH_CROSS = "ema_bullish_cross"
    EMA_BEARISH_CROSS = "ema_bearish_cross"
    PRICE_ABOVE_VWAP = "price_above_vwap"
    PRICE_BELOW_VWAP = "price_below_vwap"

    # Mean-reversion
    RSI_OVERSOLD = "rsi_oversold"
    RSI_OVERBOUGHT = "rsi_overbought"
    RSI_MID_CROSS = "rsi_mid_cross"

    # Breakout
    BREAKOUT_BULLISH = "breakout_bullish"
    BREAKOUT_BEARISH = "breakout_bearish"

    # Volume
    VOLUME_CONFIRMATION = "volume_confirmation"
    VOLUME_WEAK = "volume_weak"

    # ML model predictions
    ML_BULLISH = "ml_bullish"
    ML_BEARISH = "ml_bearish"

    # Generic
    STRONG_TREND = "strong_trend"
    WEAK_SIGNAL = "weak_signal"
    INSUFFICIENT_DATA = "insufficient_data"
    CONFIG_ERROR = "config_error"
    NO_SIGNAL = "no_signal"


_SCORING_AUTO_NEUTRAL_THRESHOLD = 30.0


class ScoredSignal(BaseModel):
    """Standardised output of the signal scoring engine.

    This is the intermediate representation before converting to a
    ``SignalEvent`` for publishing on the event bus.
    """

    strategy_id: str = Field(..., description="Unique strategy identifier")
    instrument: str = Field(..., description="Instrument symbol")
    direction: SignalDirection = Field(..., description="Predicted direction")
    confidence: float = Field(..., ge=0.0, le=100.0, description="Confidence score 0–100")
    reason_code: ReasonCode = Field(..., description="Machine-readable reason")
    reason: str = Field(default="", description="Human-readable explanation")
    quantity: int = Field(default=0, ge=0, description="Suggested quantity")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Strategy-specific data")

    def is_strong(self, min_confidence: float = _SCORING_AUTO_NEUTRAL_THRESHOLD) -> bool:
        """True if confidence meets or exceeds the given threshold."""
        return self.confidence >= min_confidence


def score_signal(
    strategy_id: str,
    instrument: str,
    direction: SignalDirection,
    raw_confidence: float,
    reason_code: ReasonCode,
    reason: str = "",
    metadata: dict[str, Any] | None = None,
    quantity: int = 0,
) -> ScoredSignal:
    """Build and validate a :class:`ScoredSignal`.

    The *raw_confidence* is clamped to [0, 100] and the direction is
    forced to NEUTRAL when confidence is below the scoring floor.
    """
    confidence = max(0.0, min(100.0, raw_confidence))
    final_direction = direction
    if confidence < _SCORING_AUTO_NEUTRAL_THRESHOLD and direction != SignalDirection.NEUTRAL:
        final_direction = SignalDirection.NEUTRAL

    return ScoredSignal(
        strategy_id=strategy_id,
        instrument=instrument,
        direction=final_direction,
        confidence=confidence,
        reason_code=reason_code,
        reason=reason,
        quantity=quantity,
        metadata=metadata or {},
    )


def should_reject(signal: ScoredSignal, min_confidence: float) -> bool:
    """Return True if the signal is too weak to act on.

    ``min_confidence`` is the single authoritative threshold — callers
    must pass ``config.signals.min_confidence`` (no hardcoded default).
    """
    return get_rejection_reason(signal, min_confidence) != ""


def get_rejection_reason(signal: ScoredSignal, min_confidence: float) -> str:
    """Return rejection reason string, or empty string if signal is acceptable.

    ``min_confidence`` is the single authoritative threshold — callers
    must pass ``config.signals.min_confidence`` (no hardcoded default).
    """
    if signal.direction == SignalDirection.NEUTRAL:
        return "neutral_direction"
    if signal.confidence < min_confidence:
        return "confidence_below_threshold"
    if signal.quantity <= 0:
        return "zero_quantity"
    return ""
