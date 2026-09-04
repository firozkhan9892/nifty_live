"""Tests for market regime detection."""

from alpha.evidence.models import MarketRegime
from alpha.evidence.regime import IndicatorRegimeDetector


class TestIndicatorRegimeDetector:
    def setup_method(self) -> None:
        self.detector = IndicatorRegimeDetector()

    def test_unknown_when_no_indicators(self) -> None:
        assert self.detector.detect_from_indicators({}) == MarketRegime.UNKNOWN
        assert self.detector.detect_from_indicators(None) == MarketRegime.UNKNOWN

    def test_trending_up_strong_adx_positive_vwap(self) -> None:
        regime = self.detector.detect_from_indicators({"ADX": 30.0, "VWAP_Dev": 0.5})
        assert regime == MarketRegime.TRENDING_UP

    def test_trending_down_strong_adx_negative_vwap(self) -> None:
        regime = self.detector.detect_from_indicators({"ADX": 30.0, "VWAP_Dev": -0.5})
        assert regime == MarketRegime.TRENDING_DOWN

    def test_trending_from_ema_fallback(self) -> None:
        up = self.detector.detect_from_indicators({"ADX": 28.0, "EMA_Fast": 24500.0, "EMA_Slow": 24400.0})
        assert up == MarketRegime.TRENDING_UP
        down = self.detector.detect_from_indicators({"ADX": 28.0, "EMA_Fast": 24400.0, "EMA_Slow": 24500.0})
        assert down == MarketRegime.TRENDING_DOWN

    def test_weak_adx_with_high_volatility(self) -> None:
        regime = self.detector.detect_from_indicators({"ADX": 15.0, "ATR": 600.0, "price": 24000.0})
        assert regime == MarketRegime.VOLATILE

    def test_weak_adx_low_volatility_ranging(self) -> None:
        regime = self.detector.detect_from_indicators({"ADX": 15.0, "ATR": 100.0, "price": 24000.0})
        assert regime == MarketRegime.RANGING

    def test_no_adx_but_indicators_present(self) -> None:
        regime = self.detector.detect_from_indicators({"VWAP_Dev": 0.1, "EMA_Fast": 1.0, "EMA_Slow": 2.0})
        assert regime == MarketRegime.RANGING

    def test_detect_empty_candles(self) -> None:
        assert self.detector.detect([]) == MarketRegime.UNKNOWN
