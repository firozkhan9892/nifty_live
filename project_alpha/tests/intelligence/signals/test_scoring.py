"""Tests for signal scoring utilities."""


from alpha.intelligence.signals.scoring import (
    ReasonCode,
    ScoredSignal,
    SignalDirection,
    score_signal,
    should_reject,
)
from alpha.infrastructure.config.models import AlphaConfig


# Single source of truth for tests
_config = AlphaConfig()
_MIN_CONFIDENCE = _config.signals.min_confidence


class TestSignalDirection:
    def test_direction_values(self):
        assert SignalDirection.BULLISH.value == "BULLISH"
        assert SignalDirection.BEARISH.value == "BEARISH"
        assert SignalDirection.NEUTRAL.value == "NEUTRAL"


class TestReasonCode:
    def test_reason_code_values(self):
        assert ReasonCode.EMA_BULLISH_CROSS.value == "ema_bullish_cross"
        assert ReasonCode.EMA_BEARISH_CROSS.value == "ema_bearish_cross"
        assert ReasonCode.RSI_OVERSOLD.value == "rsi_oversold"
        assert ReasonCode.RSI_OVERBOUGHT.value == "rsi_overbought"


class TestScoredSignal:
    def test_valid_scored_signal(self):
        signal = ScoredSignal(
            strategy_id="test_v1",
            instrument="NIFTY",
            direction=SignalDirection.BULLISH,
            confidence=75.0,
            reason_code=ReasonCode.EMA_BULLISH_CROSS,
        )
        assert signal.is_strong(_MIN_CONFIDENCE) is False
        assert signal.direction == SignalDirection.BULLISH

    def test_weak_signal(self):
        signal = ScoredSignal(
            strategy_id="test_v1",
            instrument="NIFTY",
            direction=SignalDirection.BULLISH,
            confidence=20.0,
            reason_code=ReasonCode.WEAK_SIGNAL,
        )
        assert signal.is_strong(_MIN_CONFIDENCE) is False

    def test_neutral_direction(self):
        signal = ScoredSignal(
            strategy_id="test_v1",
            instrument="NIFTY",
            direction=SignalDirection.NEUTRAL,
            confidence=50.0,
            reason_code=ReasonCode.NO_SIGNAL,
        )
        assert signal.is_strong(_MIN_CONFIDENCE) is False

    def test_direct_construction_clamps_to_pydantic_range(self):
        signal = ScoredSignal(
            strategy_id="t", instrument="N", direction=SignalDirection.BULLISH,
            confidence=0.0, reason_code=ReasonCode.WEAK_SIGNAL,
        )
        assert signal.confidence == 0.0

    def test_direct_construction_accepts_100(self):
        signal = ScoredSignal(
            strategy_id="t", instrument="N", direction=SignalDirection.BULLISH,
            confidence=100.0, reason_code=ReasonCode.WEAK_SIGNAL,
        )
        assert signal.confidence == 100.0


class TestScoreSignal:
    def test_score_bullish(self):
        signal = score_signal(
            strategy_id="test_v1",
            instrument="NIFTY",
            direction=SignalDirection.BULLISH,
            raw_confidence=80.0,
            reason_code=ReasonCode.EMA_BULLISH_CROSS,
            reason="Fast EMA crossed above slow EMA",
        )
        assert signal.direction == SignalDirection.BULLISH
        assert signal.confidence == 80.0
        assert signal.reason_code == ReasonCode.EMA_BULLISH_CROSS
        assert signal.reason == "Fast EMA crossed above slow EMA"

    def test_score_clamps_negative_to_zero(self):
        signal = score_signal(
            strategy_id="t", instrument="N", direction=SignalDirection.BULLISH,
            raw_confidence=-5.0, reason_code=ReasonCode.NO_SIGNAL,
        )
        assert signal.confidence == 0.0

    def test_score_clamps_above_100(self):
        signal = score_signal(
            strategy_id="t", instrument="N", direction=SignalDirection.BULLISH,
            raw_confidence=200.0, reason_code=ReasonCode.NO_SIGNAL,
        )
        assert signal.confidence == 100.0

    def test_low_confidence_reverts_to_neutral(self):
        signal = score_signal(
            strategy_id="t", instrument="N", direction=SignalDirection.BULLISH,
            raw_confidence=10.0, reason_code=ReasonCode.WEAK_SIGNAL,
        )
        assert signal.direction == SignalDirection.NEUTRAL


class TestShouldReject:
    def test_rejects_neutral(self):
        sig = ScoredSignal(
            strategy_id="t", instrument="N", direction=SignalDirection.NEUTRAL,
            confidence=80.0, reason_code=ReasonCode.NO_SIGNAL, quantity=10,
        )
        assert should_reject(sig, _MIN_CONFIDENCE) is True

    def test_rejects_low_confidence(self):
        sig = ScoredSignal(
            strategy_id="t", instrument="N", direction=SignalDirection.BULLISH,
            confidence=10.0, reason_code=ReasonCode.WEAK_SIGNAL, quantity=10,
        )
        assert should_reject(sig, _MIN_CONFIDENCE) is True

    def test_rejects_zero_quantity(self):
        sig = ScoredSignal(
            strategy_id="t", instrument="N", direction=SignalDirection.BULLISH,
            confidence=80.0, reason_code=ReasonCode.EMA_BULLISH_CROSS, quantity=0,
        )
        assert should_reject(sig, _MIN_CONFIDENCE) is True

    def test_accepts_strong_signal(self):
        sig = ScoredSignal(
            strategy_id="t", instrument="N", direction=SignalDirection.BULLISH,
            confidence=90.0, reason_code=ReasonCode.EMA_BULLISH_CROSS, quantity=10,
        )
        assert should_reject(sig, _MIN_CONFIDENCE) is False
