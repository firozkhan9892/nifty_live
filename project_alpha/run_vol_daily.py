import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
os.environ.setdefault("ALPHA_CONFIG_PATH", "config/alpha.yaml")

import logging
logging.disable(logging.CRITICAL)

import numpy as np
import pandas as pd
from alpha.validation.data_cache import NiftyDataCache

cache = NiftyDataCache()
candles = cache.load()

volume = np.array([c.volume for c in candles], dtype=float)

print(f"=== Daily Candle Volume (from CSV cache) ===")
print(f"Total candles: {len(candles)}")
print()

# Last 5 candles with full detail
print(f"Last 5 candles:")
for i in range(-5, 0):
    c = candles[i]
    print(f"  {c.timestamp.date()}  close={c.close:>8.0f}  vol={c.volume:>10d}  is_complete={c.is_complete}")

# Volume distribution
print(f"\n=== Volume Distribution ===")
non_zero = volume[volume > 0]
print(f"Non-zero candles: {len(non_zero)}/{len(volume)}")
print(f"  Min:  {non_zero.min():.0f}")
print(f"  P10:  {np.percentile(non_zero, 10):.0f}")
print(f"  P25:  {np.percentile(non_zero, 25):.0f}")
print(f"  Med:  {np.median(non_zero):.0f}")
print(f"  P75:  {np.percentile(non_zero, 75):.0f}")
print(f"  P90:  {np.percentile(non_zero, 90):.0f}")
print(f"  Max:  {non_zero.max():.0f}")

# Zero volume candles
zero_idx = np.where(volume == 0)[0]
print(f"\n=== Zero Volume Candles ({len(zero_idx)}) ===")
for idx in zero_idx:
    c = candles[idx]
    print(f"  index={idx:4d}  {c.timestamp.date()}  close={c.close:.0f}")

# Simulate confidence engine vol_ratio for different "last candle" scenarios
from alpha.intelligence.signals.indicators import volume_average
avg_vol = volume_average(volume, 20)

print(f"\n=== vol_ratio Sensitivity ===")
print(f"avg_vol[-1] = {avg_vol[-1]:.0f}")
for test_vol in [0, 10000, 50000, 100000, 200000, 300000, 400000, 500000]:
    ratio = test_vol / avg_vol[-1] if avg_vol[-1] > 0 else 0
    penalty = "YES" if ratio < 0.8 else "no"
    pts = 0 if ratio < 0.8 else (8 if ratio < 1.2 else (12 if ratio < 2.0 else 15))
    print(f"  vol={test_vol:>8d}  ratio={ratio:.3f}  penalty={penalty:3s}  vol_pts={pts}")
