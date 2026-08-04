import numpy as np
import pandas as pd
import yfinance as yf
import logging
from features import compute_ema, compute_rsi, compute_macd, compute_bollinger, compute_atr

logger = logging.getLogger(__name__)

_TF_CACHE = {}

def fetch_tf_data(interval, period="7d"):
    key = f"{interval}_{period}"
    if key in _TF_CACHE:
        return _TF_CACHE[key]
    try:
        df = yf.download("^NSEI", period=period, interval=interval, progress=False)
        if df.empty:
            return None
        df.columns = ["_".join(col).strip() if isinstance(col, tuple) else col for col in df.columns]
        df = df.rename(columns={
            f"Open_^NSEI": "open", f"High_^NSEI": "high",
            f"Low_^NSEI": "low", f"Close_^NSEI": "close",
            f"Volume_^NSEI": "volume"
        })
        df["timestamp"] = df.index
        _TF_CACHE[key] = df
        return df
    except Exception as e:
        logger.warning(f"TF data {interval}: {e}")
        return None


def analyze_timeframe(df, tf_name):
    if df is None or len(df) < 20:
        return dict(tf=tf_name, trend="unknown", strength=0, rsi=50, alignment=0)

    close = df["close"]
    ema9 = compute_ema(close, 9)
    ema21 = compute_ema(close, 21)
    ema50 = compute_ema(close, 50) if len(df) >= 50 else close
    rsi = compute_rsi(close, 14)
    macd_l, macd_s, macd_h = compute_macd(close)
    bb = compute_bollinger(close)

    ema_bull = ema9.iloc[-1] > ema21.iloc[-1]
    price_above_ema21 = close.iloc[-1] > ema21.iloc[-1]
    price_above_ema50 = close.iloc[-1] > ema50.iloc[-1] if len(ema50) > 1 else True

    ret_5 = close.pct_change(5).iloc[-1] * 100 if len(close) >= 6 else 0
    ret_10 = close.pct_change(10).iloc[-1] * 100 if len(close) >= 11 else 0

    macd_bull = macd_l.iloc[-1] > macd_s.iloc[-1]
    macd_rising = bool(len(macd_h) >= 2 and macd_h.iloc[-1] > macd_h.iloc[-2])

    bb_bull = bb.iloc[-1] < 0.5
    bb_bear = bb.iloc[-1] > 0.5

    rsi_val = rsi.iloc[-1]
    rsi_mid = 45 < rsi_val < 55

    score = 0
    if ema_bull: score += 1
    else: score -= 1
    if price_above_ema21: score += 1
    else: score -= 1
    if price_above_ema50: score += 1
    else: score -= 1
    if macd_bull: score += 1
    else: score -= 1
    if macd_rising: score += 0.5
    else: score -= 0.5
    if bb_bull: score += 0.5
    elif bb_bear: score -= 0.5
    if rsi_val > 50: score += 0.5
    else: score -= 0.5
    if ret_5 > 0: score += 0.5
    else: score -= 0.5

    max_score = 7
    strength = abs(score) / max_score

    if score > 1:
        trend = "up"
    elif score < -1:
        trend = "down"
    else:
        trend = "neutral"

    macd_hist_val = macd_h.iloc[-1] if len(macd_h) > 0 else 0
    bb_val = bb.iloc[-1] if len(bb) > 0 else 0.5

    return dict(
        tf=tf_name, trend=trend, strength=round(strength, 2),
        score=round(score, 1), rsi=round(rsi_val, 1),
        macd_bull=macd_bull, macd_rising=macd_rising,
        bb_pct=round(bb_val, 2), ret_5=round(ret_5, 2),
        ema_bull=ema_bull, price_above_ema21=price_above_ema21,
        alignment=score,
    )


def get_multi_tf_alignment():
    tf5 = fetch_tf_data("5m", "2d")
    tf15 = fetch_tf_data("15m", "7d")
    tf1h = fetch_tf_data("1h", "14d")

    results = {}
    if tf5 is not None:
        results["5m"] = analyze_timeframe(tf5, "5m")
    if tf15 is not None:
        results["15m"] = analyze_timeframe(tf15, "15m")
    if tf1h is not None:
        results["1h"] = analyze_timeframe(tf1h, "1h")

    trends = [r["trend"] for r in results.values()]
    up_count = trends.count("up")
    down_count = trends.count("down")
    neutral_count = trends.count("neutral")

    if up_count >= 2:
        alignment = "bullish"
        alignment_score = 1
    elif down_count >= 2:
        alignment = "bearish"
        alignment_score = -1
    elif neutral_count >= 2:
        alignment = "neutral"
        alignment_score = 0
    else:
        mixed = up_count > 0 and down_count > 0
        alignment = "mixed" if mixed else "neutral"
        alignment_score = 0

    strength = 0
    if results:
        strength = sum(r["strength"] for r in results.values()) / len(results)

    return dict(
        alignment=alignment, score=alignment_score,
        strength=round(strength, 2), tfs=results
    )


def get_tf_bonus(tf_result):
    if not tf_result:
        return 0
    alignment = tf_result["alignment"]
    strength = tf_result["strength"]
    score = tf_result["score"]

    if alignment == "bullish" and strength > 0.5:
        return 0.15
    elif alignment == "bullish":
        return 0.08
    elif alignment == "bearish" and strength > 0.5:
        return -0.15
    elif alignment == "bearish":
        return -0.08
    elif alignment == "mixed":
        return -0.05
    return 0
