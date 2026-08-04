"""Compare OLD XOR vs NEW probability blending on identical bullish data."""

import sys, os, logging, warnings
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import os, logging, warnings
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"
warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.ERROR)

import numpy as np
import pandas as pd
from config import Config
from features import compute_features, features_to_array
from model import load_model
from deep_model import load_lstm, predict_lstm_proba

cfg = Config()
xgb = load_model(cfg.MODEL_PATH)
lstm = load_lstm(cfg.LSTM_MODEL_PATH)
xgb_w = cfg.XGB_WEIGHT
lstm_w = 1.0 - xgb_w


def make_bullish(drift=0.002, seed=42):
    n = 300
    np.random.seed(seed)
    closes = [22500]
    for i in range(1, n):
        closes.append(closes[-1] * (1 + drift + np.random.normal(0, 0.002)))
    close = np.array(closes)
    o = close * (1 + np.random.uniform(-0.001, 0.001, n))
    h = np.maximum(o, close) * (1 + abs(np.random.normal(0, 0.0005, n)))
    l = np.minimum(o, close) * (1 - abs(np.random.normal(0, 0.0005, n)))
    v = np.random.randint(50000, 500000, n)
    ts = pd.date_range("2026-06-01", periods=n, freq="15min")
    return pd.DataFrame({"timestamp": ts, "open": o, "high": h, "low": l, "close": close, "volume": v})


results = []
for trial in range(10):
    df = make_bullish(drift=0.0015 + np.random.uniform(0, 0.002), seed=42 + trial)
    feat = compute_features(df)
    arr = features_to_array(feat)

    xgb_proba = xgb.predict_proba(arr.reshape(1, -1))[0]
    lstm_proba_val = predict_lstm_proba(lstm, df)

    xgb_dir = 1 if xgb_proba[1] >= 0.5 else 0
    lstm_dir = 1 if lstm_proba_val >= 0.5 else 0

    # OLD XOR logic
    if xgb_dir == lstm_dir:
        combined_old = xgb_w + lstm_w if xgb_dir == 1 else -(xgb_w + lstm_w)
    else:
        combined_old = xgb_w - lstm_w if xgb_dir == 1 else lstm_w - xgb_w
    old_dir = 1 if combined_old > 0 else 0

    # NEW probability blending
    combined_proba = xgb_proba[1] * xgb_w + lstm_proba_val * lstm_w
    new_dir = 1 if combined_proba >= 0.5 else 0

    results.append({
        "trial": trial + 1,
        "xgb_proba": round(xgb_proba[1], 4),
        "xgb_dir": "BUY" if xgb_dir else "SELL",
        "lstm_proba": round(lstm_proba_val, 4),
        "lstm_dir": "BUY" if lstm_dir else "SELL",
        "blended": round(combined_proba, 4),
        "old_dir": "BUY" if old_dir else "SELL",
        "new_dir": "BUY" if new_dir else "SELL",
    })

# Print table header
print("=" * 90)
print("  BEFORE vs AFTER: HybridModel.predict() on 10 Bullish Market Samples")
print("=" * 90)
print(f"  {'Trial':<6} {'XGB prob':<9} {'XGB dir':<8} {'LSTM prob':<10} {'LSTM dir':<9} {'Blended':<8} {'OLD (XOR)':<10} {'NEW (blend)':<11} {'Net'}")
print("  " + "-" * 84)
old_sells = 0
new_sells = 0
for r in results:
    old_sells += 1 if r["old_dir"] == "SELL" else 0
    new_sells += 1 if r["new_dir"] == "SELL" else 0
    net = "Better" if r["new_dir"] == "BUY" and r["old_dir"] == "SELL" else ("Worse" if r["new_dir"] == "SELL" and r["old_dir"] == "BUY" else "Same")
    print(f"  {r['trial']:<6} {r['xgb_proba']:<9.4f} {r['xgb_dir']:<8} {r['lstm_proba']:<10.4f} {r['lstm_dir']:<9} {r['blended']:<8.4f} {r['old_dir']:<10} {r['new_dir']:<11} {net}")

print("  " + "-" * 84)
print(f"  SUMMARY: old sold {old_sells}/10, new sold {new_sells}/10 on same bullish data")
print(f"  Fix effect: {'+' + str(old_sells - new_sells) + ' fewer false SELLs' if new_sells < old_sells else '0 change (XGB already weak)'}")
print("=" * 90)
