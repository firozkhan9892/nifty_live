"""Built-in strategy implementations.

Each strategy subclasses ``SignalStrategy`` and generates ``ScoredSignal``
objects when its conditions are met.
"""

from alpha.intelligence.signals.strategies.breakout import BreakoutStrategy
from alpha.intelligence.signals.strategies.ema_crossover import EmaCrossoverStrategy
from alpha.intelligence.signals.strategies.ml_signal import MLSignalStrategy
from alpha.intelligence.signals.strategies.rsi_mean_reversion import RsiMeanReversionStrategy
from alpha.intelligence.signals.strategies.vwap_trend import VwapTrendStrategy

__all__ = [
    "EmaCrossoverStrategy",
    "RsiMeanReversionStrategy",
    "BreakoutStrategy",
    "VwapTrendStrategy",
    "MLSignalStrategy",
]
