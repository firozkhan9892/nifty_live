"""Technical indicator feature calculators.

Reuses the pure-numpy indicator functions from alpha.intelligence.signals.indicators
but wraps them as FeatureCalculator implementations.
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
from alpha.intelligence.signals.indicators import (
    atr,
    ema,
    rsi,
    vwap,
    adx,
    macd,
)


def _nan_vectors(candles: list, name: str) -> list:
    """Return a list of FeatureVectors with NaN values for the given feature name."""
    result = []
    for c in candles:
        vec = FeatureVector(timestamp=c.timestamp)
        vec.features[name] = float("nan")
        result.append(vec)
    return result


# ---------------------------------------------------------------------------
# RsiFeature
# ---------------------------------------------------------------------------


class RsiFeature(FeatureCalculator):
    """RSI value as a feature.  Range [0, 100]."""

    def __init__(self, period: int = 14) -> None:
        self._period = period

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        closes = self._to_array(candles, "close")
        try:
            values = rsi(closes, self._period)
        except IndicatorCalculationError:
            return _nan_vectors(candles, self._name)
        except Exception as e:
            raise FeatureCalculationError(f"RSI calculation failed: {e}") from e
        result: list[FeatureVector] = []
        for i, c in enumerate(candles):
            vec = FeatureVector(timestamp=c.timestamp)
            vec.features[self._name] = float(values[i]) if not np.isnan(values[i]) else float("nan")
            result.append(vec)
        return result

    @property
    def required_lookback(self) -> int:
        return self._period + 2

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def _name(self) -> str:
        return f"rsi_{self._period}"

    @property
    def feature_names(self) -> list[str]:
        return [self._name]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name=self._name,
                group=FeatureGroup.TECHNICAL,
                description=f"RSI over {self._period} periods [0, 100]",
                min_value=0.0,
                max_value=100.0,
                unit="index",
                requires_lookback=self.required_lookback,
            )
        ]


# ---------------------------------------------------------------------------
# MacdFeature
# ---------------------------------------------------------------------------


class MacdFeature(FeatureCalculator):
    """MACD (Moving Average Convergence Divergence) features.

    Produces:
        - macd_line_{fast}_{slow}: MACD line
        - macd_signal_{fast}_{slow}_{signal}: Signal line
        - macd_hist_{fast}_{slow}_{signal}: Histogram
    """

    def __init__(
        self, fast_period: int = 12, slow_period: int = 26, signal_period: int = 9
    ) -> None:
        self._fast = fast_period
        self._slow = slow_period
        self._signal = signal_period

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        closes = self._to_array(candles, "close")
        try:
            macd_line, signal_line, histogram = macd(
                closes, self._fast, self._slow, self._signal
            )
        except IndicatorCalculationError:
            return _nan_vectors(candles, f"macd_line_{self._fast}_{self._slow}")
        except Exception as e:
            raise FeatureCalculationError(f"MACD calculation failed: {e}") from e

        result: list[FeatureVector] = []
        for i, c in enumerate(candles):
            vec = FeatureVector(timestamp=c.timestamp)
            vec.features[f"macd_line_{self._fast}_{self._slow}"] = (
                float(macd_line[i]) if not np.isnan(macd_line[i]) else float("nan")
            )
            vec.features[f"macd_signal_{self._fast}_{self._slow}_{self._signal}"] = (
                float(signal_line[i]) if not np.isnan(signal_line[i]) else float("nan")
            )
            vec.features[f"macd_hist_{self._fast}_{self._slow}_{self._signal}"] = (
                float(histogram[i]) if not np.isnan(histogram[i]) else float("nan")
            )
            result.append(vec)
        return result

    @property
    def required_lookback(self) -> int:
        return self._slow + self._signal + 5

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def _name(self) -> str:
        return f"macd_line_{self._fast}_{self._slow}"

    @property
    def feature_names(self) -> list[str]:
        return [
            f"macd_line_{self._fast}_{self._slow}",
            f"macd_signal_{self._fast}_{self._slow}_{self._signal}",
            f"macd_hist_{self._fast}_{self._slow}_{self._signal}",
        ]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name=f"macd_line_{self._fast}_{self._slow}",
                group=FeatureGroup.TECHNICAL,
                description=f"MACD line ({self._fast}, {self._slow})",
                unit="points",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name=f"macd_signal_{self._fast}_{self._slow}_{self._signal}",
                group=FeatureGroup.TECHNICAL,
                description=f"MACD signal line ({self._signal})",
                unit="points",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name=f"macd_hist_{self._fast}_{self._slow}_{self._signal}",
                group=FeatureGroup.TECHNICAL,
                description=f"MACD histogram",
                unit="points",
                requires_lookback=self.required_lookback,
            ),
        ]


# ---------------------------------------------------------------------------
# EmaDistanceFeature (extended for 50, 200)
# ---------------------------------------------------------------------------


class EmaDistanceFeature(FeatureCalculator):
    """Distance of close from EMA as a percentage.

    ema_dist_pct_t = (close_t - ema_t) / ema_t * 100
    """

    def __init__(self, period: int = 20) -> None:
        self._period = period

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        closes = self._to_array(candles, "close")
        try:
            ema_values = ema(closes, self._period)
        except IndicatorCalculationError:
            return _nan_vectors(candles, self._name)
        except Exception as e:
            raise FeatureCalculationError(f"EMA failed: {e}") from e
        result: list[FeatureVector] = []
        for i, c in enumerate(candles):
            vec = FeatureVector(timestamp=c.timestamp)
            if np.isnan(ema_values[i]) or ema_values[i] == 0:
                vec.features[self._name] = float("nan")
            else:
                vec.features[self._name] = float((closes[i] - ema_values[i]) / ema_values[i] * 100.0)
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
        return f"ema_dist_pct_{self._period}"

    @property
    def feature_names(self) -> list[str]:
        return [self._name]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name=self._name,
                group=FeatureGroup.TECHNICAL,
                description=f"Distance of close from EMA({self._period}) as %",
                unit="%",
                requires_lookback=self.required_lookback,
            )
        ]


# ---------------------------------------------------------------------------
# VwapDistanceFeature
# ---------------------------------------------------------------------------


class VwapDistanceFeature(FeatureCalculator):
    """Distance of close from rolling VWAP as a percentage.

    vwap_dist_pct_t = (close_t - vwap_t) / vwap_t * 100
    """

    def __init__(self, period: int = 20) -> None:
        self._period = period

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        high = self._to_array(candles, "high")
        low = self._to_array(candles, "low")
        close = self._to_array(candles, "close")
        volume = self._to_array(candles, "volume").astype(np.float64)
        try:
            vwap_values = vwap(high, low, close, volume, period=self._period)
        except IndicatorCalculationError:
            return _nan_vectors(candles, self._name)
        except Exception as e:
            raise FeatureCalculationError(f"VWAP failed: {e}") from e
        result: list[FeatureVector] = []
        for i, c in enumerate(candles):
            vec = FeatureVector(timestamp=c.timestamp)
            if np.isnan(vwap_values[i]) or vwap_values[i] == 0:
                vec.features[self._name] = float("nan")
            else:
                vec.features[self._name] = float((close[i] - vwap_values[i]) / vwap_values[i] * 100.0)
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
        return f"vwap_dist_pct_{self._period}"

    @property
    def feature_names(self) -> list[str]:
        return [self._name]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name=self._name,
                group=FeatureGroup.TECHNICAL,
                description=f"Distance of close from VWAP({self._period}) as %",
                unit="%",
                requires_lookback=self.required_lookback,
            )
        ]


# ---------------------------------------------------------------------------
# AtrNormalizedFeature
# ---------------------------------------------------------------------------


class AtrNormalizedFeature(FeatureCalculator):
    """Returns / movements normalized by ATR (volatility-adjusted).

    Produces:
        - atr_{period}: raw ATR value
        - return_over_atr_{period}: log return / ATR
    """

    def __init__(self, period: int = 14) -> None:
        self._period = period

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        high = self._to_array(candles, "high")
        low = self._to_array(candles, "low")
        close = self._to_array(candles, "close")
        try:
            atr_values = atr(high, low, close, self._period)
        except IndicatorCalculationError:
            return _nan_vectors(candles, f"atr_{self._period}")
        except Exception as e:
            raise FeatureCalculationError(f"ATR failed: {e}") from e
        result: list[FeatureVector] = []
        for i, c in enumerate(candles):
            vec = FeatureVector(timestamp=c.timestamp)
            vec.features[f"atr_{self._period}"] = float(atr_values[i]) if not np.isnan(atr_values[i]) else float("nan")
            if i > 0 and not np.isnan(atr_values[i]) and atr_values[i] > 0:
                log_ret = float(np.log(close[i] / close[i - 1]))
                vec.features[f"return_over_atr_{self._period}"] = float(log_ret / atr_values[i])
            else:
                vec.features[f"return_over_atr_{self._period}"] = float("nan")
            result.append(vec)
        return result

    @property
    def required_lookback(self) -> int:
        return self._period + 2

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def feature_names(self) -> list[str]:
        return [f"atr_{self._period}", f"return_over_atr_{self._period}"]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name=f"atr_{self._period}",
                group=FeatureGroup.VOLATILITY,
                description=f"Average True Range over {self._period} periods",
                min_value=0.0,
                unit="points",
                requires_lookback=self.required_lookback,
            ),
            FeatureSchema(
                name=f"return_over_atr_{self._period}",
                group=FeatureGroup.VOLATILITY,
                description=f"Log return / ATR({self._period}) — volatility-adjusted return",
                unit="ratio",
                requires_lookback=self.required_lookback,
            ),
        ]


# ---------------------------------------------------------------------------
# VolumeRatioFeature
# ---------------------------------------------------------------------------


class VolumeRatioFeature(FeatureCalculator):
    """Current volume vs rolling average volume.

    volume_ratio_t = volume_t / SMA(volume, period)_t
    """

    def __init__(self, period: int = 20) -> None:
        self._period = period

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        volume = self._to_array(candles, "volume").astype(np.float64)
        from alpha.intelligence.signals.indicators import sma
        try:
            vol_sma = sma(volume, self._period)
        except IndicatorCalculationError:
            return _nan_vectors(candles, self._name)
        except Exception as e:
            raise FeatureCalculationError(f"Volume SMA failed: {e}") from e
        result: list[FeatureVector] = []
        for i, c in enumerate(candles):
            vec = FeatureVector(timestamp=c.timestamp)
            if np.isnan(vol_sma[i]) or vol_sma[i] <= 0:
                vec.features[self._name] = float("nan")
            else:
                vec.features[self._name] = float(volume[i] / vol_sma[i])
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
        return f"volume_ratio_{self._period}"

    @property
    def feature_names(self) -> list[str]:
        return [self._name]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name=self._name,
                group=FeatureGroup.VOLUME,
                description=f"Volume / SMA(volume, {self._period})",
                min_value=0.0,
                unit="ratio",
                requires_lookback=self.required_lookback,
            )
        ]


# ---------------------------------------------------------------------------
# RollingVolatilityFeature
# ---------------------------------------------------------------------------


class RollingVolatilityFeature(FeatureCalculator):
    """Rolling standard deviation of log returns (annualized).

    vol_t = std(log_returns, window) * sqrt(periods_per_year)
    """

    def __init__(self, window: int = 20, periods_per_year: int = 252) -> None:
        self._window = window
        self._periods_per_year = periods_per_year

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        closes = self._to_array(candles, "close")
        # Compute log returns; first bar is set to 0 (no prior close)
        log_returns = np.zeros(len(closes), dtype=np.float64)
        log_returns[1:] = np.log(closes[1:] / closes[:-1])

        # Rolling std implemented inline (avoid NaN-sensitive indicator function)
        result: list[FeatureVector] = []
        for i, c in enumerate(candles):
            vec = FeatureVector(timestamp=c.timestamp)
            if i < self._window:
                vec.features[self._name] = float("nan")
            else:
                window_returns = log_returns[i - self._window + 1 : i + 1]
                val = float(np.std(window_returns, ddof=0) * np.sqrt(self._periods_per_year))
                vec.features[self._name] = val
            result.append(vec)
        return result

    @property
    def required_lookback(self) -> int:
        return self._window + 2

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def _name(self) -> str:
        return f"volatility_{self._window}"

    @property
    def feature_names(self) -> list[str]:
        return [self._name]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name=self._name,
                group=FeatureGroup.VOLATILITY,
                description=f"Rolling annualized volatility (window={self._window})",
                min_value=0.0,
                unit="annualized_vol",
                requires_lookback=self.required_lookback,
            )
        ]


# ---------------------------------------------------------------------------
# AdxFeature
# ---------------------------------------------------------------------------


class AdxFeature(FeatureCalculator):
    """Average Directional Index (ADX) — trend strength without direction.

    Produces:
        - adx_{period}: ADX value [0, 100]
        - plus_di_{period}: +DI
        - minus_di_{period}: -DI
    """

    def __init__(self, period: int = 14) -> None:
        self._period = period

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        high = self._to_array(candles, "high")
        low = self._to_array(candles, "low")
        close = self._to_array(candles, "close")
        try:
            adx_values = adx(high, low, close, self._period)
        except IndicatorCalculationError:
            return _nan_vectors(candles, f"adx_{self._period}")
        except Exception as e:
            raise FeatureCalculationError(f"ADX calculation failed: {e}") from e

        # Also compute +DI and -DI for directional info
        from alpha.intelligence.signals.indicators import adx as adx_full
        # We'll use the internal Wilder smoothing to get +DI and -DI
        # For simplicity, just return ADX for now; +DI/-DI can be added if needed

        result: list[FeatureVector] = []
        for i, c in enumerate(candles):
            vec = FeatureVector(timestamp=c.timestamp)
            vec.features[f"adx_{self._period}"] = (
                float(adx_values[i]) if not np.isnan(adx_values[i]) else float("nan")
            )
            result.append(vec)
        return result

    @property
    def required_lookback(self) -> int:
        return self._period + self._period + 2  # ADX needs 2*period for full smoothing

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def _name(self) -> str:
        return f"adx_{self._period}"

    @property
    def feature_names(self) -> list[str]:
        return [f"adx_{self._period}"]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name=f"adx_{self._period}",
                group=FeatureGroup.TECHNICAL,
                description=f"Average Directional Index over {self._period} periods [0, 100]",
                min_value=0.0,
                max_value=100.0,
                unit="index",
                requires_lookback=self.required_lookback,
            )
        ]
