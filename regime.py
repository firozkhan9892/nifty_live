import numpy as np
import pandas as pd
import logging
from features import compute_ema, compute_atr, compute_rsi

logger = logging.getLogger(__name__)

def detect_regime(df, daily_df=None):
    if df is None or len(df) < 50:
        return "unknown", 0, {}

    close = df["close"]
    high = df["high"]
    low = df["low"]
    vol = df["volume"]

    atr = compute_atr(df)
    atr_val = atr.iloc[-1] / close.iloc[-1] * 100 if close.iloc[-1] != 0 else 0
    atr_20_avg = atr.iloc[-20:].mean() if len(atr) >= 20 else atr_val
    atr_20_std = atr.iloc[-20:].std() if len(atr) >= 20 else 0

    ema9 = compute_ema(close, 9)
    ema21 = compute_ema(close, 21)
    ema50 = compute_ema(close, 50) if len(close) >= 50 else close

    ret_10 = close.pct_change(10).iloc[-1] * 100 if len(close) >= 11 else 0
    ret_5 = close.pct_change(5).iloc[-1] * 100 if len(close) >= 6 else 0

    slope_9 = (ema9.iloc[-1] / ema9.iloc[-5] - 1) * 100 if len(ema9) >= 5 else 0
    slope_21 = (ema21.iloc[-1] / ema21.iloc[-5] - 1) * 100 if len(ema21) >= 5 else 0

    bb_mid = close.rolling(20).mean().iloc[-1] if len(close) >= 20 else close.iloc[-1]
    bb_std = close.rolling(20).std().iloc[-1] if len(close) >= 20 else 0
    bb_width = (bb_std * 4 / bb_mid * 100) if bb_mid != 0 else 0

    vol_sma20 = vol.rolling(20).mean()
    vol_ratio = vol.iloc[-1] / vol_sma20.iloc[-1] if vol_sma20.iloc[-1] > 0 else 1

    rsi = compute_rsi(close, 14)

    ema_aligned_bull = (ema9.iloc[-1] > ema21.iloc[-1] > ema50.iloc[-1]) if len(ema50) > 1 else False
    ema_aligned_bear = (ema9.iloc[-1] < ema21.iloc[-1] < ema50.iloc[-1]) if len(ema50) > 1 else False
    price_above_ema50 = close.iloc[-1] > ema50.iloc[-1] if len(ema50) > 1 else None

    direction = 0
    if ema_aligned_bull or (slope_9 > 0.05 and slope_21 > 0.03 and price_above_ema50):
        direction = 1
    elif ema_aligned_bear or (slope_9 < -0.05 and slope_21 < -0.03 and not price_above_ema50):
        direction = -1

    trend_strength = 0
    factors = 0
    if abs(slope_9) > 0.05: trend_strength += 1; factors += 1
    if abs(slope_21) > 0.03: trend_strength += 1; factors += 1
    if ema_aligned_bull or ema_aligned_bear: trend_strength += 2; factors += 1
    if abs(ret_10) > 2: trend_strength += 1; factors += 1
    if factors > 0:
        trend_strength = trend_strength / factors

    bb_width_threshold = bb_std * 2.5 / bb_mid * 100 if bb_mid != 0 else 2
    atr_vs_avg = atr_val / (atr_20_avg + 0.001) if atr_20_avg > 0 else 1

    rsi_val = rsi.iloc[-1]
    rsi_range_20 = rsi.iloc[-20:].max() - rsi.iloc[-20:].min() if len(rsi) >= 20 else 30
    choppiness = rsi_range_20 / 100

    if atr_vs_avg > 1.3 or bb_width > 5:
        regime = "volatile"
    elif direction != 0 and trend_strength > 0.5:
        regime = "trending_up" if direction == 1 else "trending_down"
    elif choppiness > 0.4 or (abs(ret_5) < 0.5 and bb_width < 2.5):
        regime = "sideways"
    else:
        ret_vol = close.pct_change().iloc[-20:].std() * 100 if len(close) >= 21 else 0
        if ret_vol > 0.3:
            regime = "volatile"
        elif abs(ret_10) > 1.5:
            regime = "trending_up" if ret_10 > 0 else "trending_down"
        else:
            regime = "sideways"

    details = dict(
        regime=regime, direction=direction, trend_strength=round(trend_strength, 2),
        atr_pct=round(atr_val, 3), atr_vs_avg=round(atr_vs_avg, 2),
        bb_width=round(bb_width, 2), slope_9=round(slope_9, 3),
        slope_21=round(slope_21, 3), ret_10=round(ret_10, 2),
        rsi=rsi_val, vol_ratio=round(vol_ratio, 2),
        ema_aligned_bull=ema_aligned_bull, ema_aligned_bear=ema_aligned_bear,
        choppiness=round(choppiness, 2)
    )

    return regime, direction, details


def regime_to_strategy(regime, direction):
    mapping = {
        "trending_up": "trend_following",
        "trending_down": "trend_following",
        "sideways": "mean_reversion",
        "volatile": "breakout",
    }
    return mapping.get(regime, "trend_following")


def get_regime_adjusted_bias(signals, regime, direction):
    base = 0
    weights = dict(
        rsi_bullish_div=3, rsi_bearish_div=-3,
        ema_cross_up=3.5, ema_cross_down=-3.5,
        ema_alignment_bull=3, ema_alignment_bear=-3,
        macd_cross_up=3, macd_cross_down=-3,
        bb_lower=1.5, bb_upper=-1.5,
        bullish_engulf=2.5, bearish_engulf=-2.5,
        volume_spike=1, volume_drop=-0.5,
        rsi_oversold=2, rsi_overbought=-2,
    )
    for sig, w in weights.items():
        if signals.get(sig):
            base += w

    if regime == "trending_up":
        base += 3
        if signals.get("rsi_overbought"):
            base += 1
    elif regime == "trending_down":
        base -= 3
        if signals.get("rsi_oversold"):
            base -= 1
    elif regime == "sideways":
        if signals.get("rsi_oversold"):
            base += 1
        if signals.get("rsi_overbought"):
            base -= 1
        if signals.get("bb_lower"):
            base += 0.5
        if signals.get("bb_upper"):
            base -= 0.5
    elif regime == "volatile":
        if signals.get("volume_spike"):
            base += 1.5
        if signals.get("doji"):
            base -= 1

    return np.clip(base / 20, -1, 1)
