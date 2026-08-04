"""Label generation for Project Alpha.

Generates BUY/SELL/NO_TRADE labels by simulating forward price action:
  BUY (1):  future price hits target % before hitting stop-loss %
  SELL (0): future price hits downside target % before hitting stop-loss %
  NO_TRADE (2): neither condition met within lookahead candles
"""

import numpy as np
import pandas as pd
import logging

logger = logging.getLogger(__name__)

DEFAULT_SL_PCT = 0.3
DEFAULT_TP_PCT = 0.6
DEFAULT_LOOKAHEAD = 6


def generate_labels(df, sl_pct=None, tp_pct=None, lookahead=None):
    """Generate trading labels from OHLCV data.

    Args:
        df: DataFrame with columns open, high, low, close.
        sl_pct: Stop-loss percentage (default 0.3).
        tp_pct: Target percentage (default 0.6).
        lookahead: Number of candles to look forward (default 6).

    Returns:
        pd.Series of int labels: 1=BUY, 0=SELL, 2=NO_TRADE.
    """
    if sl_pct is None:
        sl_pct = DEFAULT_SL_PCT
    if tp_pct is None:
        tp_pct = DEFAULT_TP_PCT
    if lookahead is None:
        lookahead = DEFAULT_LOOKAHEAD

    close = df["close"].astype(float).values
    high = df["high"].astype(float).values
    low = df["low"].astype(float).values
    n = len(close)
    labels = np.full(n, 2, dtype=int)  # default NO_TRADE

    for i in range(n - lookahead):
        entry = close[i]
        sl_buy = entry * (1 - sl_pct / 100)
        tp_buy = entry * (1 + tp_pct / 100)
        sl_sell = entry * (1 + sl_pct / 100)
        tp_sell = entry * (1 - tp_pct / 100)

        buy_hit = False
        sell_hit = False

        for j in range(1, lookahead + 1):
            idx = i + j
            if idx >= n:
                break
            h = high[idx]
            lo = low[idx]

            # BUY check
            if h >= tp_buy:
                buy_hit = True
            if lo <= sl_buy:
                if not buy_hit:
                    buy_hit = False
                    break

            # SELL check
            if lo <= tp_sell:
                sell_hit = True
            if h >= sl_sell:
                if not sell_hit:
                    sell_hit = False
                    break

        # Check which hit first
        buy_candle = None
        sell_candle = None
        for j in range(1, lookahead + 1):
            idx = i + j
            if idx >= n:
                break
            h = high[idx]
            lo = low[idx]
            if buy_candle is None and h >= tp_buy:
                buy_candle = j
            if sell_candle is None and lo <= tp_sell:
                sell_candle = j

        if buy_candle is not None and (sell_candle is None or buy_candle <= sell_candle):
            # Check SL wasn't hit first
            sl_hit_first = False
            for j in range(1, buy_candle):
                if low[i + j] <= sl_buy:
                    sl_hit_first = True
                    break
            if not sl_hit_first:
                labels[i] = 1  # BUY
        elif sell_candle is not None and (buy_candle is None or sell_candle < buy_candle):
            sl_hit_first = False
            for j in range(1, sell_candle):
                if high[i + j] >= sl_sell:
                    sl_hit_first = True
                    break
            if not sl_hit_first:
                labels[i] = 0  # SELL

    return pd.Series(labels, index=df.index)


def label_summary(labels):
    """Print summary statistics of generated labels."""
    counts = pd.Series(labels).value_counts()
    total = len(labels)
    print(f"  Total samples: {total}")
    print(f"  BUY (1):      {counts.get(1, 0)} ({counts.get(1, 0)/total*100:.1f}%)")
    print(f"  SELL (0):     {counts.get(0, 0)} ({counts.get(0, 0)/total*100:.1f}%)")
    print(f"  NO_TRADE (2): {counts.get(2, 0)} ({counts.get(2, 0)/total*100:.1f}%)")
    return counts
