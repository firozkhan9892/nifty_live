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

print(f"=== Candle is_complete Flags ===")
print(f"Last 10 candles:")
for i in range(-10, 0):
    c = candles[i]
    print(f"  {c.timestamp}  vol={c.volume:>8d}  is_complete={c.is_complete}")

complete_count = sum(1 for c in candles if c.is_complete)
incomplete_count = len(candles) - complete_count
print(f"\nComplete: {complete_count}/{len(candles)}")
print(f"Incomplete: {incomplete_count}/{len(candles)}")

# Show which candles have is_complete=False
print(f"\nIncomplete candles:")
for i, c in enumerate(candles):
    if not c.is_complete:
        print(f"  index={i:3d}  {c.timestamp}  vol={c.volume:>8d}")
