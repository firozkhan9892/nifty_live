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

volume = np.array([c.volume for c in candles], dtype=float)

print(f"=== 5-Minute Candle Volume Data ===")
print(f"Total candles: {len(candles)}")
print(f"Time range: {candles[0].timestamp} to {candles[-1].timestamp}")
print()

# Volume stats
zero_mask = volume == 0
print(f"Volume stats:")
print(f"  Min (non-zero): {volume[volume > 0].min():.0f}" if (volume > 0).any() else "  Min: N/A")
print(f"  Max:    {volume.max():.0f}")
print(f"  Mean:   {volume.mean():.0f}")
print(f"  Zeros:  {zero_mask.sum()} / {len(volume)} ({zero_mask.sum()/len(volume)*100:.1f}%)")
print()

# Last 10 candles
print(f"Last 10 candles:")
for i in range(-10, 0):
    c = candles[i]
    print(f"  {c.timestamp}  close={c.close:>8.0f}  vol={c.volume:>10d}  {'<-- ZERO' if c.volume == 0 else ''}")
print()

# Confidence engine computation
from alpha.intelligence.signals.indicators import volume_average
avg_vol = volume_average(volume, 20)
vol_ratio = volume[-1] / avg_vol[-1] if avg_vol[-1] > 0 else 0.0

print(f"=== Confidence Engine Volume Path ===")
print(f"volume[-1]     = {volume[-1]:.0f}")
print(f"avg_vol[-1]    = {avg_vol[-1]:.0f}")
print(f"vol_ratio      = {vol_ratio:.4f}")
print(f"vol_ratio < 0.8 = {vol_ratio < 0.8} => triggers -10 penalty")
print()

# Show where zero volumes are
print(f"=== Zero Volume Positions ===")
zero_positions = np.where(zero_mask)[0]
for pos in zero_positions:
    c = candles[pos]
    print(f"  index={pos:4d}  {c.timestamp}  close={c.close:.0f}")
