import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
os.environ.setdefault("ALPHA_CONFIG_PATH", "config/alpha.yaml")

import logging
logging.disable(logging.CRITICAL)

import numpy as np
from alpha.validation.data_cache import NiftyDataCache
from alpha.intelligence.signals.confidence import ConfidenceScoringEngine
from alpha.intelligence.signals.scoring import ScoredSignal, SignalDirection, ReasonCode

cache = NiftyDataCache()
candles = cache.load()
engine = ConfidenceScoringEngine()

# Compute actual indicators
ind = engine._compute_indicators(candles)
print("=== Current Market Indicators ===")
for k, v in ind.items():
    if isinstance(v, float):
        print(f"  {k:12s} = {v:.4f}")
    else:
        print(f"  {k:12s} = {v}")

print(f"\n=== Component Scoring (BULLISH, raw_conf=100) ===")
signal = ScoredSignal(
    strategy_id="test", instrument="NIFTY",
    direction=SignalDirection.BULLISH, confidence=100,
    reason_code=ReasonCode.EMA_BULLISH_CROSS,
    reason="test", quantity=1,
    metadata={"raw_confidence": 100},
)
components = engine._score_components(signal, ind)
total = sum(components.values())
print(f"  Component scores: {components}")
print(f"  Subtotal: {total}")

print(f"\n=== Hard Rules ===")
adjustments = engine._apply_hard_rules(total, ind, signal)
for amt, text in adjustments:
    print(f"  {amt:+.0f}: {text}")
final = total + sum(a for a, _ in adjustments)
final = max(0, min(100, final))
print(f"  Final: {final}")

print(f"\n=== THEORETICAL MAX (all components perfect, no penalties) ===")
max_comps = {"trend": 20, "adx": 15, "volume": 15, "rsi": 10, "vwap": 10, "pattern": 20, "risk_reward": 10}
print(f"  Max components: {max_comps}")
print(f"  Max subtotal: {sum(max_comps.values())}")

print(f"\n=== WHY MAX IS 84, NOT 100 ===")
print(f"  1. ADX component: current={components['adx']}, max=15")
print(f"     ADX value={ind.get('adx', 'N/A'):.1f} -> scoring: <20=0, >=20=6, >=25=10, >=30=13, >=35=15")
print(f"     NIFTY daily ADX typical range: 10-20 => 0-6 pts (loses 9-15 pts)")
print(f"  2. Hard Rule 1: ADX < 20 AND total > 85 => cap at 85")
print(f"     This means score CANNOT exceed 85 when ADX < 20")
print(f"  3. Volume: current vol_ratio={ind.get('vol_ratio', 'N/A')}")
print(f"     Last candle volume=0 => vol_ratio=0 => 0 pts + -10 penalty")
print(f"  4. These two issues alone lose 25-35 pts from theoretical max")
