import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
os.environ.setdefault("ALPHA_CONFIG_PATH", "config/alpha.yaml")

import logging
logging.disable(logging.CRITICAL)

import numpy as np
import pandas as pd
from alpha.validation.data_cache import NiftyDataCache
from alpha.intelligence.signals.indicators import volume_average

cache = NiftyDataCache()
candles = cache.load()

volume = np.array([c.volume for c in candles], dtype=float)
close = np.array([c.close for c in candles], dtype=float)

print(f"=== Volume Data ===")
print(f"Total candles: {len(candles)}")
print(f"Volume array length: {len(volume)}")
print(f"Volume dtype: {volume.dtype}")
print()

# Basic stats
print(f"Volume stats:")
print(f"  Min:    {volume.min():.0f}")
print(f"  Max:    {volume.max():.0f}")
print(f"  Mean:   {volume.mean():.0f}")
print(f"  Median: {np.median(volume):.0f}")
print()

# Count zeros and NaNs
zero_count = np.sum(volume == 0)
nan_count = np.sum(np.isnan(volume))
neg_count = np.sum(volume < 0)
print(f"Zero volume candles: {zero_count} ({zero_count/len(volume)*100:.1f}%)")
print(f"NaN volume candles:  {nan_count}")
print(f"Negative volume:     {neg_count}")
print()

# Last 20 candles volume
print(f"Last 20 candle volumes:")
for i in range(-20, 0):
    c = candles[i]
    print(f"  {c.timestamp.date()}  close={c.close:>8.0f}  volume={c.volume:>10d}  {'<-- ZERO' if c.volume == 0 else ''}")
print()

# Volume average calculation
avg_vol = volume_average(volume, 20)
print(f"=== Volume Average (20-period) ===")
print(f"Last 5 avg_vol: {avg_vol[-5:]}")
print(f"Last avg_vol:   {avg_vol[-1]:.0f}")
print()

# vol_ratio calculation
if avg_vol[-1] > 0:
    vol_ratio = volume[-1] / avg_vol[-1]
else:
    vol_ratio = 0.0
print(f"=== vol_ratio ===")
print(f"volume[-1]  = {volume[-1]:.0f}")
print(f"avg_vol[-1] = {avg_vol[-1]:.0f}")
print(f"vol_ratio   = {vol_ratio:.4f}")
print()

# Check the CSV raw data
csv_path = cache.csv_path
if csv_path.exists():
    df = pd.read_csv(csv_path)
    print(f"=== CSV Raw Data ===")
    print(f"CSV path: {csv_path}")
    print(f"Columns: {list(df.columns)}")
    print(f"Rows: {len(df)}")
    vol_col = [c for c in df.columns if 'volume' in c.lower() or 'vol' in c.lower()]
    print(f"Volume columns: {vol_col}")
    if vol_col:
        vc = vol_col[0]
        print(f"Last 10 rows of '{vc}':")
        print(df[vc].tail(10).to_string())
        print(f"\nZero values in '{vc}': {(df[vc] == 0).sum()}")
        print(f"NaN values in '{vc}': {df[vc].isna().sum()}")
