import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
os.environ.setdefault("ALPHA_CONFIG_PATH", "config/alpha.yaml")

import logging
logging.disable(logging.CRITICAL)

from alpha.validation.data_cache import NiftyDataCache
from alpha.intelligence.signals.confidence import ConfidenceScoringEngine
from alpha.intelligence.signals.scoring import ScoredSignal, SignalDirection, ReasonCode

cache = NiftyDataCache()
candles = cache.load()

engine = ConfidenceScoringEngine()

# Simulate a signal with different raw_confidence values
for raw_conf in [40, 50, 60, 65, 70, 75, 80, 85, 90, 95, 100]:
    signal = ScoredSignal(
        strategy_id="test",
        instrument="NIFTY",
        direction=SignalDirection.BULLISH,
        confidence=raw_conf,
        reason_code=ReasonCode.EMA_BULLISH_CROSS,
        reason="test",
        quantity=1,
        metadata={"raw_confidence": raw_conf},
    )
    result = engine.score(signal, candles)
    adj_str = " | ".join(result.adjustments) if result.adjustments else "none"
    print(f"raw={raw_conf:3.0f} -> conf={result.confidence:5.1f} grade={result.grade:6s} "
          f"comps={result.components} adj=[{adj_str}]")
