"""Standalone backtest: sklearn model on NIFTY daily data.

Trains on 70% of data (chronological), tests on 30%.
Simulates: long when model predicts UP, flat otherwise.
Reports total return, trades, win rate, max drawdown, and buy-and-hold
comparison.
"""

from __future__ import annotations

import datetime
import warnings
from typing import Any

import numpy as np
import yfinance as yf

warnings.filterwarnings("ignore")

# ── config ──────────────────────────────────────────────────────────────
SYMBOL_YC = "^NSEI"
SYMBOL_NAME = "NIFTY"
TRAIN_PCT = 0.70
HORIZON = 1
MODEL_TYPE = "sklearn"
# flat threshold for classification labels
FLAT_THRESHOLD_PCT = 0.5

# ── fetch data ──────────────────────────────────────────────────────────
print("=" * 60)
print("NIFTY SKLEARN BACKTEST")
print("=" * 60)

raw = yf.download(SYMBOL_YC, period="3y", interval="1d", auto_adjust=True)
close_series = raw["Close"][SYMBOL_YC] if isinstance(raw.columns, type(raw.columns)) else raw["Close"]
opens = raw["Open"][SYMBOL_YC] if isinstance(raw.columns, type(raw.columns)) else raw["Open"]
highs = raw["High"][SYMBOL_YC] if isinstance(raw.columns, type(raw.columns)) else raw["High"]
lows = raw["Low"][SYMBOL_YC] if isinstance(raw.columns, type(raw.columns)) else raw["Low"]
volumes = raw["Volume"][SYMBOL_YC] if isinstance(raw.columns, type(raw.columns)) else raw["Volume"]

print(f"\nData: {len(close_series)} daily candles")
print(f"Range: {close_series.index[0].date()} -> {close_series.index[-1].date()}")
print(f"Close: {close_series.iloc[0]:,.2f} -> {close_series.iloc[-1]:,.2f}")

# ── build candles ───────────────────────────────────────────────────────
from alpha.intelligence.market_data.models import Candle, TimeFrame

candles: list[Candle] = []
for i in range(len(close_series)):
    dt = close_series.index[i]
    ts = datetime.datetime(dt.year, dt.month, dt.day, 9, 15, tzinfo=datetime.timezone.utc)
    candles.append(Candle(
        instrument=SYMBOL_NAME,
        interval=TimeFrame.D1,
        timestamp=ts,
        open=float(opens.iloc[i]),
        high=float(highs.iloc[i]),
        low=float(lows.iloc[i]),
        close=float(close_series.iloc[i]),
        volume=int(volumes.iloc[i]),
    ))

close_prices = [c.close for c in candles]

# ── split ───────────────────────────────────────────────────────────────
split_idx = int(len(candles) * TRAIN_PCT)
train_candles = candles[:split_idx]
test_candles = candles[split_idx:]
train_close = close_prices[:split_idx]
test_close = close_prices[split_idx:]

print(f"\nTrain: {len(train_candles)} candles ({close_series.index[0].date()} -> {close_series.index[split_idx - 1].date()})")
print(f"Test:  {len(test_candles)} candles ({close_series.index[split_idx].date()} -> {close_series.index[-1].date()})")

# ── build features ──────────────────────────────────────────────────────
from alpha.intelligence.features.pipeline import build_default_pipeline

pipeline, _ = build_default_pipeline(instrument=SYMBOL_NAME, timeframe=TimeFrame.D1)
train_fs = pipeline.run(train_candles, instrument=SYMBOL_NAME)

clean_features = [
    n for n in train_fs.feature_names
    if not all(v.features.get(n) != v.features.get(n) for v in train_fs.vectors)
]
print(f"\nFeature calculators: {len(pipeline._calculators)}")
print(f"Clean features:     {len(clean_features)} of {len(train_fs.feature_names)}")

# ── train ───────────────────────────────────────────────────────────────
from alpha.ml.models import DatasetConfig, LabelConfig, LabelType, MLConfig, TrainTestSplitConfig, SplitMethod
from alpha.ml.pipeline import MLPipeline

ml_config = MLConfig(
    enabled=True,
    model_type=MODEL_TYPE,
    labels=LabelConfig(horizon=HORIZON, label_type=LabelType.CLASSIFICATION,
                        flat_threshold_pct=FLAT_THRESHOLD_PCT),
    split=TrainTestSplitConfig(method=SplitMethod.CHRONOLOGICAL, train_pct=TRAIN_PCT),
    dataset=DatasetConfig(min_samples=1, feature_columns=clean_features),
)
ml = MLPipeline(config=ml_config)
train_result = ml.run(train_fs, train_close, instrument=SYMBOL_NAME)
print(f"\nTraining: {train_result.model_id[:16]}")
print(f"  Train samples: {train_result.n_train}")
print(f"  Test samples:  {train_result.n_test}")
for k in ("accuracy", "f1", "precision", "recall"):
    if k in train_result.train_metrics:
        print(f"  Train {k}: {train_result.train_metrics[k]:.4f}")
    if k in train_result.test_metrics:
        print(f"  Test  {k}: {train_result.test_metrics[k]:.4f}")
majority = max(train_result.label_distribution, key=train_result.label_distribution.get)
baseline = max(train_result.label_distribution.values()) / sum(train_result.label_distribution.values())
print(f"  Majority baseline accuracy: {baseline:.2%} ({majority})")

# ── backtest on test set ────────────────────────────────────────────────
print()

# Predict on test candles
test_fs_all = pipeline.run(test_candles, instrument=SYMBOL_NAME)
test_fs = None
from alpha.intelligence.features.models import FeatureVector
for v in test_fs_all.vectors:
    feat_arr = np.array([v.features.get(n, float("nan")) for n in clean_features], dtype=float)
    if np.any(np.isnan(feat_arr)):
        continue
    # Only keep clean features
    filtered_v = FeatureVector(timestamp=v.timestamp, features={n: v.features[n] for n in clean_features})
    if test_fs is None:
        from alpha.intelligence.features.pipeline import FeatureSet
        test_fs = FeatureSet(instrument=test_fs_all.instrument, timeframe=test_fs_all.timeframe, vectors=[])
    test_fs.vectors.append(filtered_v)

if test_fs is None:
    print("No valid test vectors after NaN filtering — cannot backtest.")
    exit(0)

pred_result = ml.predict(train_result.model_id, test_fs)
labels = pred_result.predictions
probs = pred_result.probabilities

# Build price-aligned arrays — "close" is not a named feature, so
# we map each vector back to its corresponding test candle.
ts_to_price: dict[datetime.datetime, float] = {c.timestamp: c.close for c in test_candles}
pred_dates: list[datetime.date] = []
pred_prices: list[float] = []
clean_labels: list[float] = []
clean_probs: list[float] = []
for i, v in enumerate(test_fs.vectors):
    price = ts_to_price.get(v.timestamp)
    if price is None or np.isnan(price):
        continue
    pred_dates.append(v.timestamp.date())
    pred_prices.append(price)
    clean_labels.append(labels[i])
    if probs is not None and i < len(probs):
        clean_probs.append(probs[i])

labels = clean_labels
probs = clean_probs if clean_probs else None

print(f"Test vectors: {len(test_fs_all.vectors)} raw, {len(pred_dates)} valid (NaN removed)")
print()

# ── trade simulation ───────────────────────────────────────────────────
initial_capital = 100_000.0
cash = initial_capital
position = 0  # 0 = flat, 1 = long
shares = 0.0
entry_price = 0.0
trades: list[dict[str, Any]] = []
equity_curve: list[float] = []
exposure_days: float = 0.0

# Build date->signal and date->prob maps from predictions
date_to_signal: dict[datetime.date, float] = {}
date_to_prob: dict[datetime.date, float] = {}
for i in range(len(labels)):
    d = pred_dates[i]
    px = pred_prices[i]
    if not np.isnan(px):
        date_to_signal[d] = labels[i]
        if probs is not None and i < len(probs):
            date_to_prob[d] = float(probs[i])

# Walk through every test candle chronologically
for c in test_candles:
    d = c.timestamp.date()
    price = c.close
    signal = date_to_signal.get(d, 1.0)  # FLAT default if no prediction

    # Daily mark-to-market
    if position == 1:
        equity = cash + shares * price
        exposure_days += 1
    else:
        equity = cash
    equity_curve.append(equity)

    # Signal execution
    if signal == 2.0 and position == 0:
        # Enter long — all cash converted to shares
        shares = cash / price
        entry_price = price
        cash = 0.0
        position = 1
        trades.append({
            "entry_date": d,
            "entry_price": price,
            "side": "LONG",
            "signal": "UP",
            "prob": date_to_prob.get(d),
        })
    elif signal in (0.0, 1.0) and position == 1:
        # Exit long
        cash = shares * price
        pnl_pct = (price - entry_price) / entry_price * 100
        if trades:
            trades[-1].update({
                "exit_date": d,
                "exit_price": price,
                "pnl_pct": round(pnl_pct, 2),
            })
        position = 0
        shares = 0.0

# Close any open position at end
if position == 1:
    final_price = test_candles[-1].close
    cash = shares * final_price
    pnl_pct = (final_price - entry_price) / entry_price * 100
    if trades:
        trades[-1].update({
            "exit_date": test_candles[-1].timestamp.date(),
            "exit_price": final_price,
            "pnl_pct": round(pnl_pct, 2),
        })
    position = 0
    shares = 0.0

final_equity = cash
total_return_pct = (final_equity / initial_capital - 1) * 100

# Win rate
wins = sum(1 for t in trades if t.get("pnl_pct", 0) > 0)
losses = sum(1 for t in trades if t.get("pnl_pct", 0) <= 0)

# Max drawdown from daily equity curve
peak_curve: list[float] = []
for eq in equity_curve:
    peak_curve.append(max(peak_curve[-1], eq) if peak_curve else eq)
dd_pcts = [
    (eq - peak) / peak * 100
    for eq, peak in zip(equity_curve, peak_curve)
]
max_dd = min(dd_pcts) if dd_pcts else 0.0

# Buy & hold on test set
test_start_close = test_close[0]
test_end_close = test_close[-1]
bnh_return = (test_end_close / test_start_close - 1) * 100

# ── report ──────────────────────────────────────────────────────────────
print()
print(f"  Initial capital:  Rs.{initial_capital:,.0f}")
print(f"  Final equity:     Rs.{final_equity:,.2f}")
print(f"  Total return:     {total_return_pct:+.2f}%")
print(f"  Buy & hold:       {bnh_return:+.2f}%")
print(f"  vs benchmark:     {total_return_pct - bnh_return:+.2f}%")
print(f"  Number of trades: {len(trades)}")
if trades:
    print(f"  Win rate:         {wins}/{len(trades)} = {wins/len(trades)*100:.1f}%")
    winning_trades = [t for t in trades if t.get("pnl_pct", 0) > 0]
    losing_trades = [t for t in trades if t.get("pnl_pct", 0) <= 0]
    if winning_trades:
        avg_win = np.mean([t["pnl_pct"] for t in winning_trades])
        print(f"  Avg win:          {avg_win:+.2f}%")
    if losing_trades:
        avg_loss = np.mean([t["pnl_pct"] for t in losing_trades])
        print(f"  Avg loss:         {avg_loss:+.2f}%")
    profit_factor = abs(sum(t["pnl_pct"] for t in winning_trades)) / abs(sum(t["pnl_pct"] for t in losing_trades)) if losing_trades and abs(sum(t["pnl_pct"] for t in losing_trades)) > 0 else float("inf")
    print(f"  Profit factor:    {profit_factor:.2f}")
print(f"  Max drawdown:     {max_dd:.2f}%")
print(f"  Days in market:   {exposure_days:.0f} / {len(equity_curve)} ({exposure_days/len(equity_curve)*100:.1f}%)")
print()

# Honest assessment
if total_return_pct < 0:
    print("! VERDICT: Strategy LOST money in the test period.")
elif total_return_pct < bnh_return * 0.5:
    print("! VERDICT: Positive return but significantly UNDERPERFORMED buy-and-hold.")
elif total_return_pct < bnh_return:
    print("! VERDICT: Positive return but UNDERPERFORMS buy-and-hold.")
else:
    print("* VERDICT: Strategy BEAT buy-and-hold in the test period.")
print()

print("Sample trades:")
for t in trades[:10]:
    d = t.get("entry_date", "?")
    pnl = t.get("pnl_pct", 0)
    print(f"  {d}  LONG  {t.get('signal','?')}  pnl={pnl:+.2f}%  prob={t.get('prob',0):.2%}")

import shutil
shutil.rmtree(ml.registry.model_dir(train_result.model_id), ignore_errors=True)
