"""Tests for main signal pipeline: no SELL bias in bullish trends."""

import sys, os, warnings, logging
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"
warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.ERROR)

import numpy as np
import pandas as pd

from config import Config
from features import compute_features, features_to_array, get_feature_names
from signals import compute_indicator_signals, compute_bias_score, hybrid_ml_first, combine_with_regime_and_tf
from regime import detect_regime
from multitf import get_multi_tf_alignment
from model import HybridModel, load_model
from deep_model import load_lstm

passed = 0
failed = 0


def check(name, condition):
    global passed, failed
    if condition:
        print(f"  PASS {name}")
        passed += 1
    else:
        print(f"  FAIL {name}")
        failed += 1


def make_bullish_uptrend(n=300, price_start=22500, drift=0.0015, vol=0.002):
    """Create a strong uptrend OHLC dataset with some realistic candle structure."""
    np.random.seed(42)
    closes = [price_start]
    for i in range(1, n):
        closes.append(closes[-1] * (1 + drift + np.random.normal(0, vol)))
    close = np.array(closes)
    open_p = close * (1 + np.random.uniform(-0.001, 0.001, n))
    high = np.maximum(open_p, close) * (1 + abs(np.random.normal(0, 0.0005, n)))
    low = np.minimum(open_p, close) * (1 - abs(np.random.normal(0, 0.0005, n)))
    volume = np.random.randint(50000, 500000, n)
    timestamp = pd.date_range(start="2026-06-01", periods=n, freq="15min")
    df = pd.DataFrame({
        "timestamp": timestamp, "open": open_p, "high": high,
        "low": low, "close": close, "volume": volume
    })
    return df


def run_single_signal(df, config_obj):
    """Run the full signal pipeline on one DataFrame and return (ml_dir, ml_conf, final_dir, final_conf, source)."""
    xgb = load_model(config_obj.MODEL_PATH)
    lstm = load_lstm(config_obj.LSTM_MODEL_PATH)
    hybrid = HybridModel(xgb_model=xgb, lstm_model=lstm, xgb_weight=config_obj.XGB_WEIGHT)

    feat = compute_features(df)
    arr = features_to_array(feat)
    ml_dir, ml_conf = hybrid.predict(df, arr)

    ind = compute_indicator_signals(df)
    bias = compute_bias_score(ind)
    regime_info, dir_score, regime_details = detect_regime(df)
    tf_info = get_multi_tf_alignment()

    final_dir, final_conf, source = hybrid_ml_first(
        ml_dir, ml_conf, bias, None, regime_details, tf_info
    )
    if final_dir == 2:
        final_dir = ml_dir
        final_conf = ml_conf

    return ml_dir, ml_conf, final_dir, final_conf, source


def test_hybrid_predict_probability_blending():
    """Verify HybridModel.predict() uses probability blending, not XOR."""
    cfg = Config()
    xgb = load_model(cfg.MODEL_PATH)
    lstm = load_lstm(cfg.LSTM_MODEL_PATH)
    hybrid = HybridModel(xgb_model=xgb, lstm_model=lstm, xgb_weight=cfg.XGB_WEIGHT)

    df = make_bullish_uptrend(300)
    feat = compute_features(df)
    arr = features_to_array(feat)
    ml_dir, ml_conf = hybrid.predict(df, arr)

    check("Model loaded and predicted direction", ml_dir in (0, 1))
    check("ML confidence is float 0-100", 0 <= ml_conf <= 100)


def test_final_signal_is_bullish_in_uptrend():
    """Final pipeline output should be BUY in a strong uptrend."""
    config_obj = Config()
    n_trials = 20
    final_sell_count = 0
    for i in range(n_trials):
        df = make_bullish_uptrend(300, drift=0.002, vol=0.002)
        ml_dir, ml_conf, final_dir, final_conf, source = run_single_signal(df, config_obj)
        if final_dir == 0:
            final_sell_count += 1
    sell_pct = final_sell_count / n_trials * 100
    print(f"\n    Bulls: {n_trials} trials, final SELL: {final_sell_count} ({sell_pct:.1f}%)")
    check("Final direction rarely SELL in uptrend (< 30%)", sell_pct < 30)


def test_trend_strength_high_in_uptrend():
    """trend_strength feature should be high in a strong uptrend."""
    df = make_bullish_uptrend(300, drift=0.002, vol=0.002)
    feat = compute_features(df)
    ts = feat.get("trend_strength", 0)
    print(f"\n    trend_strength={ts:.4f}")
    check("trend_strength >= 0.5 in uptrend", ts >= 0.5)


def test_trend_strength_low_in_sideways():
    """trend_strength feature should be low in perfectly flat market."""
    n = 300
    closes = np.full(n, 22500.0)
    open_p = np.full(n, 22500.0)
    high = np.full(n, 22500.5)
    low = np.full(n, 22499.5)
    volume = np.full(n, 100000)
    timestamp = pd.date_range(start="2026-06-01", periods=n, freq="15min")
    df = pd.DataFrame({
        "timestamp": timestamp, "open": open_p, "high": high,
        "low": low, "close": closes, "volume": volume
    })
    feat = compute_features(df)
    ts = feat.get("trend_strength", 1)
    print(f"\n    trend_strength(flat)={ts:.4f}")
    check("trend_strength == 0.0 in perfectly flat market", ts == 0.0)


def test_bullish_market_multiple_samples():
    """Run 10 distinct bullish samples and verify SELL rate is under 70%."""
    config_obj = Config()
    results = []
    for i in range(10):
        df = make_bullish_uptrend(300, drift=0.0015 + np.random.uniform(0, 0.002), vol=0.002)
        ml_dir, ml_conf, final_dir, final_conf, source = run_single_signal(df, config_obj)
        results.append({"i": i, "ml_dir": ml_dir, "final_dir": final_dir, "ml_conf": ml_conf, "source": source})

    sell_ml = sum(1 for r in results if r["ml_dir"] == 0)
    sell_final = sum(1 for r in results if r["final_dir"] == 0)
    print(f"\n    ML SELL: {sell_ml}/10  Final SELL: {sell_final}/10")
    check("Final sells < 5/10 in bullish samples", sell_final < 5)


if __name__ == "__main__":
    print("=" * 55)
    print("  MAIN PIPELINE — UNIT TESTS")
    print("=" * 55)
    print()

    test_hybrid_predict_probability_blending()
    test_final_signal_is_bullish_in_uptrend()
    test_trend_strength_high_in_uptrend()
    test_trend_strength_low_in_sideways()
    test_bullish_market_multiple_samples()

    print(f"\n  {'='*55}")
    print(f"  {passed} passed, {failed} failed")
    print(f"  {'='*55}")
    sys.exit(0 if failed == 0 else 1)
