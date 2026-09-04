import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
os.environ.setdefault("ALPHA_CONFIG_PATH", "config/alpha.yaml")

import logging
logging.disable(logging.CRITICAL)

import numpy as np
from alpha.validation.data_cache import NiftyDataCache
from alpha.intelligence.signals.indicators import adx, rsi, ema, volume_average, vwap, atr

cache = NiftyDataCache()
candles = cache.load()

close = np.array([c.close for c in candles], dtype=float)
high = np.array([c.high for c in candles], dtype=float)
low = np.array([c.low for c in candles], dtype=float)
volume = np.array([c.volume for c in candles], dtype=float)

print(f"Candles: {len(candles)}")
print(f"Close range: {close.min():.0f} - {close.max():.0f}")
print(f"Volume range: {volume.min():.0f} - {volume.max():.0f}")
print(f"Last 5 volumes: {volume[-5:]}")

adx_arr = adx(high, low, close, 14)
rsi_arr = rsi(close, 14)
ema_fast = ema(close, 12)
ema_slow = ema(close, 26)
ema_htf = ema(close, 50)
avg_vol = volume_average(volume, 20)
vwap_arr = vwap(high, low, close, volume, period=None)
atr_arr = atr(high, low, close, 14)

print(f"\nADX last 5: {adx_arr[-5:]}")
print(f"ADX[-1] = {adx_arr[-1]}")
print(f"RSI last 5: {rsi_arr[-5:]}")
print(f"EMA fast[-1] = {ema_fast[-1]:.2f}")
print(f"EMA slow[-1] = {ema_slow[-1]:.2f}")
print(f"EMA HTF[-1] = {ema_htf[-1]:.2f}")
print(f"Vol avg[-1] = {avg_vol[-1]:.0f}")
print(f"Vol ratio = {volume[-1] / avg_vol[-1]:.2f}" if avg_vol[-1] > 0 else "Vol ratio = N/A")
print(f"VWAP[-1] = {vwap_arr[-1]:.2f}")
print(f"ATR[-1] = {atr_arr[-1]:.2f}")
print(f"ATR% = {atr_arr[-1] / close[-1] * 100:.3f}%")
