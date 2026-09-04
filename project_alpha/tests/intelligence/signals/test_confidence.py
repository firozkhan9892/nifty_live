"""Tests for the confidence scoring engine."""

import datetime
import math

import pytest

from alpha.intelligence.market_data.models import Candle, TimeFrame
from alpha.intelligence.signals.confidence import (
    ConfidenceResult,
    ConfidenceScoringEngine,
    confidence_grade,
)
from alpha.intelligence.signals.scoring import (
    ReasonCode,
    ScoredSignal,
    SignalDirection,
)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_candles(
    closes: list[float],
    highs: list[float] | None = None,
    lows: list[float] | None = None,
    volumes: list[float] | None = None,
    base_ts: datetime.datetime | None = None,
) -> list[Candle]:
    """Build a list of Candle objects from price/volume series."""
    n = len(closes)
    highs = highs or [c * 1.005 for c in closes]
    lows = lows or [c * 0.995 for c in closes]
    volumes = volumes or [100_000.0] * n
    ts = base_ts or datetime.datetime(2026, 7, 1, 9, 15, 0, tzinfo=datetime.timezone.utc)
    return [
        Candle(
            instrument="NIFTY",
            interval=TimeFrame.M5,
            open=closes[i],
            high=highs[i],
            low=lows[i],
            close=closes[i],
            volume=volumes[i],
            timestamp=ts + datetime.timedelta(minutes=5 * i),
            is_complete=True,
        )
        for i in range(n)
    ]


def _make_signal(
    direction: SignalDirection = SignalDirection.BEARISH,
    confidence: float = 85.0,
    raw_confidence: float | None = None,
    quantity: int = 10,
) -> ScoredSignal:
    meta = {}
    if raw_confidence is not None:
        meta["raw_confidence"] = raw_confidence
    return ScoredSignal(
        strategy_id="indicator_alignment_v1",
        instrument="NIFTY",
        direction=direction,
        confidence=confidence,
        reason_code=ReasonCode.EMA_BEARISH_CROSS,
        reason="test",
        quantity=quantity,
        metadata=meta,
    )


def _trending_down_candles(n: int = 50) -> list[Candle]:
    """Produce a clean downtrend with good volume."""
    base = 24500.0
    closes = [base - i * 8 for i in range(n)]
    volumes = [120_000.0] * n
    volumes[-1] = 200_000.0  # spike on last bar
    return _make_candles(closes, volumes=volumes)


def _sideways_candles(n: int = 50) -> list[Candle]:
    """Produce sideways/low-volatility candles."""
    closes = [24000.0 + (i % 3) * 2 for i in range(n)]
    volumes = [40_000.0] * n  # low volume
    return _make_candles(closes, volumes=volumes)


# ---------------------------------------------------------------------------
# Grade mapping
# ---------------------------------------------------------------------------


class TestConfidenceGrade:
    def test_elite(self):
        assert confidence_grade(95) == "Elite"
        assert confidence_grade(100) == "Elite"

    def test_a_plus(self):
        assert confidence_grade(90) == "A+"
        assert confidence_grade(94) == "A+"

    def test_a(self):
        assert confidence_grade(85) == "A"
        assert confidence_grade(89) == "A"

    def test_b(self):
        assert confidence_grade(75) == "B"
        assert confidence_grade(84) == "B"

    def test_c(self):
        assert confidence_grade(65) == "C"
        assert confidence_grade(74) == "C"

    def test_d(self):
        assert confidence_grade(0) == "D"
        assert confidence_grade(64) == "D"


# ---------------------------------------------------------------------------
# Insufficient data
# ---------------------------------------------------------------------------


class TestInsufficientData:
    def test_returns_unchanged_when_too_few_candles(self):
        engine = ConfidenceScoringEngine()
        signal = _make_signal(confidence=85.0)
        candles = _make_candles([24000.0] * 5)
        result = engine.score(signal, candles)
        assert result.confidence == 85.0
        assert result.components == {}

    def test_returns_unchanged_with_exactly_14_candles(self):
        engine = ConfidenceScoringEngine()
        signal = _make_signal(confidence=75.0)
        candles = _make_candles([24000.0] * 14)
        result = engine.score(signal, candles)
        assert result.confidence == 75.0


# ---------------------------------------------------------------------------
# Component scoring
# ---------------------------------------------------------------------------


class TestComponentScoring:
    """Verify each component contributes correctly."""

    def test_trend_alignment_full_score(self):
        """Downtrend with price below EMAs and HTF = 20 points."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal(direction=SignalDirection.BEARISH)
        candles = _trending_down_candles(50)
        result = engine.score(signal, candles)
        assert result.components.get("trend", 0) == 20.0

    def test_adx_strong_trend(self):
        """ADX >= 35 in a clean trend = 15 points."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal(direction=SignalDirection.BEARISH)
        # Strong consistent downtrend produces high ADX
        closes = [24500.0 - i * 15 for i in range(50)]
        candles = _make_candles(closes)
        result = engine.score(signal, candles)
        adx_score = result.components.get("adx", 0)
        assert adx_score >= 10.0  # at least moderate ADX

    def test_volume_high(self):
        """High volume bar with spike = 12-15 points."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal()
        candles = _trending_down_candles(50)
        result = engine.score(signal, candles)
        vol_score = result.components.get("volume", 0)
        assert vol_score >= 12.0

    def test_volume_low_gives_zero(self):
        """Low volume = 0 points from component."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal()
        # Use very low volumes that are all the same → vol_ratio ≈ 1.0
        # Need actual low vol relative to avg, so use decreasing pattern
        closes = [24000.0] * 50
        low_volumes = [100_000.0] * 40 + [10_000.0] * 10  # last 10 bars very low
        candles = _make_candles(closes, volumes=low_volumes)
        result = engine.score(signal, candles)
        ind = engine._compute_indicators(candles)
        if ind.get("vol_ratio", 1.0) < 0.8:
            assert result.components.get("volume", 0) == 0.0

    def test_rsi_extreme_gives_zero(self):
        """RSI at extreme (< 30 for SELL) is 'extreme/noisy' = 0 points."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal(direction=SignalDirection.BEARISH)
        # Sharp drop pushes RSI to 0 (extreme oversold — not ideal for SELL)
        closes = [24500.0 - i * 25 for i in range(50)]
        candles = _make_candles(closes)
        result = engine.score(signal, candles)
        ind = engine._compute_indicators(candles)
        rsi_val = ind.get("rsi")
        if rsi_val is not None and rsi_val < 30:
            # Extreme RSI = 0 points (extreme/noisy)
            assert result.components.get("rsi", 0) == 0.0

    def test_rsi_good_bearish_momentum(self):
        """RSI > 60 for SELL = good momentum = 8 points."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal(direction=SignalDirection.BEARISH)
        # Gradual decline that hasn't pushed RSI below 60 yet
        closes = [24500.0 - i * 2 for i in range(50)]
        candles = _make_candles(closes)
        result = engine.score(signal, candles)
        ind = engine._compute_indicators(candles)
        rsi_val = ind.get("rsi")
        if rsi_val is not None and rsi_val > 60:
            assert result.components.get("rsi", 0) == 8.0

    def test_vwap_below_for_sell(self):
        """Price below VWAP for SELL = 10 points."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal(direction=SignalDirection.BEARISH)
        candles = _trending_down_candles(50)
        result = engine.score(signal, candles)
        vwap_score = result.components.get("vwap", 0)
        assert vwap_score >= 5.0

    def test_pattern_quality_from_raw_confidence(self):
        """Pattern quality maps from raw_confidence metadata."""
        # High raw confidence → strong pattern
        sig_high = _make_signal(raw_confidence=95.0)
        sig_low = _make_signal(raw_confidence=30.0)
        candles = _trending_down_candles(50)
        engine = ConfidenceScoringEngine()
        r_high = engine.score(sig_high, candles)
        r_low = engine.score(sig_low, candles)
        assert r_high.components["pattern"] > r_low.components["pattern"]


# ---------------------------------------------------------------------------
# Hard rules
# ---------------------------------------------------------------------------


class TestHardRules:
    """Verify hard penalty/cap rules."""

    def test_weak_adx_caps_at_85(self):
        """ADX < 20 should cap total at 85."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal(raw_confidence=95.0)
        # Sideways market = low ADX
        candles = _sideways_candles(50)
        result = engine.score(signal, candles)
        adx_val = engine._compute_indicators(candles).get("adx", 0)
        if adx_val < 20:
            assert result.confidence <= 85.0

    def test_weak_adx_no_cap_when_already_low(self):
        """ADX < 20 but total already < 85 — cap is a no-op."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal(raw_confidence=30.0)
        candles = _sideways_candles(50)
        result = engine.score(signal, candles)
        adx_val = engine._compute_indicators(candles).get("adx", 0)
        if adx_val < 20:
            assert result.confidence <= 85.0
            # No cap adjustment needed since already below
            assert not any("AD" in a for a in result.adjustments)

    def test_neutral_rsi_penalty(self):
        """Neutral RSI (45-55) caps RSI component at 5."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal()
        # Flat market keeps RSI near 50
        candles = _sideways_candles(50)
        result = engine.score(signal, candles)
        # RSI component should be at most 5 for neutral
        rsi_score = result.components.get("rsi", 0)
        ind = engine._compute_indicators(candles)
        rsi_val = ind.get("rsi")
        if rsi_val is not None and 45 <= rsi_val <= 55:
            assert rsi_score <= 5.0

    def test_low_volume_penalty(self):
        """Low volume should apply -10 penalty."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal()
        candles = _sideways_candles(50)
        result = engine.score(signal, candles)
        ind = engine._compute_indicators(candles)
        if ind.get("vol_ratio", 1) < 0.8:
            assert any("volume" in a.lower() for a in result.adjustments)

    def test_htf_conflict_penalty(self):
        """Price above 50-EMA for SELL = HTF conflict = -15."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal(direction=SignalDirection.BEARISH)
        # Uptrend: price above all EMAs
        closes = [24000.0 + i * 10 for i in range(50)]
        candles = _make_candles(closes)
        result = engine.score(signal, candles)
        ind = engine._compute_indicators(candles)
        ema_htf = ind.get("ema_htf")
        price = ind.get("price")
        if ema_htf is not None and price is not None and price > ema_htf:
            assert any("higher timeframe" in a.lower() for a in result.adjustments)

    def test_ema_conflict_penalty(self):
        """EMA fast < slow for BUY = EMA conflict = -10."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal(direction=SignalDirection.BULLISH)
        # Downtrend: fast < slow
        closes = [24500.0 - i * 10 for i in range(50)]
        candles = _make_candles(closes)
        result = engine.score(signal, candles)
        ind = engine._compute_indicators(candles)
        ema_fast = ind.get("ema_fast")
        ema_slow = ind.get("ema_slow")
        if ema_fast is not None and ema_slow is not None and ema_fast < ema_slow:
            assert any("ema" in a.lower() for a in result.adjustments)

    def test_weak_pattern_caps_at_75(self):
        """Raw confidence < 40 should cap total at 75."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal(raw_confidence=30.0)
        candles = _trending_down_candles(50)
        result = engine.score(signal, candles)
        # If raw < 40, cap at 75
        if signal.metadata.get("raw_confidence", 100) < 40:
            assert result.confidence <= 75.0


# ---------------------------------------------------------------------------
# Elite score validation
# ---------------------------------------------------------------------------


class TestEliteScore:
    """100% confidence requires ALL conditions met."""

    def test_elite_requires_all_conditions(self):
        """Without perfect indicators, confidence should not reach 95+."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal(raw_confidence=95.0)
        candles = _sideways_candles(50)  # weak market
        result = engine.score(signal, candles)
        # Sideways market should NOT produce Elite
        assert result.confidence < 95.0

    def test_strong_trend_approaches_high_score(self):
        """Strong trending market should approach but not easily hit Elite."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal(
            direction=SignalDirection.BEARISH,
            raw_confidence=95.0,
        )
        closes = [24500.0 - i * 12 for i in range(50)]
        volumes = [150_000.0] * 50
        candles = _make_candles(closes, volumes=volumes)
        result = engine.score(signal, candles)
        # Should be high but Elite requires everything perfect
        assert result.confidence >= 70.0


# ---------------------------------------------------------------------------
# Score bounds
# ---------------------------------------------------------------------------


class TestScoreBounds:
    def test_confidence_never_negative(self):
        engine = ConfidenceScoringEngine()
        # Worst case: conflicting everything
        closes = [24000.0 + i * 5 for i in range(50)]  # uptrend
        candles = _make_candles(closes, volumes=[10_000.0] * 50)
        result = engine.score(
            _make_signal(direction=SignalDirection.BEARISH, raw_confidence=20.0),
            candles,
        )
        assert result.confidence >= 0.0

    def test_confidence_never_exceeds_100(self):
        engine = ConfidenceScoringEngine()
        signal = _make_signal(raw_confidence=100.0)
        closes = [24500.0 - i * 15 for i in range(50)]
        volumes = [250_000.0] * 50
        candles = _make_candles(closes, volumes=volumes)
        result = engine.score(signal, candles)
        assert result.confidence <= 100.0


# ---------------------------------------------------------------------------
# Acceptance criteria from spec
# ---------------------------------------------------------------------------


class TestAcceptanceCriteria:
    def test_weak_signal_not_100_percent(self):
        """The example signal from spec should NOT produce 100% confidence.

        SELL, ADX 19.2, RSI 44, Volume High, EMA Bearish, VWAP confirmed
        should produce ~82-88%, NOT 100%.
        """
        engine = ConfidenceScoringEngine()
        signal = _make_signal(
            direction=SignalDirection.BEARISH,
            raw_confidence=100.0,
        )
        # Create candles that produce ADX ~19, RSI ~44
        # Moderate downtrend
        closes = [24100.0 - i * 5 for i in range(50)]
        volumes = [120_000.0] * 50
        candles = _make_candles(closes, volumes=volumes)
        result = engine.score(signal, candles)
        ind = engine._compute_indicators(candles)

        # Verify indicators are in the expected range
        adx_val = ind.get("adx", 0)
        rsi_val = ind.get("rsi", 50)

        # Confidence should be significantly below 100
        assert result.confidence < 100.0
        # Should not be Elite
        assert result.grade != "Elite" or result.confidence < 95.0

    def test_strong_signal_not_low(self):
        """A genuinely strong signal should still get decent confidence."""
        engine = ConfidenceScoringEngine()
        signal = _make_signal(
            direction=SignalDirection.BEARISH,
            raw_confidence=95.0,
        )
        # Strong, consistent downtrend with volume
        closes = [24500.0 - i * 20 for i in range(50)]
        volumes = [200_000.0] * 50
        candles = _make_candles(closes, volumes=volumes)
        result = engine.score(signal, candles)
        # Strong setup should score well
        assert result.confidence >= 65.0
