"""Market structure feature calculators.

Identifies swing points, trend strength, and distance from key levels.
All features are computed from OHLC data without future information.
"""

from __future__ import annotations

import numpy as np

from alpha.intelligence.features.calculators.base import FeatureCalculator
from alpha.intelligence.features.exceptions import FeatureCalculationError
from alpha.intelligence.features.models import (
    FeatureGroup,
    FeatureSchema,
    FeatureVector,
)
from alpha.intelligence.market_data.models import Candle, TimeFrame
from alpha.intelligence.signals.exceptions import IndicatorCalculationError
from alpha.intelligence.signals.indicators import sma


def _group_by_day(candles: list[Candle]) -> dict:
    """Group candles by date."""
    from collections import defaultdict
    days = defaultdict(list)
    for c in candles:
        days[c.timestamp.date()].append(c)
    return {d: sorted(v, key=lambda x: x.timestamp) for d, v in days.items()}


# ---------------------------------------------------------------------------
# PreviousDayHighLowFeature
# ---------------------------------------------------------------------------


class PreviousDayHighLowFeature(FeatureCalculator):
    """Previous day high/low levels for intraday candles.

    Produces:
        - prev_day_high: Previous trading day's high
        - prev_day_low: Previous trading day's low
        - prev_day_range: High - Low
        - dist_from_prev_high_pct: % distance from previous day high
        - dist_from_prev_low_pct: % distance from previous day low
    """

    def __init__(self) -> None:
        pass

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        if not candles:
            return []

        days = _group_by_day(candles)
        sorted_dates = sorted(days.keys())

        # Compute daily high/low
        daily_hl = {}
        for d in sorted_dates:
            day_candles = days[d]
            daily_hl[d] = {
                "high": max(c.high for c in day_candles),
                "low": min(c.low for c in day_candles),
            }

        result = []
        prev_hl = None
        for d in sorted_dates:
            day_candles = days[d]
            if prev_hl is not None:
                prev_high = prev_hl["high"]
                prev_low = prev_hl["low"]
                prev_range = prev_high - prev_low
            else:
                prev_high = prev_low = prev_range = float("nan")

            for c in day_candles:
                vec = FeatureVector(timestamp=c.timestamp)
                vec.features["prev_day_high"] = prev_high
                vec.features["prev_day_low"] = prev_low
                vec.features["prev_day_range"] = prev_range
                if prev_high > 0:
                    vec.features["dist_from_prev_high_pct"] = (c.close - prev_high) / prev_high * 100.0
                else:
                    vec.features["dist_from_prev_high_pct"] = float("nan")
                if prev_low > 0:
                    vec.features["dist_from_prev_low_pct"] = (c.close - prev_low) / prev_low * 100.0
                else:
                    vec.features["dist_from_prev_low_pct"] = float("nan")
                result.append(vec)

            prev_hl = daily_hl[d]

        return result

    @property
    def required_lookback(self) -> int:
        return 2  # Need at least 2 days

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return [TimeFrame.M1, TimeFrame.M5, TimeFrame.M15, TimeFrame.H1]

    @property
    def feature_names(self) -> list[str]:
        return [
            "prev_day_high",
            "prev_day_low",
            "prev_day_range",
            "dist_from_prev_high_pct",
            "dist_from_prev_low_pct",
        ]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name="prev_day_high",
                group=FeatureGroup.MARKET_STRUCTURE,
                description="Previous trading day high",
                unit="price",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name="prev_day_low",
                group=FeatureGroup.MARKET_STRUCTURE,
                description="Previous trading day low",
                unit="price",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name="prev_day_range",
                group=FeatureGroup.MARKET_STRUCTURE,
                description="Previous day range (high - low)",
                unit="price",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name="dist_from_prev_high_pct",
                group=FeatureGroup.MARKET_STRUCTURE,
                description="% distance from previous day high",
                unit="%",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name="dist_from_prev_low_pct",
                group=FeatureGroup.MARKET_STRUCTURE,
                description="% distance from previous day low",
                unit="%",
                requires_lookback=self.required_lookback,
            ),
        ]

# ---------------------------------------------------------------------------
# HigherHighLowerLowFeature
# ---------------------------------------------------------------------------


class HigherHighLowerLowFeature(FeatureCalculator):
    """Classifies swing structure over a rolling window.

    Produces:
        - is_higher_high: close is the highest in the lookback window
        - is_lower_low: close is the lowest in the lookback window
        - swing_up: 1 if higher high above previous high, else 0
        - swing_down: 1 if lower low below previous low, else 0
    """

    def __init__(self, lookback: int = 5) -> None:
        self._lookback = lookback

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        highs = self._to_array(candles, "high")
        lows = self._to_array(candles, "low")
        result: list[FeatureVector] = []
        for i, c in enumerate(candles):
            vec = FeatureVector(timestamp=c.timestamp)
            if i < self._lookback:
                vec.features["is_higher_high"] = float("nan")
                vec.features["is_lower_low"] = float("nan")
                vec.features["swing_up"] = float("nan")
                vec.features["swing_down"] = float("nan")
            else:
                window_high = np.max(highs[i - self._lookback + 1 : i + 1])
                window_low = np.min(lows[i - self._lookback + 1 : i + 1])
                prev_high = np.max(highs[i - self._lookback : i])
                prev_low = np.min(lows[i - self._lookback : i])

                vec.features["is_higher_high"] = 1.0 if highs[i] == window_high else 0.0
                vec.features["is_lower_low"] = 1.0 if lows[i] == window_low else 0.0
                vec.features["swing_up"] = 1.0 if highs[i] > prev_high else 0.0
                vec.features["swing_down"] = 1.0 if lows[i] < prev_low else 0.0
            result.append(vec)
        return result

    @property
    def required_lookback(self) -> int:
        return self._lookback + 1

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def feature_names(self) -> list[str]:
        return ["is_higher_high", "is_lower_low", "swing_up", "swing_down"]

    @property
    def schemas(self) -> list[FeatureSchema]:
        n = self._lookback
        return [
            FeatureSchema(name="is_higher_high", group=FeatureGroup.MARKET_STRUCTURE,
                          description=f"Close is highest in {n}-bar window", min_value=0.0, max_value=1.0,
                          unit="binary", requires_lookback=self.required_lookback),
            FeatureSchema(name="is_lower_low", group=FeatureGroup.MARKET_STRUCTURE,
                          description=f"Low is lowest in {n}-bar window", min_value=0.0, max_value=1.0,
                          unit="binary", requires_lookback=self.required_lookback),
            FeatureSchema(name="swing_up", group=FeatureGroup.MARKET_STRUCTURE,
                          description=f"High > highest high in prior {n} bars", min_value=0.0, max_value=1.0,
                          unit="binary", requires_lookback=self.required_lookback),
            FeatureSchema(name="swing_down", group=FeatureGroup.MARKET_STRUCTURE,
                          description=f"Low < lowest low in prior {n} bars", min_value=0.0, max_value=1.0,
                          unit="binary", requires_lookback=self.required_lookback),
        ]


# ---------------------------------------------------------------------------
# TrendStrengthFeature
# ---------------------------------------------------------------------------


class TrendStrengthFeature(FeatureCalculator):
    """Simple trend strength estimate using ADX-style logic.

    +DI = 100 * EMA(high - prev_high > 0 ...) / ATR
    -DI = 100 * EMA(prev_low - low > 0 ...) / ATR
    trend_strength = abs(+DI - -DI)  [0..100]

    Also includes a simpler trend_strength_ma: (close / SMA(close)) - 1
    """

    def __init__(self, period: int = 14) -> None:
        self._period = period

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        close = self._to_array(candles, "close")

        # Trend via SMA distance
        from alpha.intelligence.signals.indicators import sma
        try:
            sma_close = sma(close, self._period)
        except IndicatorCalculationError:
            name = f"trend_strength_ma_{self._period}"
            return [FeatureVector(timestamp=c.timestamp, features={name: float("nan")}) for c in candles]
        except Exception as e:
            raise FeatureCalculationError(f"Trend SMA failed: {e}") from e

        result: list[FeatureVector] = []
        for i, c in enumerate(candles):
            vec = FeatureVector(timestamp=c.timestamp)
            if np.isnan(sma_close[i]) or sma_close[i] == 0:
                vec.features[f"trend_strength_ma_{self._period}"] = float("nan")
            else:
                vec.features[f"trend_strength_ma_{self._period}"] = float(
                    (close[i] / sma_close[i] - 1.0) * 100.0
                )
            result.append(vec)
        return result

    @property
    def required_lookback(self) -> int:
        return self._period + 1

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def feature_names(self) -> list[str]:
        return [f"trend_strength_ma_{self._period}"]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name=f"trend_strength_ma_{self._period}",
                group=FeatureGroup.MARKET_STRUCTURE,
                description=f"Distance of close from SMA({self._period}) as %",
                unit="%",
                requires_lookback=self.required_lookback,
            )
        ]


# ---------------------------------------------------------------------------
# BreakoutDistanceFeature
# ---------------------------------------------------------------------------


class BreakoutDistanceFeature(FeatureCalculator):
    """Distance from recent high/low (breakout proximity).

    Features:
        - dist_from_high_{lb}: % distance from the highest high in lookback
        - dist_from_low_{lb}: % distance from the lowest low in lookback
    Positive values mean price is above the reference level.
    """

    def __init__(self, lookback: int = 20) -> None:
        self._lookback = lookback

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        high = self._to_array(candles, "high")
        low = self._to_array(candles, "low")
        close = self._to_array(candles, "close")
        result: list[FeatureVector] = []
        for i, c in enumerate(candles):
            vec = FeatureVector(timestamp=c.timestamp)
            high_name = f"dist_from_high_{self._lookback}"
            low_name = f"dist_from_low_{self._lookback}"
            if i < self._lookback:
                vec.features[high_name] = float("nan")
                vec.features[low_name] = float("nan")
            else:
                highest_high = np.max(high[i - self._lookback + 1 : i + 1])
                lowest_low = np.min(low[i - self._lookback + 1 : i + 1])
                if highest_high > 0:
                    vec.features[high_name] = float((close[i] - highest_high) / highest_high * 100.0)
                else:
                    vec.features[high_name] = float("nan")
                if lowest_low > 0:
                    vec.features[low_name] = float((close[i] - lowest_low) / lowest_low * 100.0)
                else:
                    vec.features[low_name] = float("nan")
            result.append(vec)
        return result

    @property
    def required_lookback(self) -> int:
        return self._lookback + 1

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def feature_names(self) -> list[str]:
        return [f"dist_from_high_{self._lookback}", f"dist_from_low_{self._lookback}"]

    @property
    def schemas(self) -> list[FeatureSchema]:
        lb = self._lookback
        return [
            FeatureSchema(
                name=f"dist_from_high_{lb}",
                group=FeatureGroup.MARKET_STRUCTURE,
                description=f"% distance of close from highest high in {lb} bars",
                unit="%",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name=f"dist_from_low_{lb}",
                group=FeatureGroup.MARKET_STRUCTURE,
                description=f"% distance of close from lowest low in {lb} bars",
                unit="%",
                requires_lookback=self.required_lookback,
            ),
        ]


# ---------------------------------------------------------------------------
# SupportResistanceDistanceFeature
# ---------------------------------------------------------------------------


class SupportResistanceDistanceFeature(FeatureCalculator):
    """Rolling support/resistance levels from pivot detection.

    For each bar, support and resistance are derived from local pivot lows
    and pivot highs inside a rolling window of ``lookback`` bars ending at
    the previous bar. Only candles at or before the current bar are used,
    so there is no look-ahead: the current bar's high/low is never used to
    build its own level.

    If no pivot exists in the window the highest high / lowest low of the
    window are used as fallback levels.

    Produces:
        - sr_band_width_{lb}: resistance - support in points
        - sr_support_dist_{lb}: % distance of close from support
        - sr_resistance_dist_{lb}: % distance of close from resistance
    """

    def __init__(self, lookback: int = 50) -> None:
        self._lookback = lookback

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        high = self._to_array(candles, "high")
        low = self._to_array(candles, "low")
        close = self._to_array(candles, "close")
        lb = self._lookback
        band_name = f"sr_band_width_{lb}"
        support_name = f"sr_support_dist_{lb}"
        resistance_name = f"sr_resistance_dist_{lb}"

        result: list[FeatureVector] = []
        for i, c in enumerate(candles):
            vec = FeatureVector(timestamp=c.timestamp)
            if i < lb:
                vec.features[band_name] = float("nan")
                vec.features[support_name] = float("nan")
                vec.features[resistance_name] = float("nan")
                result.append(vec)
                continue

            window_start = i - lb + 1
            piv_highs, piv_lows = self._window_pivots(high, low, window_start, i - 1)

            if piv_highs:
                resistance = float(np.max(piv_highs))
            else:
                resistance = float(np.max(high[window_start:i]))
            if piv_lows:
                support = float(np.min(piv_lows))
            else:
                support = float(np.min(low[window_start:i]))

            vec.features[band_name] = float(resistance - support)
            if support > 0:
                vec.features[support_name] = float((close[i] - support) / support * 100.0)
            else:
                vec.features[support_name] = float("nan")
            if resistance > 0:
                vec.features[resistance_name] = float((close[i] - resistance) / resistance * 100.0)
            else:
                vec.features[resistance_name] = float("nan")
            result.append(vec)
        return result

    @staticmethod
    def _window_pivots(high: np.ndarray, low: np.ndarray, start: int, end: int) -> tuple[list[float], list[float]]:
        """Return pivot highs and pivot lows strictly inside ``[start, end]``.

        A pivot high at ``j`` is a local max relative to its available
        neighbours; a pivot low is a local min. Boundary bars are compared
        only against their in-window neighbour.
        """
        piv_highs: list[float] = []
        piv_lows: list[float] = []
        for j in range(start, end + 1):
            if (j <= start or high[j] >= high[j - 1]) and (j >= end or high[j] >= high[j + 1]):
                piv_highs.append(float(high[j]))
            if (j <= start or low[j] <= low[j - 1]) and (j >= end or low[j] <= low[j + 1]):
                piv_lows.append(float(low[j]))
        return piv_highs, piv_lows

    @property
    def required_lookback(self) -> int:
        return self._lookback + 1

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def feature_names(self) -> list[str]:
        return [
            f"sr_band_width_{self._lookback}",
            f"sr_support_dist_{self._lookback}",
            f"sr_resistance_dist_{self._lookback}",
        ]

    @property
    def schemas(self) -> list[FeatureSchema]:
        lb = self._lookback
        return [
            FeatureSchema(
                name=f"sr_band_width_{lb}",
                group=FeatureGroup.MARKET_STRUCTURE,
                description=f"S/R band width over {lb} bars",
                unit="points",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name=f"sr_support_dist_{lb}",
                group=FeatureGroup.MARKET_STRUCTURE,
                description=f"% distance of close from nearest support over {lb} bars",
                unit="%",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name=f"sr_resistance_dist_{lb}",
                group=FeatureGroup.MARKET_STRUCTURE,
                description=f"% distance of close from nearest resistance over {lb} bars",
                unit="%",
                requires_lookback=self.required_lookback,
            ),
        ]


# ---------------------------------------------------------------------------
# OpeningRangeBreakoutFeature
# ---------------------------------------------------------------------------


_TIMEFRAME_MINUTES = {
    TimeFrame.M1: 1,
    TimeFrame.M5: 5,
    TimeFrame.M15: 15,
    TimeFrame.M30: 30,
    TimeFrame.H1: 60,
    TimeFrame.H2: 120,
    TimeFrame.D1: 390,
}


def _timeframe_minutes(interval: TimeFrame) -> int:
    return _TIMEFRAME_MINUTES.get(interval, 5)


class OpeningRangeBreakoutFeature(FeatureCalculator):
    """Opening range breakout features for intraday timeframes.

    The opening range is the first *opening_minutes* of the trading day
    (default 15 minutes). For each candle after the range completes:

    Produces:
        - opening_range_high: High of the opening range bars
        - opening_range_low: Low of the opening range bars
        - opening_range_size: High - Low of the opening range
        - breakout_above_or: 1.0 if close > opening_range_high else 0.0
        - breakout_below_or: 1.0 if close < opening_range_low else 0.0
        - distance_from_or_high_pct: % distance from opening range high
        - distance_from_or_low_pct: % distance from opening range low
    """

    def __init__(self, opening_minutes: int = 15) -> None:
        self._opening_minutes = opening_minutes

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        if not candles:
            return []

        # Determine how many candles make up the opening range window.
        tf_min = _timeframe_minutes(candles[0].interval)
        or_bars = max(1, int(np.ceil(self._opening_minutes / tf_min)))

        # Group candles by date so we find each day's opening.
        from collections import defaultdict

        day_indices: dict = defaultdict(list)
        for idx, c in enumerate(candles):
            day_indices[c.timestamp.date()].append(idx)

        sorted_dates = sorted(day_indices.keys())

        result: list[FeatureVector] = []
        pending: dict[int, float] = {}  # idx -> NaN placeholder until OR closes

        for d in sorted_dates:
            idxs = day_indices[d]
            or_slice = idxs[:or_bars]

            if len(or_slice) < or_bars:
                # Not enough candles to complete the opening range for this day
                for i in idxs:
                    pending[i] = float("nan")
                continue

            or_high = max(candles[i].high for i in or_slice)
            or_low = min(candles[i].low for i in or_slice)
            or_size = or_high - or_low

            # The opening range candles themselves get NaN (range not yet closed)
            for i in or_slice:
                pending[i] = float("nan")

            # Candles after the opening range
            for i in idxs[or_bars:]:
                close = candles[i].close
                vec = FeatureVector(timestamp=candles[i].timestamp)
                vec.features["opening_range_high"] = or_high
                vec.features["opening_range_low"] = or_low
                vec.features["opening_range_size"] = or_size
                vec.features["breakout_above_or"] = 1.0 if close > or_high else 0.0
                vec.features["breakout_below_or"] = 1.0 if close < or_low else 0.0
                if or_high != 0:
                    vec.features["distance_from_or_high_pct"] = (close - or_high) / or_high * 100.0
                else:
                    vec.features["distance_from_or_high_pct"] = float("nan")
                if or_low != 0:
                    vec.features["distance_from_or_low_pct"] = (close - or_low) / or_low * 100.0
                else:
                    vec.features["distance_from_or_low_pct"] = float("nan")
                result.append((i, vec))

        # Build full-length result aligned to input order
        result_map = {i: v for i, v in result}
        final: list[FeatureVector] = []
        for i, c in enumerate(candles):
            vec = result_map.get(i)
            if vec is not None:
                final.append(vec)
            else:
                nan_vec = FeatureVector(timestamp=c.timestamp)
                nan_vec.features["opening_range_high"] = float("nan")
                nan_vec.features["opening_range_low"] = float("nan")
                nan_vec.features["opening_range_size"] = float("nan")
                nan_vec.features["breakout_above_or"] = float("nan")
                nan_vec.features["breakout_below_or"] = float("nan")
                nan_vec.features["distance_from_or_high_pct"] = float("nan")
                nan_vec.features["distance_from_or_low_pct"] = float("nan")
                final.append(nan_vec)

        return final

    @property
    def required_lookback(self) -> int:
        tf_min = _timeframe_minutes(TimeFrame.M1)
        return max(1, int(np.ceil(self._opening_minutes / tf_min)))

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return [TimeFrame.M1, TimeFrame.M5, TimeFrame.M15]

    @property
    def feature_names(self) -> list[str]:
        return [
            "opening_range_high",
            "opening_range_low",
            "opening_range_size",
            "breakout_above_or",
            "breakout_below_or",
            "distance_from_or_high_pct",
            "distance_from_or_low_pct",
        ]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name="opening_range_high",
                group=FeatureGroup.MARKET_STRUCTURE,
                description=f"Opening range high ({self._opening_minutes} min window)",
                unit="price",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name="opening_range_low",
                group=FeatureGroup.MARKET_STRUCTURE,
                description=f"Opening range low ({self._opening_minutes} min window)",
                unit="price",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name="opening_range_size",
                group=FeatureGroup.MARKET_STRUCTURE,
                description=f"Opening range size ({self._opening_minutes} min window)",
                unit="price",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name="breakout_above_or",
                group=FeatureGroup.MARKET_STRUCTURE,
                description="1.0 if close above opening range high, else 0.0",
                min_value=0.0,
                max_value=1.0,
                unit="binary",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name="breakout_below_or",
                group=FeatureGroup.MARKET_STRUCTURE,
                description="1.0 if close below opening range low, else 0.0",
                min_value=0.0,
                max_value=1.0,
                unit="binary",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name="distance_from_or_high_pct",
                group=FeatureGroup.MARKET_STRUCTURE,
                description="% distance from opening range high",
                unit="%",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name="distance_from_or_low_pct",
                group=FeatureGroup.MARKET_STRUCTURE,
                description="% distance from opening range low",
                unit="%",
                requires_lookback=self.required_lookback,
            ),
        ]
