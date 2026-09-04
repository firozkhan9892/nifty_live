import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
os.environ.setdefault("ALPHA_CONFIG_PATH", "config/alpha.yaml")

import logging
logging.disable(logging.CRITICAL)

import asyncio
from alpha.common.utils import utc_now
from alpha.intelligence.market_data.models import TimeFrame
from alpha.intelligence.market_data.provider import HistoricalCandleRequest
from alpha.infrastructure.config.loader import load_config
from alpha.cli.bootstrap import initialize_application
from alpha.intelligence.signals.confidence import ConfidenceScoringEngine
from alpha.intelligence.signals.scoring import ScoredSignal, SignalDirection, ReasonCode

config = load_config()
ctx = initialize_application(config)
provider = ctx.market_data_provider

to_dt = utc_now()
from_dt = to_dt - __import__("datetime").timedelta(days=7)
request = HistoricalCandleRequest(
    instrument="NIFTY",
    interval=TimeFrame.M5,
    from_date=from_dt,
    to_date=to_dt,
)

loop = asyncio.new_event_loop()
candles = loop.run_until_complete(provider.get_historical_candles(request))
loop.close()

# Simulate what indicator_alignment strategy produces
signal = ScoredSignal(
    strategy_id="indicator_alignment_v1",
    instrument="NIFTY",
    direction=SignalDirection.BULLISH,
    confidence=70.0,
    reason_code=ReasonCode.EMA_BULLISH_CROSS,
    reason="EMA bullish + ADX 20.4 + RSI 54 + Vol 0.3x + Above VWAP",
    quantity=1,
    metadata={"raw_confidence": 70.0},
)

engine = ConfidenceScoringEngine()
result = engine.score(signal, candles)

print(f"=== Actual Confidence Engine Output ===")
print(f"  Final confidence: {result.confidence}")
print(f"  Grade: {result.grade}")
print(f"  Components: {result.components}")
print(f"  Adjustments: {result.adjustments}")
print(f"  Subtotal (sum of components): {sum(result.components.values()):.1f}")
print()

# Compare with manual calculation
print(f"=== Comparison ===")
print(f"  My manual calc:   53.0")
print(f"  Engine output:    {result.confidence}")
print(f"  Match: {abs(53.0 - result.confidence) < 0.1}")
