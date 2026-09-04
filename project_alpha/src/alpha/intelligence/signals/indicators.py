"""Indicator calculation functions.

All functions are pure — they accept numpy arrays and return numpy arrays.
Raises ``IndicatorCalculationError`` for insufficient data or numerical
instability.
"""

from __future__ import annotations

import numpy as np
import numpy.typing as npt

from alpha.intelligence.signals.exceptions import IndicatorCalculationError

FloatArray = npt.NDArray[np.float64]


def _require_min_length(values: FloatArray, min_periods: int, name: str) -> None:
    if len(values) < min_periods:
        raise IndicatorCalculationError(
            f"{name}: need at least {min_periods} data points, got {len(values)}"
        )
    if np.any(np.isnan(values)):
        raise IndicatorCalculationError(f"{name}: input contains NaN values")


# ---------------------------------------------------------------------------
# Moving averages
# ---------------------------------------------------------------------------


def sma(values: FloatArray, period: int) -> FloatArray:
    """Simple moving average. Returns array of same length (padded with NaN)."""
    _require_min_length(values, period, "SMA")
    result = np.full_like(values, np.nan)
    for i in range(period - 1, len(values)):
        result[i] = np.mean(values[i - period + 1 : i + 1])
    return result


def ema(values: FloatArray, period: int) -> FloatArray:
    """Exponential moving average. Returns array of same length (padded with NaN).

    Uses the standard formula:  EMA = (Close - EMA_prev) * alpha + EMA_prev
    where alpha = 2 / (period + 1).  The seed is an SMA of the first period values.
    """
    _require_min_length(values, period, "EMA")
    result = np.full_like(values, np.nan)
    alpha = 2.0 / (period + 1)

    # Seed with SMA
    result[period - 1] = np.mean(values[:period])
    for i in range(period, len(values)):
        result[i] = (values[i] - result[i - 1]) * alpha + result[i - 1]

    return result


# ---------------------------------------------------------------------------
# RSI
# ---------------------------------------------------------------------------


def rsi(values: FloatArray, period: int = 14) -> FloatArray:
    """Relative Strength Index.

    RSI = 100 - (100 / (1 + RS))
    RS = average_gain / average_loss over the lookback period.

    Returns array of same length (padded with NaN).  Values are in [0, 100].
    """
    _require_min_length(values, period + 1, "RSI")
    result = np.full_like(values, np.nan)
    deltas = np.diff(values)

    gains = np.where(deltas > 0, deltas, 0.0).astype(np.float64)
    losses = np.where(deltas < 0, -deltas, 0.0).astype(np.float64)

    avg_gain = np.mean(gains[:period])
    avg_loss = np.mean(losses[:period])

    if avg_gain == 0.0 and avg_loss == 0.0:
        result[period] = 50.0
    elif avg_loss == 0.0:
        result[period] = 100.0
    else:
        rs = avg_gain / avg_loss
        result[period] = 100.0 - (100.0 / (1.0 + rs))

    for i in range(period + 1, len(values)):
        avg_gain = (avg_gain * (period - 1) + gains[i - 1]) / period
        avg_loss = (avg_loss * (period - 1) + losses[i - 1]) / period
        if avg_gain == 0.0 and avg_loss == 0.0:
            result[i] = 50.0
        elif avg_loss == 0.0:
            result[i] = 100.0
        else:
            rs = avg_gain / avg_loss
            result[i] = 100.0 - (100.0 / (1.0 + rs))

    return result


# ---------------------------------------------------------------------------
# ATR
# ---------------------------------------------------------------------------


def atr(high: FloatArray, low: FloatArray, close: FloatArray, period: int = 14) -> FloatArray:
    """Average True Range.

    TR = max(high - low, |high - prev_close|, |low - prev_close|)
    ATR = EMA of TR over *period*.

    Returns array of same length (padded with NaN).
    """
    _require_min_length(high, period + 1, "ATR")
    if len(low) != len(high) or len(close) != len(high):
        raise IndicatorCalculationError("ATR: high, low, close must have same length")

    tr = np.full_like(high, np.nan)
    for i in range(1, len(high)):
        tr[i] = max(
            high[i] - low[i],
            abs(high[i] - close[i - 1]),
            abs(low[i] - close[i - 1]),
        )

    tr[0] = high[0] - low[0]
    return ema(tr, period)


# ---------------------------------------------------------------------------
# VWAP
# ---------------------------------------------------------------------------


def vwap(
    high: FloatArray,
    low: FloatArray,
    close: FloatArray,
    volume: FloatArray,
    period: int | None = None,
) -> FloatArray:
    """Volume-Weighted Average Price.

    VWAP = sum(typical_price * volume) / sum(volume)
    typical_price = (high + low + close) / 3

    If *period* is None, VWAP is calculated cumulatively from the start
    (session VWAP).  If *period* is set, a rolling VWAP is computed over
    that window.

    Returns array of same length.
    """
    if not (len(high) == len(low) == len(close) == len(volume)):
        raise IndicatorCalculationError("VWAP: all inputs must have same length")
    _require_min_length(high, 1, "VWAP")

    typical = (high + low + close) / 3.0
    cum_pv = np.multiply(typical, volume)
    result = np.full_like(high, np.nan)

    if period is None:
        cum_vol = np.cumsum(volume)
        cum_pv_sum = np.cumsum(cum_pv)
        mask = cum_vol > 0
        result[mask] = cum_pv_sum[mask] / cum_vol[mask]
    else:
        _require_min_length(high, period, "VWAP")
        for i in range(len(high)):
            if i < period - 1:
                continue
            start = i - period + 1
            vol_slice = volume[start : i + 1]
            pv_slice = cum_pv[start : i + 1]
            total_vol = np.sum(vol_slice)
            if total_vol > 0:
                result[i] = np.sum(pv_slice) / total_vol

    return result


# ---------------------------------------------------------------------------
# Volume average
# ---------------------------------------------------------------------------


def volume_average(volume: FloatArray, period: int = 20) -> FloatArray:
    """Simple moving average of volume.

    Returns array of same length (padded with NaN).
    """
    return sma(volume, period)


# ---------------------------------------------------------------------------
# ADX (Average Directional Index)
# ---------------------------------------------------------------------------


def adx(
    high: FloatArray,
    low: FloatArray,
    close: FloatArray,
    period: int = 14,
) -> FloatArray:
    """Average Directional Index using Wilder's smoothing.

    Returns array of same length (padded with NaN). Values are in [0, 100].
    """
    _require_min_length(high, period + 1, "ADX")
    if not (len(low) == len(close) == len(high)):
        raise IndicatorCalculationError("ADX: high, low, close must have same length")

    n = len(high)
    tr = np.full(n, np.nan)
    plus_dm = np.full(n, np.nan)
    minus_dm = np.full(n, np.nan)

    for i in range(1, n):
        tr[i] = max(
            high[i] - low[i],
            abs(high[i] - close[i - 1]),
            abs(low[i] - close[i - 1]),
        )
        up = high[i] - high[i - 1]
        down = low[i - 1] - low[i]
        plus_dm[i] = up if (up > down and up > 0) else 0.0
        minus_dm[i] = down if (down > up and down > 0) else 0.0

    tr[0] = high[0] - low[0]
    plus_dm[0] = 0.0
    minus_dm[0] = 0.0

    # Wilder smoothing (EMA with alpha = 1/period)
    atr_smooth = np.full(n, np.nan)
    plus_di_smooth = np.full(n, np.nan)
    minus_di_smooth = np.full(n, np.nan)

    atr_smooth[period] = np.nansum(tr[1 : period + 1])
    plus_di_smooth[period] = np.nansum(plus_dm[1 : period + 1])
    minus_di_smooth[period] = np.nansum(minus_dm[1 : period + 1])

    for i in range(period + 1, n):
        atr_smooth[i] = atr_smooth[i - 1] - atr_smooth[i - 1] / period + tr[i]
        plus_di_smooth[i] = plus_di_smooth[i - 1] - plus_di_smooth[i - 1] / period + plus_dm[i]
        minus_di_smooth[i] = minus_di_smooth[i - 1] - minus_di_smooth[i - 1] / period + minus_dm[i]

    plus_di = np.full(n, np.nan)
    minus_di = np.full(n, np.nan)
    dx = np.full(n, np.nan)

    for i in range(period, n):
        if atr_smooth[i] != 0:
            plus_di[i] = 100.0 * plus_di_smooth[i] / atr_smooth[i]
            minus_di[i] = 100.0 * minus_di_smooth[i] / atr_smooth[i]
        else:
            plus_di[i] = 0.0
            minus_di[i] = 0.0
        di_sum = plus_di[i] + minus_di[i]
        if di_sum != 0:
            dx[i] = 100.0 * abs(plus_di[i] - minus_di[i]) / di_sum
        else:
            dx[i] = 0.0

    # ADX = Wilder smoothed DX
    result = np.full(n, np.nan)
    start = period + period
    if start < n:
        valid_dx = dx[period : start]
        valid_dx = valid_dx[~np.isnan(valid_dx)]
        if len(valid_dx) >= period:
            result[start - 1] = np.mean(valid_dx[:period])
        elif len(valid_dx) > 0:
            result[start - 1] = np.mean(valid_dx)
        for i in range(start, n):
            if not np.isnan(dx[i]) and not np.isnan(result[i - 1]):
                result[i] = (result[i - 1] * (period - 1) + dx[i]) / period

    return result


# ---------------------------------------------------------------------------
# Standard deviation (for Bollinger-style computations)
# ---------------------------------------------------------------------------


def rolling_std(values: FloatArray, period: int) -> FloatArray:
    """Rolling standard deviation, population formula (ddof=0)."""
    _require_min_length(values, period, "rolling_std")
    result = np.full_like(values, np.nan)
    for i in range(period - 1, len(values)):
        result[i] = np.std(values[i - period + 1 : i + 1], ddof=0)
    return result


# ---------------------------------------------------------------------------
# MACD (Moving Average Convergence Divergence)
# ---------------------------------------------------------------------------


def macd(
    values: FloatArray,
    fast_period: int = 12,
    slow_period: int = 26,
    signal_period: int = 9,
) -> tuple[FloatArray, FloatArray, FloatArray]:
    """Moving Average Convergence Divergence.

    Returns (macd_line, signal_line, histogram) each as array of same length (padded with NaN).

    macd_line = EMA(fast) - EMA(slow)
    signal_line = EMA(macd_line, signal_period)
    histogram = macd_line - signal_line
    """
    _require_min_length(values, slow_period + signal_period, "MACD")
    if fast_period >= slow_period:
        raise IndicatorCalculationError("MACD: fast_period must be < slow_period")

    ema_fast = ema(values, fast_period)
    ema_slow = ema(values, slow_period)

    macd_line = np.full_like(values, np.nan)
    for i in range(len(values)):
        if not (np.isnan(ema_fast[i]) or np.isnan(ema_slow[i])):
            macd_line[i] = ema_fast[i] - ema_slow[i]

    signal_line = ema(macd_line, signal_period)

    histogram = np.full_like(values, np.nan)
    for i in range(len(values)):
        if not (np.isnan(macd_line[i]) or np.isnan(signal_line[i])):
            histogram[i] = macd_line[i] - signal_line[i]

    return macd_line, signal_line, histogram
