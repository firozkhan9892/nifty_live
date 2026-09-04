"""Price / return feature calculators.

All are pure, deterministic, and return one FeatureVector per candle.
"""

from __future__ import annotations

import numpy as np

from alpha.intelligence.features.calculators.base import FeatureCalculator
from alpha.intelligence.features.models import (
    FeatureGroup,
    FeatureSchema,
    FeatureVector,
)
from alpha.intelligence.market_data.models import Candle, TimeFrame

# ---------------------------------------------------------------------------
# LogReturnFeature
# ---------------------------------------------------------------------------


class LogReturnFeature(FeatureCalculator):
    """Log return over a configurable period.

    r_t = ln(close_t / close_{t-p})
    """

    def __init__(self, period: int = 1) -> None:
        self._period = period

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        closes = self._to_array(candles, "close")
        result: list[FeatureVector] = []
        for i in range(len(candles)):
            vec = FeatureVector(timestamp=candles[i].timestamp)
            if i < self._period:
                vec.features[self._name] = float("nan")
            else:
                val = float(np.log(closes[i] / closes[i - self._period]))
                vec.features[self._name] = val
            result.append(vec)
        return result

    @property
    def required_lookback(self) -> int:
        return self._period + 1

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def _name(self) -> str:
        return f"log_return_{self._period}"

    @property
    def feature_names(self) -> list[str]:
        return [self._name]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name=self._name,
                group=FeatureGroup.RETURN,
                description=f"Log return over {self._period} period(s)",
                unit="log_return",
                requires_lookback=self.required_lookback,
            )
        ]


# ---------------------------------------------------------------------------
# PercentReturnFeature
# ---------------------------------------------------------------------------


class PercentReturnFeature(FeatureCalculator):
    """Percentage return over a configurable period.

    r_t = (close_t / close_{t-p} - 1) * 100
    """

    def __init__(self, period: int = 1) -> None:
        self._period = period

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        closes = self._to_array(candles, "close")
        result: list[FeatureVector] = []
        for i in range(len(candles)):
            vec = FeatureVector(timestamp=candles[i].timestamp)
            if i < self._period:
                vec.features[self._name] = float("nan")
            else:
                val = float((closes[i] / closes[i - self._period] - 1.0) * 100.0)
                vec.features[self._name] = val
            result.append(vec)
        return result

    @property
    def required_lookback(self) -> int:
        return self._period + 1

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def _name(self) -> str:
        return f"pct_return_{self._period}"

    @property
    def feature_names(self) -> list[str]:
        return [self._name]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name=self._name,
                group=FeatureGroup.RETURN,
                description=f"Percentage return over {self._period} period(s)",
                unit="%",
                requires_lookback=self.required_lookback,
            )
        ]


# ---------------------------------------------------------------------------
# RollingReturnFeature  (mean return over a window)
# ---------------------------------------------------------------------------


class RollingReturnFeature(FeatureCalculator):
    """Rolling mean of percentage returns over a window.

    Useful for smoothed momentum estimates.
    """

    def __init__(self, window: int = 5) -> None:
        self._window = window

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        closes = self._to_array(candles, "close")
        result: list[FeatureVector] = []
        for i in range(len(candles)):
            vec = FeatureVector(timestamp=candles[i].timestamp)
            if i < self._window:
                vec.features[self._name] = float("nan")
            else:
                pct_returns = np.diff(closes[i - self._window : i + 1]) / closes[i - self._window : i]
                vec.features[self._name] = float(np.mean(pct_returns) * 100.0)
            result.append(vec)
        return result

    @property
    def required_lookback(self) -> int:
        return self._window + 1

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def _name(self) -> str:
        return f"rolling_return_{self._window}"

    @property
    def feature_names(self) -> list[str]:
        return [self._name]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name=self._name,
                group=FeatureGroup.RETURN,
                description=f"Rolling mean % return over {self._window} period(s)",
                unit="%",
                requires_lookback=self.required_lookback,
            )
        ]


# ---------------------------------------------------------------------------
# CandleBodyFeature
# ---------------------------------------------------------------------------


class CandleBodyFeature(FeatureCalculator):
    """Candle body (close - open) as a fraction of the range.

    body_frac_t = |close_t - open_t| / (high_t - low_t)   [0, 1]
    Produces two features:
        - candle_body_frac: absolute body / range
        - candle_is_bullish: 1.0 if close >= open else 0.0
    """

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        result: list[FeatureVector] = []
        for i, c in enumerate(candles):
            vec = FeatureVector(timestamp=c.timestamp)
            rng = c.high - c.low
            if rng > 0:
                vec.features["candle_body_frac"] = float(abs(c.close - c.open) / rng)
            else:
                vec.features["candle_body_frac"] = 0.0
            vec.features["candle_is_bullish"] = 1.0 if c.is_bullish else 0.0
            result.append(vec)
        return result

    @property
    def required_lookback(self) -> int:
        return 1

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def feature_names(self) -> list[str]:
        return ["candle_body_frac", "candle_is_bullish"]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name="candle_body_frac",
                group=FeatureGroup.PRICE,
                description="Absolute body / range fraction [0, 1]",
                min_value=0.0,
                max_value=1.0,
                unit="fraction",
                requires_lookback=1,
            ),
            FeatureSchema(
                name="candle_is_bullish",
                group=FeatureGroup.PRICE,
                description="1.0 if close >= open else 0.0",
                min_value=0.0,
                max_value=1.0,
                unit="binary",
                requires_lookback=1,
            ),
        ]


# ---------------------------------------------------------------------------
# CandleRangeFeature
# ---------------------------------------------------------------------------


class CandleRangeFeature(FeatureCalculator):
    """Candle range (high - low) and range as fraction of close.

    Produces:
        - candle_range_pts: high - low in absolute points
        - candle_range_pct: (high - low) / close * 100
    """

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        result: list[FeatureVector] = []
        for c in candles:
            vec = FeatureVector(timestamp=c.timestamp)
            rng = c.high - c.low
            vec.features["candle_range_pts"] = float(rng)
            if c.close > 0:
                vec.features["candle_range_pct"] = float(rng / c.close * 100.0)
            else:
                vec.features["candle_range_pct"] = float("nan")
            result.append(vec)
        return result

    @property
    def required_lookback(self) -> int:
        return 1

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def feature_names(self) -> list[str]:
        return ["candle_range_pts", "candle_range_pct"]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name="candle_range_pts",
                group=FeatureGroup.PRICE,
                description="High - low in absolute points",
                min_value=0.0,
                unit="points",
                requires_lookback=1,
            ),
            FeatureSchema(
                name="candle_range_pct",
                group=FeatureGroup.PRICE,
                description="(High - low) / close * 100",
                min_value=0.0,
                unit="%",
                requires_lookback=1,
            ),
        ]


# ---------------------------------------------------------------------------
# GapFeature
# ---------------------------------------------------------------------------


class GapFeature(FeatureCalculator):
    """Price gap between consecutive candles.

    gap_t = (open_t - close_{t-1}) / close_{t-1} * 100
    """

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        result: list[FeatureVector] = []
        prev_close: float | None = None
        for c in candles:
            vec = FeatureVector(timestamp=c.timestamp)
            if prev_close is not None and prev_close > 0:
                gap = (c.open - prev_close) / prev_close * 100.0
                vec.features["gap_pct"] = float(gap)
                vec.features["gap_up"] = 1.0 if gap > 0 else 0.0
            else:
                vec.features["gap_pct"] = float("nan")
                vec.features["gap_up"] = float("nan")
            prev_close = c.close
            result.append(vec)
        return result

    @property
    def required_lookback(self) -> int:
        return 2

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def feature_names(self) -> list[str]:
        return ["gap_pct", "gap_up"]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name="gap_pct",
                group=FeatureGroup.PRICE,
                description="Gap from previous close to current open, as % of prev close",
                unit="%",
                requires_lookback=2,
            ),
            FeatureSchema(
                name="gap_up",
                group=FeatureGroup.PRICE,
                description="1.0 if gap is positive else 0.0",
                min_value=0.0,
                max_value=1.0,
                unit="binary",
                requires_lookback=2,
            ),
        ]
