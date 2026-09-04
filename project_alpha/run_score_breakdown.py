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
from alpha.intelligence.signals.scoring import SignalDirection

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

print(f"=== Candle Data ===")
print(f"Total candles: {len(candles)}")
print(f"Last candle: {candles[-1].timestamp} close={candles[-1].close:.2f} vol={candles[-1].volume}")
print()

# Compute indicators manually
close = np.array([c.close for c in candles], dtype=float)
high = np.array([c.high for c in candles], dtype=float)
low = np.array([c.low for c in candles], dtype=float)
volume = np.array([c.volume for c in candles], dtype=float)

from alpha.intelligence.signals.indicators import adx, atr, ema, rsi, vwap, volume_average

adx_arr = adx(high, low, close, 14)
rsi_arr = rsi(close, 14)
ema_fast_arr = ema(close, 12)
ema_slow_arr = ema(close, 26)
ema_htf_arr = ema(close, 50)
avg_vol_arr = volume_average(volume, 20)
vwap_arr = vwap(high, low, close, volume, period=None)
atr_arr = atr(high, low, close, 14)

adx_val = float(adx_arr[-1])
rsi_val = float(rsi_arr[-1])
ema_fast = float(ema_fast_arr[-1])
ema_slow = float(ema_slow_arr[-1])
ema_htf = float(ema_htf_arr[-1])
vol_ratio = float(volume[-1] / avg_vol_arr[-1]) if avg_vol_arr[-1] > 0 else 0.0
vwap_val = float(vwap_arr[-1])
vwap_dev = float((close[-1] - vwap_val) / vwap_val * 100.0)
atr_val = float(atr_arr[-1])
atr_pct = float(atr_val / close[-1] * 100.0)
price = float(close[-1])
is_buy = True  # BULLISH signal

print(f"=== Raw Indicator Inputs ===")
print(f"  price       = {price:.2f}")
print(f"  ema_fast    = {ema_fast:.2f}")
print(f"  ema_slow    = {ema_slow:.2f}")
print(f"  ema_htf     = {ema_htf:.2f}")
print(f"  adx         = {adx_val:.2f}")
print(f"  rsi         = {rsi_val:.2f}")
print(f"  vol_ratio   = {vol_ratio:.4f}")
print(f"  volume[-1]  = {volume[-1]:.0f}")
print(f"  avg_vol     = {avg_vol_arr[-1]:.0f}")
print(f"  vwap        = {vwap_val:.2f}")
print(f"  vwap_dev    = {vwap_dev:.4f}%")
print(f"  atr         = {atr_val:.2f}")
print(f"  atr_pct     = {atr_pct:.4f}%")
print(f"  is_buy      = {is_buy}")
print()

# --- COMPONENT SCORING ---
print(f"=== COMPONENT SCORING ===")
print()

# 1. Trend Alignment (max 20)
ema_aligned = is_buy and ema_fast > ema_slow
price_aligned = is_buy and price > ema_fast
htf_aligned = is_buy and price > ema_htf
if ema_aligned and price_aligned and htf_aligned:
    trend_pts = 20.0
    trend_reason = f"EMA fast({ema_fast:.0f}) > slow({ema_slow:.0f}), price({price:.0f}) > fast, price > HTF({ema_htf:.0f})"
elif ema_aligned and price_aligned:
    trend_pts = 15.0
    trend_reason = f"EMA aligned + price above fast, but price < HTF"
elif ema_aligned:
    trend_pts = 10.0
    trend_reason = f"EMA aligned but price below fast"
else:
    trend_pts = 0.0
    trend_reason = "EMA not aligned"
print(f"1. Trend Alignment:  {trend_pts:5.1f} / 20")
print(f"   Inputs: ema_fast={ema_fast:.2f}, ema_slow={ema_slow:.2f}, ema_htf={ema_htf:.2f}, price={price:.2f}")
print(f"   Logic:  ema_aligned={ema_aligned}, price_aligned={price_aligned}, htf_aligned={htf_aligned}")
print(f"   Reason: {trend_reason}")
print()

# 2. ADX Strength (max 15)
if adx_val >= 35:
    adx_pts = 15.0
    adx_reason = f"ADX {adx_val:.1f} >= 35 (strong)"
elif adx_val >= 30:
    adx_pts = 13.0
    adx_reason = f"ADX {adx_val:.1f} >= 30"
elif adx_val >= 25:
    adx_pts = 10.0
    adx_reason = f"ADX {adx_val:.1f} >= 25"
elif adx_val >= 20:
    adx_pts = 6.0
    adx_reason = f"ADX {adx_val:.1f} >= 20 (moderate)"
else:
    adx_pts = 0.0
    adx_reason = f"ADX {adx_val:.1f} < 20 (weak)"
print(f"2. ADX Strength:     {adx_pts:5.1f} / 15")
print(f"   Input:  adx={adx_val:.2f}")
print(f"   Reason: {adx_reason}")
print()

# 3. Volume Confirmation (max 15)
if vol_ratio >= 2.0:
    vol_pts = 15.0
    vol_reason = f"vol_ratio {vol_ratio:.2f} >= 2.0 (very high)"
elif vol_ratio >= 1.2:
    vol_pts = 12.0
    vol_reason = f"vol_ratio {vol_ratio:.2f} >= 1.2 (high)"
elif vol_ratio >= 0.8:
    vol_pts = 8.0
    vol_reason = f"vol_ratio {vol_ratio:.2f} >= 0.8 (normal)"
else:
    vol_pts = 0.0
    vol_reason = f"vol_ratio {vol_ratio:.2f} < 0.8 (low)"
print(f"3. Volume Confirm:   {vol_pts:5.1f} / 15")
print(f"   Inputs: volume[-1]={volume[-1]:.0f}, avg_vol={avg_vol_arr[-1]:.0f}")
print(f"   Reason: {vol_reason}")
print()

# 4. RSI Quality (max 10)
if is_buy:
    if rsi_val < 30:
        rsi_pts = 10.0
        rsi_reason = f"RSI {rsi_val:.1f} < 30 (oversold, strong buy)"
    elif rsi_val < 40:
        rsi_pts = 8.0
        rsi_reason = f"RSI {rsi_val:.1f} < 40 (near oversold)"
    elif rsi_val <= 55:
        rsi_pts = 5.0
        rsi_reason = f"RSI {rsi_val:.1f} <= 55 (neutral-bullish)"
    elif rsi_val <= 70:
        rsi_pts = 2.0
        rsi_reason = f"RSI {rsi_val:.1f} <= 70 (elevated, limited upside)"
    else:
        rsi_pts = 0.0
        rsi_reason = f"RSI {rsi_val:.1f} > 70 (overbought)"
print(f"4. RSI Quality:      {rsi_pts:5.1f} / 10")
print(f"   Input:  rsi={rsi_val:.2f}, is_buy={is_buy}")
print(f"   Reason: {rsi_reason}")
print()

# 5. VWAP Confirmation (max 10)
correct_side = (is_buy and vwap_dev > 0) or (not is_buy and vwap_dev < 0)
if correct_side and abs(vwap_dev) >= 0.1:
    vwap_pts = 10.0
    vwap_reason = f"Price {'above' if vwap_dev > 0 else 'below'} VWAP by {abs(vwap_dev):.2f}% (correct side, >= 0.1%)"
elif abs(vwap_dev) < 0.1:
    vwap_pts = 5.0
    vwap_reason = f"Price near VWAP (dev={vwap_dev:.4f}%, < 0.1%)"
else:
    vwap_pts = 0.0
    vwap_reason = f"Price {'above' if vwap_dev > 0 else 'below'} VWAP but wrong side for {('BUY' if is_buy else 'SELL')}"
print(f"5. VWAP Confirm:     {vwap_pts:5.1f} / 10")
print(f"   Inputs: vwap={vwap_val:.2f}, vwap_dev={vwap_dev:.4f}%, correct_side={correct_side}")
print(f"   Reason: {vwap_reason}")
print()

# 6. Pattern Quality (max 20) — uses raw_confidence from strategy
# Simulate raw_confidence from indicator_alignment strategy
raw_conf = 70  # typical output from indicator_alignment
if raw_conf >= 90:
    pat_pts = 20.0
    pat_reason = f"raw_confidence {raw_conf} >= 90 (strong pattern)"
elif raw_conf >= 75:
    pat_pts = 16.0
    pat_reason = f"raw_confidence {raw_conf} >= 75 (good pattern)"
elif raw_conf >= 60:
    pat_pts = 12.0
    pat_reason = f"raw_confidence {raw_conf} >= 60 (moderate pattern)"
elif raw_conf >= 40:
    pat_pts = 8.0
    pat_reason = f"raw_confidence {raw_conf} >= 40 (weak pattern)"
else:
    pat_pts = 0.0
    pat_reason = f"raw_confidence {raw_conf} < 40 (no pattern)"
print(f"6. Pattern Quality:  {pat_pts:5.1f} / 20")
print(f"   Input:  raw_confidence={raw_conf} (from strategy)")
print(f"   Reason: {pat_reason}")
print()

# 7. Risk/Reward (max 10)
if atr_pct < 0.3:
    rr_pts = 10.0
    rr_reason = f"ATR% {atr_pct:.3f}% < 0.3% (tight range, good R:R)"
elif atr_pct < 0.5:
    rr_pts = 8.0
    rr_reason = f"ATR% {atr_pct:.3f}% < 0.5% (moderate range)"
elif atr_pct < 1.0:
    rr_pts = 5.0
    rr_reason = f"ATR% {atr_pct:.3f}% < 1.0% (wide range)"
else:
    rr_pts = 0.0
    rr_reason = f"ATR% {atr_pct:.3f}% >= 1.0% (very wide, poor R:R)"
print(f"7. Risk/Reward:      {rr_pts:5.1f} / 10")
print(f"   Inputs: atr={atr_val:.2f}, atr_pct={atr_pct:.4f}%")
print(f"   Reason: {rr_reason}")
print()

subtotal = trend_pts + adx_pts + vol_pts + rsi_pts + vwap_pts + pat_pts + rr_pts
print(f"=== SUBTOTAL: {subtotal:.1f} / 100 ===")
print()

# --- HARD RULES ---
print(f"=== HARD RULES ===")
adjustments = []

# Rule 3: Low volume penalty
if vol_ratio < 0.8:
    adjustments.append((-10.0, f"Low volume penalty (vol_ratio={vol_ratio:.2f} < 0.8)"))

# Rule 4: HTF conflict
if not htf_aligned:
    adjustments.append((-15.0, f"Higher timeframe disagrees (price {price:.0f} < ema_htf {ema_htf:.0f})"))

# Rule 5: EMA conflict
ema_ok = is_buy and ema_fast > ema_slow
if not ema_ok:
    adjustments.append((-10.0, f"EMA trend conflicts (fast {ema_fast:.0f} < slow {ema_slow:.0f})"))

# Compute post-adjustment for cap rules
adj_total = subtotal + sum(a for a, _ in adjustments)

# Rule 1: ADX < 20 cap at 85
if adx_val < 20 and adj_total > 85:
    cap_amount = 85.0 - adj_total
    adjustments.append((cap_amount, f"Weak ADX capped at 85 (adj_total={adj_total:.1f})"))

# Rule 6: Weak pattern cap at 75
if raw_conf < 40 and adj_total > 75:
    cap_amount = 75.0 - adj_total
    adjustments.append((cap_amount, f"Weak pattern capped at 75 (adj_total={adj_total:.1f})"))

for amt, text in adjustments:
    print(f"  {amt:+6.1f}: {text}")

total_adj = sum(a for a, _ in adjustments)
print(f"  Total adjustments: {total_adj:+.1f}")
print()

final = subtotal + total_adj
final = max(0.0, min(100.0, final))
print(f"=== FINAL CALCULATION ===")
print(f"  Subtotal:     {subtotal:.1f}")
print(f"  Adjustments:  {total_adj:+.1f}")
print(f"  Final:        {final:.1f}")
print(f"  min_confidence: {config.signals.min_confidence}")
print(f"  Rejected:     {final < config.signals.min_confidence}")
