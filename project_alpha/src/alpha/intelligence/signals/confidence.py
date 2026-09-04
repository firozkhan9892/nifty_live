"""Confidence scoring engine.

Re-scores signal confidence based on market context indicators,
producing realistic confidence values that reflect actual trade quality.

Maximum Score = 100, distributed across 7 components:
  1. Trend Alignment     (20 pts)
  2. ADX Strength        (15 pts)
  3. Volume Confirmation (15 pts)
  4. RSI Quality         (10 pts)
  5. VWAP Confirmation   (10 pts)
  6. Pattern Quality     (20 pts)
  7. Risk/Reward         (10 pts)

Hard rules apply penalties/caps after component scoring.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from alpha.intelligence.market_data.models import Candle
from alpha.intelligence.signals.indicators import (
    adx as compute_adx,
    atr as compute_atr,
    ema as compute_ema,
    rsi as compute_rsi,
    vwap as compute_vwap,
    volume_average,
)
from alpha.intelligence.signals.scoring import ScoredSignal, SignalDirection


# ---------------------------------------------------------------------------
# Grade mapping
# ---------------------------------------------------------------------------

def confidence_grade(confidence: float) -> str:
    """Map confidence percentage to a letter grade."""
    if confidence >= 95:
        return "Elite"
    if confidence >= 90:
        return "A+"
    if confidence >= 85:
        return "A"
    if confidence >= 75:
        return "B"
    if confidence >= 65:
        return "C"
    return "D"


# ---------------------------------------------------------------------------
# Result dataclass
# ---------------------------------------------------------------------------

@dataclass
class ConfidenceResult:
    """Result of confidence re-scoring."""

    confidence: float
    grade: str
    components: dict[str, float] = field(default_factory=dict)
    adjustments: list[str] = field(default_factory=list)

    @classmethod
    def unchanged(cls, confidence: float) -> ConfidenceResult:
        """Return unchanged confidence when re-scoring is not possible."""
        return cls(
            confidence=confidence,
            grade=confidence_grade(confidence),
        )


# ---------------------------------------------------------------------------
# Engine
# ---------------------------------------------------------------------------

class ConfidenceScoringEngine:
    """Re-scores signal confidence based on market context indicators."""

    MIN_CANDLES = 15

    def score(
        self,
        signal: ScoredSignal,
        candles: list[Candle],
    ) -> ConfidenceResult:
        """Re-score a signal's confidence based on market indicators.

        If insufficient candle data is available, returns the original
        confidence unchanged.
        """
        if len(candles) < self.MIN_CANDLES:
            return ConfidenceResult.unchanged(signal.confidence)

        ind = self._compute_indicators(candles)
        components = self._score_components(signal, ind)
        total = sum(components.values())

        adjustments = self._apply_hard_rules(total, ind, signal)
        for adj_amount, adj_text in adjustments:
            total += adj_amount

        total = max(0.0, min(100.0, total))

        return ConfidenceResult(
            confidence=round(total, 1),
            grade=confidence_grade(total),
            components=components,
            adjustments=[t for _, t in adjustments],
        )

    # ------------------------------------------------------------------
    # Indicator computation
    # ------------------------------------------------------------------

    def _compute_indicators(self, candles: list[Candle]) -> dict[str, Any]:
        """Compute all indicators needed for confidence scoring."""
        close = np.array([c.close for c in candles], dtype=float)
        high = np.array([c.high for c in candles], dtype=float)
        low = np.array([c.low for c in candles], dtype=float)
        volume = np.array([c.volume for c in candles], dtype=float)

        ind: dict[str, Any] = {}

        # RSI
        rsi_arr = compute_rsi(close, 14)
        if not np.isnan(rsi_arr[-1]):
            ind["rsi"] = float(rsi_arr[-1])

        # ADX
        adx_arr = compute_adx(high, low, close, 14)
        if not np.isnan(adx_arr[-1]):
            ind["adx"] = float(adx_arr[-1])

        # EMA fast / slow
        ema_fast_arr = compute_ema(close, 12)
        ema_slow_arr = compute_ema(close, 26)
        if not np.isnan(ema_fast_arr[-1]) and not np.isnan(ema_slow_arr[-1]):
            ind["ema_fast"] = float(ema_fast_arr[-1])
            ind["ema_slow"] = float(ema_slow_arr[-1])

        # Higher-timeframe EMA (50-period proxy)
        ema_htf_arr = compute_ema(close, 50)
        if not np.isnan(ema_htf_arr[-1]):
            ind["ema_htf"] = float(ema_htf_arr[-1])

        # Volume ratio
        avg_vol = volume_average(volume, 20)
        if not np.isnan(avg_vol[-1]) and avg_vol[-1] > 0:
            ind["vol_ratio"] = float(volume[-1] / avg_vol[-1])

        # VWAP
        vwap_arr = compute_vwap(high, low, close, volume, period=None)
        if not np.isnan(vwap_arr[-1]):
            ind["vwap"] = float(vwap_arr[-1])
            ind["vwap_dev"] = float((close[-1] - vwap_arr[-1]) / vwap_arr[-1] * 100.0)

        # ATR
        atr_arr = compute_atr(high, low, close, 14)
        if not np.isnan(atr_arr[-1]):
            ind["atr"] = float(atr_arr[-1])
            ind["atr_pct"] = float(atr_arr[-1] / close[-1] * 100.0) if close[-1] > 0 else 0

        ind["price"] = float(close[-1])
        return ind

    # ------------------------------------------------------------------
    # Component scoring
    # ------------------------------------------------------------------

    def _score_components(
        self,
        signal: ScoredSignal,
        ind: dict[str, Any],
    ) -> dict[str, float]:
        """Score each confidence component independently."""
        is_buy = signal.direction == SignalDirection.BULLISH
        components: dict[str, float] = {}

        components["trend"] = self._score_trend(is_buy, ind)
        components["adx"] = self._score_adx(ind)
        components["volume"] = self._score_volume(ind)
        components["rsi"] = self._score_rsi(is_buy, ind)
        components["vwap"] = self._score_vwap(is_buy, ind)
        components["pattern"] = self._score_pattern(signal)
        components["risk_reward"] = self._score_risk_reward(ind)

        return components

    def _score_trend(self, is_buy: bool, ind: dict[str, Any]) -> float:
        """Trend Alignment (20 points)."""
        ema_fast = ind.get("ema_fast")
        ema_slow = ind.get("ema_slow")
        ema_htf = ind.get("ema_htf")
        price = ind.get("price")

        if ema_fast is None or ema_slow is None:
            return 0.0

        ema_aligned = (is_buy and ema_fast > ema_slow) or (not is_buy and ema_fast < ema_slow)
        price_aligned = (
            price is not None and
            ((is_buy and price > ema_fast) or (not is_buy and price < ema_fast))
        )
        htf_aligned = True
        if ema_htf is not None and price is not None:
            htf_aligned = (is_buy and price > ema_htf) or (not is_buy and price < ema_htf)

        if ema_aligned and price_aligned and htf_aligned:
            return 20.0
        if ema_aligned and price_aligned:
            return 15.0
        if ema_aligned:
            return 10.0
        if price_aligned:
            return 5.0
        return 0.0

    def _score_adx(self, ind: dict[str, Any]) -> float:
        """ADX Strength (15 points)."""
        adx_val = ind.get("adx")
        if adx_val is None:
            return 0.0
        if adx_val >= 35:
            return 15.0
        if adx_val >= 30:
            return 13.0
        if adx_val >= 25:
            return 10.0
        if adx_val >= 20:
            return 6.0
        return 0.0

    def _score_volume(self, ind: dict[str, Any]) -> float:
        """Volume Confirmation (15 points)."""
        vol_ratio = ind.get("vol_ratio")
        if vol_ratio is None:
            return 0.0
        if vol_ratio >= 2.0:
            return 15.0
        if vol_ratio >= 1.2:
            return 12.0
        if vol_ratio >= 0.8:
            return 8.0
        return 0.0

    def _score_rsi(self, is_buy: bool, ind: dict[str, Any]) -> float:
        """RSI Quality (10 points)."""
        rsi_val = ind.get("rsi")
        if rsi_val is None:
            return 0.0

        if is_buy:
            if rsi_val < 30:
                return 10.0
            if rsi_val < 40:
                return 8.0
            if rsi_val <= 55:
                return 5.0
            if rsi_val <= 70:
                return 2.0
            return 0.0
        else:
            if rsi_val > 70:
                return 10.0
            if rsi_val > 60:
                return 8.0
            if rsi_val >= 45:
                return 5.0
            if rsi_val >= 30:
                return 2.0
            return 0.0

    def _score_vwap(self, is_buy: bool, ind: dict[str, Any]) -> float:
        """VWAP Confirmation (10 points)."""
        vwap_dev = ind.get("vwap_dev")
        if vwap_dev is None:
            return 0.0

        correct_side = (is_buy and vwap_dev > 0) or (not is_buy and vwap_dev < 0)
        if correct_side and abs(vwap_dev) >= 0.1:
            return 10.0
        if abs(vwap_dev) < 0.1:
            return 5.0
        return 0.0

    def _score_pattern(self, signal: ScoredSignal) -> float:
        """Pattern Quality (20 points) — proxy via strategy raw confidence."""
        raw = signal.metadata.get("raw_confidence", signal.confidence)
        if raw >= 90:
            return 20.0
        if raw >= 75:
            return 16.0
        if raw >= 60:
            return 12.0
        if raw >= 40:
            return 8.0
        return 0.0

    def _score_risk_reward(self, ind: dict[str, Any]) -> float:
        """Risk/Reward (10 points) — estimated from ATR %."""
        atr_pct = ind.get("atr_pct")
        if atr_pct is None:
            return 0.0
        if atr_pct < 0.3:
            return 10.0
        if atr_pct < 0.5:
            return 8.0
        if atr_pct < 1.0:
            return 5.0
        return 0.0

    # ------------------------------------------------------------------
    # Hard rules
    # ------------------------------------------------------------------

    def _apply_hard_rules(
        self,
        total: float,
        ind: dict[str, Any],
        signal: ScoredSignal,
    ) -> list[tuple[float, str]]:
        """Apply hard penalty/cap rules after component scoring.

        Returns list of (adjustment_amount, human_reason) tuples.
        """
        adjustments: list[tuple[float, str]] = []

        adx_val = ind.get("adx")
        rsi_val = ind.get("rsi")
        vol_ratio = ind.get("vol_ratio")
        ema_fast = ind.get("ema_fast")
        ema_slow = ind.get("ema_slow")
        ema_htf = ind.get("ema_htf")
        price = ind.get("price")
        is_buy = signal.direction == SignalDirection.BULLISH

        # Rule 3: Low volume penalty
        if vol_ratio is not None and vol_ratio < 0.8:
            adjustments.append((-10.0, "Low volume penalty"))

        # Rule 4: HTF conflict penalty
        if ema_htf is not None and price is not None:
            htf_ok = (is_buy and price > ema_htf) or (not is_buy and price < ema_htf)
            if not htf_ok:
                adjustments.append((-15.0, "Higher timeframe disagrees"))

        # Rule 5: EMA conflict penalty
        if ema_fast is not None and ema_slow is not None:
            ema_ok = (is_buy and ema_fast > ema_slow) or (not is_buy and ema_fast < ema_slow)
            if not ema_ok:
                adjustments.append((-10.0, "EMA trend conflicts"))

        # Compute post-adjustment total for cap rules
        adj_total = total + sum(a for a, _ in adjustments)

        # Rule 1: ADX < 20 caps at 85
        if adx_val is not None and adx_val < 20 and adj_total > 85:
            cap_amount = 85.0 - adj_total
            adjustments.append((cap_amount, "Weak ADX capped confidence at 85%"))

        # Rule 6: Weak pattern caps at 75
        raw = signal.metadata.get("raw_confidence", signal.confidence)
        if raw < 40 and adj_total > 75:
            cap_amount = 75.0 - adj_total
            adjustments.append((cap_amount, "Weak pattern capped confidence at 75%"))

        return adjustments
