"""Label generation for supervised learning.

All label functions:
    - Take a price (close) series and return arrays aligned by index
    - Never use future information to compute a label at index i
    - Return NaN for positions where the label cannot be computed
    - Are pure and deterministic
"""

from __future__ import annotations

import numpy as np
import numpy.typing as npt

from alpha.ml.exceptions import LabelGenerationError

FloatArray = npt.NDArray[np.float64]


# ---------------------------------------------------------------------------
# Core label functions
# ---------------------------------------------------------------------------


def future_return(close: FloatArray, horizon: int = 1) -> FloatArray:
    """Compute future return at each position.

    r_i = (close_{i+horizon} - close_i) / close_i * 100

    The last *horizon* positions will be NaN (insufficient future data).
    """
    if horizon < 1:
        raise LabelGenerationError(f"Horizon must be >= 1, got {horizon}")
    if len(close) < horizon + 1:
        return np.full_like(close, np.nan)
    n = len(close)
    result = np.full(n, np.nan, dtype=np.float64)
    for i in range(n - horizon):
        ret = (close[i + horizon] / close[i] - 1.0) * 100.0
        result[i] = float(ret)
    return result


def classification_label(
    close: FloatArray,
    horizon: int = 1,
    flat_threshold_pct: float = 0.5,
) -> FloatArray:
    """Generate classification labels: UP(2), DOWN(0), FLAT(1).

    UP   = future_return > flat_threshold_pct
    FLAT = abs(future_return) <= flat_threshold_pct
    DOWN = future_return < -flat_threshold_pct

    Returns array of float labels (NaN where insufficient data).
    """
    if flat_threshold_pct < 0:
        raise LabelGenerationError(f"flat_threshold_pct must be >= 0, got {flat_threshold_pct}")
    rets = future_return(close, horizon)
    result = np.full_like(rets, np.nan)
    for i in range(len(rets)):
        if np.isnan(rets[i]):
            continue
        if rets[i] > flat_threshold_pct:
            result[i] = 2.0  # UP
        elif rets[i] < -flat_threshold_pct:
            result[i] = 0.0  # DOWN
        else:
            result[i] = 1.0  # FLAT
    return result


def regression_label(
    close: FloatArray,
    horizon: int = 1,
) -> FloatArray:
    """Generate regression labels (future return percentage).

    Equivalent to future_return() but wrapped for clarity.
    """
    return future_return(close, horizon)


def _validate_price_series(close: FloatArray) -> None:
    if len(close) == 0:
        raise LabelGenerationError("Empty price series")
    if np.any(close <= 0):
        raise LabelGenerationError("Price series contains non-positive values")
    if np.any(np.isnan(close)):
        raise LabelGenerationError("Price series contains NaN values")
