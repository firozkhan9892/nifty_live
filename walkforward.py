import os, sys, logging, json
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"
import warnings
warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.ERROR)

import numpy as np
import pandas as pd
from datetime import datetime, timedelta

from features import compute_features, features_to_array
from signals import compute_indicator_signals, compute_bias_score, combine_ml_and_indicators
from model import train_model, save_model, evaluate_model, train_ensemble
from deep_model import prepare_lstm_data, train_lstm, evaluate_lstm
from config import Config

config = Config()
OUTPUT = os.path.join(os.path.dirname(__file__), "walkforward_results.json")

print("=" * 60)
print("  WALK-FORWARD TESTING")
print("=" * 60)

import yfinance as yf
print("\nDownloading max data...")
df = yf.download("^NSEI", period="max", interval="15m", progress=False)
if df.empty:
    print("No data"); exit()
df.columns = ["_".join(col).strip() if isinstance(col, tuple) else col for col in df.columns]
df = df.reset_index().rename(columns={"Datetime": "timestamp",
    "Open_^NSEI": "open", "High_^NSEI": "high", "Low_^NSEI": "low",
    "Close_^NSEI": "close", "Volume_^NSEI": "volume"}).dropna().reset_index(drop=True)
print(f"  Total: {len(df)} candles ({df.timestamp.iloc[0].date()} to {df.timestamp.iloc[-1].date()})")

df = df[df["timestamp"].dt.weekday < 5].reset_index(drop=True)
df["week"] = df["timestamp"].dt.isocalendar().week.astype(int)
df["year"] = df["timestamp"].dt.year
df["week_key"] = df["year"].astype(str) + "-W" + df["week"].astype(str).str.zfill(2)
weeks = sorted(df["week_key"].unique())
print(f"  Weeks: {len(weeks)}")

if len(weeks) < 8:
    print("Need at least 8 weeks of data"); exit()

results = []
for test_idx in range(4, len(weeks)):
    train_weeks = weeks[:test_idx]
    test_week = weeks[test_idx]
    train = df[df["week_key"].isin(train_weeks)].reset_index(drop=True)
    test = df[df["week_key"] == test_week].reset_index(drop=True)
    if len(train) < 200 or len(test) < 20:
        continue

    X_tr, y_tr = [], []
    for i in range(55, len(train) - 1):
        chunk = train.iloc[:i + 1]
        feat = compute_features(chunk)
        if feat is None: continue
        arr = features_to_array(feat)
        X_tr.append(arr)
        fut = 1 if train["close"].iloc[i + 1] > train["close"].iloc[i] else 0
        y_tr.append(fut)
    if len(X_tr) < 50:
        continue
    X_tr = np.array(X_tr)
    y_tr = np.array(y_tr)
    X_va = X_tr[-int(len(X_tr)*0.2):]
    y_va = y_tr[-int(len(y_tr)*0.2):]
    X_tr = X_tr[:-int(len(X_tr)*0.2)]
    y_tr = y_tr[:-int(len(y_tr)*0.2)]

    xgb = train_model(X_tr, y_tr, X_va, y_va)
    acc, _ = evaluate_model(xgb, X_va, y_va)

    lstm_X, lstm_y, _, _ = prepare_lstm_data(train)
    if lstm_X is not None and len(lstm_X) >= 100:
        split = int(len(lstm_X) * 0.8)
        lstm = train_lstm(lstm_X[:split], lstm_y[:split], lstm_X[split:], lstm_y[split:])
        l_acc, _, _ = evaluate_lstm(lstm, lstm_X[split:], lstm_y[split:])
    else:
        l_acc = 0

    test_signals = []
    for i in range(55, len(test) - 1):
        chunk = test.iloc[:i + 1]
        feat = compute_features(chunk)
        if feat is None: continue
        arr = features_to_array(feat)
        proba = xgb.predict_proba(arr.reshape(1, -1))[0]
        conf = max(proba) * 100
        dir_pred = 1 if proba[1] >= 0.5 else 0
        fut_close = test["close"].iloc[i + 1]
        actual = 1 if fut_close > test["close"].iloc[i] else 0
        entry = test["close"].iloc[i]
        pnl = (fut_close - entry) / entry * 100 * (1 if dir_pred == 1 else -1)
        test_signals.append({"conf": conf, "correct": dir_pred == actual, "pnl": pnl})

    tf = [s for s in test_signals if s["conf"] >= 60]
    wr = sum(1 for s in tf if s["correct"]) / len(tf) * 100 if tf else 0
    total_pnl = sum(s["pnl"] for s in tf)
    row = {"train_weeks": len(train_weeks), "test_week": test_week,
        "train_acc": round(acc * 100, 1), "lstm_acc": round(l_acc * 100, 1),
        "signals": len(tf), "win_rate": round(wr, 1), "total_pnl": round(total_pnl, 2)}
    results.append(row)
    print(f"  Train {len(train_weeks):>2}w | Test {test_week} | Signals: {len(tf):>3} | WR: {wr:>5.1f}% | P&L: {total_pnl:>+6.2f}%")

with open(OUTPUT, "w") as f:
    json.dump(results, f, indent=2)

print(f"\n{'='*60}")
print(f"  WALK-FORWARD SUMMARY")
print(f"  {'='*60}")
print(f"  {'Weeks':<8} {'Signals':<10} {'Win Rate':<12} {'Avg P&L':<12} {'Positive':<10}")
print(f"  {'-'*8} {'-'*10} {'-'*12} {'-'*12} {'-'*10}")
pos_weeks = sum(1 for r in results if r["total_pnl"] > 0)
for bucket in [4, 8, 12, 20]:
    subset = [r for r in results if r["train_weeks"] >= bucket]
    if not subset: continue
    avg_wr = np.mean([r["win_rate"] for r in subset])
    avg_pnl = np.mean([r["total_pnl"] for r in subset])
    pos = sum(1 for r in subset if r["total_pnl"] > 0)
    print(f"  >={bucket:<5} {np.mean([r['signals'] for r in subset]):<10.0f} {avg_wr:<11.1f}% {avg_pnl:<+11.2f}% {pos}/{len(subset):<7}")

avg_wr = np.mean([r["win_rate"] for r in results])
avg_pnl = np.mean([r["total_pnl"] for r in results])
print(f"  {'='*60}")
print(f"  Overall: WR {avg_wr:.1f}% | Avg P&L {avg_pnl:+.2f}% | Positive weeks: {pos_weeks}/{len(results)}")
print(f"  {'='*60}")
