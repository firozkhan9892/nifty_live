"""Market regime detection interface and default implementation.

``RegimeDetector`` is the interface used by the evidence journal to tag
every signal with the regime it was generated under.  The default
``IndicatorRegimeDetector`` classifies from the existing indicator
snapshot (ADX / VWAP deviation / ATR / EMA alignment) so the runner can
tag signals with zero extra market data, while still exposing a
candle-based ``detect()`` entry point.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from alpha.evidence.models import MarketRegime


class RegimeDetector(ABC):
    """Interface for detecting the market regime of a signal's context."""

    @abstractmethod
    def detect_from_indicators(self, indicators: dict[str, Any]) -> MarketRegime:
        """Classify regime from an indicator snapshot (see runner snapshot)."""

    @abstractmethod
    def detect(self, candles: list[Any]) -> MarketRegime:
        """Classify regime directly from a candle series."""


class IndicatorRegimeDetector(RegimeDetector):
    """Rule-based regime detection from ADX / VWAP / ATR / EMA indicators.

    Classification priority:
        1. Strong trend (ADX >= threshold) → trending up/down
           (direction from VWAP deviation, else EMA alignment)
        2. Elevated volatility (ATR % of price) → volatile
        3. Otherwise → ranging
        4. No usable indicator → unknown
    """

    def __init__(
        self,
        adx_trend_threshold: float = 25.0,
        vwap_dev_threshold: float = 0.2,
        volatility_atr_pct: float = 2.0,
    ) -> None:
        self._adx_trend_threshold = adx_trend_threshold
        self._vwap_dev_threshold = vwap_dev_threshold
        self._volatility_atr_pct = volatility_atr_pct

    def detect_from_indicators(self, indicators: dict[str, Any]) -> MarketRegime:
        """Classify regime from an indicator snapshot."""
        indicators = indicators or {}
        adx_val = indicators.get("ADX")
        vwap_dev = indicators.get("VWAP_Dev")
        ema_fast = indicators.get("EMA_Fast")
        ema_slow = indicators.get("EMA_Slow")
        atr_val = indicators.get("ATR")
        price = indicators.get("price") or indicators.get("last_price")

        if adx_val is None and vwap_dev is None and ema_fast is None:
            return MarketRegime.UNKNOWN

        if adx_val is not None and adx_val >= self._adx_trend_threshold:
            if vwap_dev is not None and abs(vwap_dev) >= self._vwap_dev_threshold:
                return MarketRegime.TRENDING_UP if vwap_dev > 0 else MarketRegime.TRENDING_DOWN
            if ema_fast is not None and ema_slow is not None:
                return MarketRegime.TRENDING_UP if ema_fast > ema_slow else MarketRegime.TRENDING_DOWN
            return MarketRegime.TRENDING_UP if (vwap_dev or 0) >= 0 else MarketRegime.TRENDING_DOWN

        if atr_val is not None and price:
            atr_pct = (atr_val / price) * 100.0 if price > 0 else 0.0
            if atr_pct >= self._volatility_atr_pct:
                return MarketRegime.VOLATILE

        return MarketRegime.RANGING

    def detect(self, candles: list[Any]) -> MarketRegime:
        """Classify regime directly from a candle series."""
        if not candles:
            return MarketRegime.UNKNOWN
        try:
            import numpy as np

            close = np.array([c.close for c in candles], dtype=np.float64)
            high = np.array([c.high for c in candles], dtype=np.float64)
            low = np.array([c.low for c in candles], dtype=np.float64)
            vol = np.array([c.volume for c in candles], dtype=np.float64)
        except (TypeError, ValueError, AttributeError):
            return MarketRegime.UNKNOWN

        from alpha.intelligence.signals.indicators import adx, atr, ema, vwap

        indicators: dict[str, Any] = {}
        indicators["price"] = float(close[-1])

        if len(close) >= 16:
            try:
                adx_vals = adx(high, low, close, 14)
                if not np.isnan(adx_vals[-1]):
                    indicators["ADX"] = float(adx_vals[-1])
            except (TypeError, ValueError):
                pass
            try:
                atr_vals = atr(high, low, close, 14)
                if not np.isnan(atr_vals[-1]):
                    indicators["ATR"] = float(atr_vals[-1])
            except (TypeError, ValueError):
                pass

        if len(close) >= 1:
            try:
                vwap_vals = vwap(high, low, close, vol)
                last_vwap = vwap_vals[-1]
                if not np.isnan(last_vwap) and last_vwap > 0:
                    indicators["VWAP_Dev"] = (
                        (float(close[-1]) - float(last_vwap)) / float(last_vwap) * 100.0
                    )
            except (TypeError, ValueError):
                pass

        if len(close) >= 27:
            try:
                fast = ema(close, 12)
                slow = ema(close, 26)
                if not np.isnan(fast[-1]) and not np.isnan(slow[-1]):
                    indicators["EMA_Fast"] = float(fast[-1])
                    indicators["EMA_Slow"] = float(slow[-1])
            except (TypeError, ValueError):
                pass

        return self.detect_from_indicators(indicators)
