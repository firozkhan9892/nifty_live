import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
os.environ.setdefault("ALPHA_CONFIG_PATH", "config/alpha.yaml")

import logging
logging.disable(logging.CRITICAL)

import asyncio
import numpy as np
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

# Get the indicators the engine actually computes
ind = engine._compute_indicators(candles)

print(f"=== Engine's Internal Indicator Values ===")
for k, v in ind.items():
    if isinstance(v, float):
        print(f"  {k:12s} = {v:.4f}")
    else:
        print(f"  {k:12s} = {v}")

print(f"\n=== Trend Component Trace ===")
ema_fast = ind.get("ema_fast")
ema_slow = ind.get("ema_slow")
ema_htf = ind.get("ema_htf")
price = ind.get("price")
is_buy = True

print(f"  ema_fast  = {ema_fast}")
print(f"  ema_slow  = {ema_slow}")
print(f"  ema_htf   = {ema_htf}")
print(f"  price     = {price}")

ema_aligned = is_buy and ema_fast > ema_slow
price_aligned = is_buy and price > ema_fast
htf_aligned = is_buy and price > ema_htf

print(f"  ema_aligned  = {ema_aligned}  ({ema_fast:.4f} > {ema_slow:.4f} = {ema_fast > ema_slow})")
print(f"  price_aligned = {price_aligned}  ({price:.4f} > {ema_fast:.4f} = {price > ema_fast})")
print(f"  htf_aligned  = {htf_aligned}  ({price:.4f} > {ema_htf:.4f} = {price > ema_htf})")

if ema_aligned and price_aligned and htf_aligned:
    print(f"  => trend = 20 (all aligned)")
elif ema_aligned and price_aligned:
    print(f"  => trend = 15 (ema + price aligned, htf not)")
elif ema_aligned:
    print(f"  => trend = 10 (ema aligned only)")
else:
    print(f"  => trend = 0")

# Now check what my manual calc used vs engine
print(f"\n=== Discrepancy Check ===")
print(f"  My manual calc used ema_fast from direct ema(close, 12)")
print(f"  Engine uses ema_fast from _compute_indicators()")

from alpha.intelligence.signals.indicators import ema as compute_ema
close = np.array([c.close for c in candles], dtype=float)
my_ema_fast = float(compute_ema(close, 12)[-1])
my_ema_slow = float(compute_ema(close, 26)[-1])
my_ema_htf = float(compute_ema(close, 50)[-1])

print(f"  My ema_fast  = {my_ema_fast:.4f}")
print(f"  Engine ema_fast = {ema_fast:.4f}")
print(f"  Match: {abs(my_ema_fast - ema_fast) < 0.01}")
print(f"  My ema_slow  = {my_ema_slow:.4f}")
print(f"  Engine ema_slow = {ema_slow:.4f}")
print(f"  Match: {abs(my_ema_slow - ema_slow) < 0.01}")
