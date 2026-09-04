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

engine = ConfidenceScoringEngine()

# Step 1: compute indicators
ind = engine._compute_indicators(candles)

# Step 2: create signal
signal = ScoredSignal(
    strategy_id="indicator_alignment_v1",
    instrument="NIFTY",
    direction=SignalDirection.BULLISH,
    confidence=70.0,
    reason_code=ReasonCode.EMA_BULLISH_CROSS,
    reason="test",
    quantity=1,
    metadata={"raw_confidence": 70.0},
)

# Step 3: score components
components = engine._score_components(signal, ind)

print(f"=== Engine Internal State ===")
print(f"ind['vol_ratio'] = {ind.get('vol_ratio')}")
print(f"ind['vol_ratio'] type = {type(ind.get('vol_ratio'))}")
print(f"ind['vol_ratio'] is None = {ind.get('vol_ratio') is None}")
print()

# Manually call _score_volume
vol_result = engine._score_volume(ind)
print(f"engine._score_volume(ind) = {vol_result}")
print()

# Check each component
print(f"=== Component Scores from engine._score_components() ===")
for name, pts in components.items():
    print(f"  {name:15s} = {pts:.1f}")
print(f"  {'SUBTOTAL':15s} = {sum(components.values()):.1f}")
print()

# Step 4: apply hard rules
adjustments = engine._apply_hard_rules(sum(components.values()), ind, signal)
for amt, text in adjustments:
    print(f"  {amt:+6.1f}: {text}")
print()

# Step 5: final
total = sum(components.values()) + sum(a for a, _ in adjustments)
total = max(0.0, min(100.0, total))
print(f"=== FINAL ===")
print(f"  Subtotal:    {sum(components.values()):.1f}")
print(f"  Adjustments: {sum(a for a, _ in adjustments):+.1f}")
print(f"  Final:       {total:.1f}")
print(f"  Grade:       {engine._score_components.__qualname__}")
