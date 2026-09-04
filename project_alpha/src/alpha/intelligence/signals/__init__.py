"""Signal engine: indicator calculations, strategy interface, built-in strategies, and orchestration service."""

from alpha.intelligence.signals.base import SignalStrategy, StrategyMeta
from alpha.intelligence.signals.exceptions import (
    IndicatorCalculationError,
    SignalEngineError,
    SignalValidationError,
    StrategyConfigError,
)
from alpha.intelligence.signals.indicators import (
    atr,
    ema,
    rolling_std,
    rsi,
    sma,
    volume_average,
    vwap,
)
from alpha.intelligence.signals.scoring import (
    ReasonCode,
    ScoredSignal,
    SignalDirection,
    score_signal,
    should_reject,
)
from alpha.intelligence.signals.service import SignalService
from alpha.intelligence.signals.strategies import (
    BreakoutStrategy,
    EmaCrossoverStrategy,
    RsiMeanReversionStrategy,
    VwapTrendStrategy,
)

__all__ = [
    "SignalEngineError",
    "StrategyConfigError",
    "IndicatorCalculationError",
    "SignalValidationError",
    "sma",
    "ema",
    "rsi",
    "atr",
    "vwap",
    "volume_average",
    "rolling_std",
    "SignalStrategy",
    "StrategyMeta",
    "ScoredSignal",
    "SignalDirection",
    "ReasonCode",
    "score_signal",
    "should_reject",
    "EmaCrossoverStrategy",
    "RsiMeanReversionStrategy",
    "BreakoutStrategy",
    "VwapTrendStrategy",
    "SignalService",
]
