"""Data fetching and feature engineering for Project Alpha."""

import numpy as np
import pandas as pd
import yfinance as yf
import logging

logger = logging.getLogger(__name__)

SYMBOL = "^NSEI"

def fetch_historical_candles(period="2mo", interval="30m"):
    """Fetch OHLCV data from Yahoo Finance."""
    try:
        df = yf.download(SYMBOL, period=period, interval=interval, progress=False)
        if df.empty:
            df = yf.download(SYMBOL, period="6mo", interval="1h", progress=False)
        if df.empty:
            df = yf.download(SYMBOL, period="1y", interval="1d", progress=False)
        if df.empty:
            return None
        df.columns = ["_".join(c).strip() if isinstance(c, tuple) else c for c in df.columns]
        df = df.reset_index()
        rename_map = {}
        for c in df.columns:
            cl = c.lower().replace(" ", "_")
            if "date" in cl or "time" in cl or "datetime" in cl:
                rename_map[c] = "timestamp"
            elif ("open" in cl) and ("high" not in cl) and ("low" not in cl):
                rename_map[c] = "open"
            elif "high" in cl and "low" not in cl:
                rename_map[c] = "high"
            elif "low" in cl:
                rename_map[c] = "low"
            elif "close" in cl and "volume" not in cl:
                rename_map[c] = "close"
            elif "volume" in cl:
                rename_map[c] = "volume"
        df = df.rename(columns=rename_map)
        cols = [c for c in ["timestamp", "open", "high", "low", "close", "volume"] if c in df.columns]
        df = df[cols].dropna().reset_index(drop=True)
        return df
    except Exception as e:
        logger.error(f"Fetch error: {e}")
        return None


def compute_features(df):
    """Generate feature set from OHLCV data. Returns DataFrame with same index as input."""
    if df is None or len(df) < 30:
        return None

    close = df["close"].astype(float)
    high = df["high"].astype(float)
    low = df["low"].astype(float)
    vol = df["volume"].astype(float)
    result = pd.DataFrame(index=df.index)

    result["close"] = close
    result["open"] = df["open"].astype(float)
    result["high"] = high
    result["low"] = low
    result["volume"] = vol

    # RSI (14)
    delta = close.diff()
    gain = delta.where(delta > 0, 0.0)
    loss = -delta.where(delta < 0, 0.0)
    avg_g = gain.rolling(14, min_periods=14).mean()
    avg_l = loss.rolling(14, min_periods=14).mean()
    rs = avg_g / avg_l.replace(0, np.nan)
    result["rsi_14"] = 100 - (100 / (1 + rs))

    # RSI (7)
    avg_g7 = gain.rolling(7, min_periods=7).mean()
    avg_l7 = loss.rolling(7, min_periods=7).mean()
    rs7 = avg_g7 / avg_l7.replace(0, np.nan)
    result["rsi_7"] = 100 - (100 / (1 + rs7))

    # EMAs
    ema9 = close.ewm(span=9, min_periods=9).mean()
    ema21 = close.ewm(span=21, min_periods=21).mean()
    ema50 = close.ewm(span=50, min_periods=50).mean()
    result["ema_9"] = ema9
    result["ema_21"] = ema21
    result["ema_50"] = ema50
    result["ema_gap_9_21"] = (ema9 - ema21) / ema21 * 100
    result["ema_gap_21_50"] = (ema21 - ema50) / ema50 * 100
    result["price_vs_ema9"] = (close - ema9) / ema9 * 100
    result["price_vs_ema50"] = (close - ema50) / ema50 * 100

    # VWAP
    vwap = (vol * (high + low + close) / 3).rolling(20, min_periods=5).sum() / vol.rolling(20, min_periods=5).sum()
    result["vwap"] = vwap
    result["vwap_dev_pct"] = (close - vwap) / vwap * 100

    # Volume ratio
    vol_sma20 = vol.rolling(20, min_periods=10).mean()
    result["vol_ratio"] = vol / vol_sma20.replace(0, np.nan)
    result["vol_sma20"] = vol_sma20

    # Candle body %
    body = abs(close - df["open"].astype(float))
    candle_range = high - low
    result["body_pct"] = body / candle_range.replace(0, np.nan) * 100

    # Direction trend (last N closes)
    for n in [3, 5, 8]:
        ret = close.pct_change(n)
        result[f"ret_{n}c"] = ret
        result[f"trend_dir_{n}c"] = np.where(ret > 0, 1, np.where(ret < 0, -1, 0))

    # Proximity to recent high/low
    lookback = 20
    roll_high = high.rolling(lookback, min_periods=5).max()
    roll_low = low.rolling(lookback, min_periods=5).min()
    result["proximity_high"] = (close - roll_low) / (roll_high - roll_low).replace(0, np.nan) * 100
    result["proximity_low"] = 100 - result["proximity_high"]

    # ATR
    tr = pd.concat([
        high - low,
        abs(high - close.shift(1)),
        abs(low - close.shift(1))
    ], axis=1).max(axis=1)
    atr14 = tr.rolling(14, min_periods=14).mean()
    result["atr"] = atr14
    result["atr_pct"] = atr14 / close * 100

    # Average candle range
    result["avg_candle_range"] = candle_range.rolling(10, min_periods=5).mean()

    # Fill remaining NaNs
    result = result.bfill().ffill()
    result = result.replace([np.inf, -np.inf], 0)

    return result


def prepare_training_data(features_df, label_series):
    """Align features with labels, drop NaN rows, return (X, y)."""
    combined = features_df.copy()
    combined["label"] = label_series
    combined = combined.dropna(subset=["label"])
    combined = combined.replace([np.inf, -np.inf], 0)
    y = combined["label"].astype(int)
    X = combined.drop(columns=["label"], errors="ignore")
    # Drop non-feature columns
    drop_cols = ["close", "open", "high", "low", "volume", "timestamp",
                 "ema_9", "ema_21", "ema_50", "vwap", "vol_sma20"]
    X = X.drop(columns=[c for c in drop_cols if c in X.columns])
    return X, y
