"""Test confidence engine output range."""
import sys, os, logging
logging.disable(logging.CRITICAL)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
import datetime
from alpha.validation.data_cache import NiftyDataCache
from alpha.intelligence.signals.confidence import ConfidenceScoringEngine
from alpha.intelligence.signals.scoring import ScoredSignal, SignalDirection, ReasonCode, should_reject

cache = NiftyDataCache()
candles = cache.load(start_date=datetime.date(2020,1,1), end_date=datetime.date(2020,6,30))
nifty = [c for c in candles if c.instrument == 'NIFTY']

fake_signal = ScoredSignal(
    strategy_id='test', instrument='NIFTY', direction=SignalDirection.BULLISH,
    confidence=90.0, reason_code=ReasonCode.EMA_BULLISH_CROSS, quantity=1)

engine = ConfidenceScoringEngine()
result = engine.score(fake_signal, nifty[:55])
print(f"Confidence: {result.confidence}")
print(f"Type: {type(result.confidence)}")
print(f"Grade: {result.grade}")
print(f"Components: {result.components}")
print(f"Sum: {sum(result.components.values())}")

# Test should_reject with various confidence values
for conf_val in [0.7, 7.0, 70.0, 80.0, 85.0, 90.0, 100.0]:
    sig = ScoredSignal(
        strategy_id='test', instrument='NIFTY', direction=SignalDirection.BULLISH,
        confidence=conf_val, reason_code=ReasonCode.EMA_BULLISH_CROSS, quantity=1)
    rejected_70 = should_reject(sig, 70.0)
    rejected_85 = should_reject(sig, 85.0)
    print(f"  conf={conf_val:>6.1f}  reject@70={rejected_70!s:<6}  reject@85={rejected_85!s:<6}")

# Now check: what does SignalService do with the confidence?
# Does it normalize 0-100 to 0-1?
from alpha.intelligence.signals.service import SignalService
print(f"\nSignalService min_confidence field default: checking...")
# The key question: does the confidence engine output 0-100 and compare directly with min_confidence?
print(f"\nIf engine outputs 73.0 and min_confidence=85.0:")
print(f"  73.0 < 85.0 = {73.0 < 85.0} -> REJECTED (correct)")
print(f"\nIf engine outputs 0.73 and min_confidence=85.0:")
print(f"  0.73 < 85.0 = {0.73 < 85.0} -> REJECTED (correct)")
print(f"\nIf engine outputs 73.0 and min_confidence=70.0:")
print(f"  73.0 < 70.0 = {73.0 < 70.0} -> ACCEPTED (correct)")
print(f"\nIf engine outputs 0.73 and min_confidence=70.0:")
print(f"  0.73 < 70.0 = {0.73 < 70.0} -> REJECTED (but should be accepted!)")
