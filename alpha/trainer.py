"""XGBoost training pipeline for Project Alpha."""
import os
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"

import sys, logging, json, pickle
import numpy as np
import pandas as pd
import yfinance as yf
import warnings
warnings.filterwarnings("ignore")

import xgboost as xgb
from sklearn.model_selection import train_test_split

from alpha.data import fetch_historical_candles, compute_features, prepare_training_data
from alpha.labeler import generate_labels, label_summary
from alpha.validator import evaluate_model

logger = logging.getLogger(__name__)

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MODELS_DIR = os.path.join(BASE_DIR, "models")
DEFAULT_MODEL_PATH = os.path.join(MODELS_DIR, "latest_model.json")

TRAIN_CONFIG = {
    "period": "6mo",
    "interval": "15m",
    "sl_pct": 0.3,
    "tp_pct": 0.6,
    "lookahead": 6,
    "test_size": 0.2,
    "xgb_params": {
        "n_estimators": 300,
        "max_depth": 6,
        "learning_rate": 0.05,
        "subsample": 0.8,
        "colsample_bytree": 0.8,
        "min_child_weight": 3,
        "gamma": 0.1,
        "random_state": 42,
        "eval_metric": "mlogloss",
    },
    "num_classes": 3,
}


def train(config=None):
    """Run full training pipeline."""
    if config is None:
        config = TRAIN_CONFIG.copy()

    print("=" * 55)
    print("  PROJECT ALPHA — AUTO TRAINING ENGINE")
    print("=" * 55)
    print()

    # 1. Fetch data
    print("[1/5] Fetching historical candles...")
    df = fetch_historical_candles(config["period"], config["interval"])
    if df is None or len(df) < 100:
        print("  ERROR: Insufficient historical data")
        return None
    print(f"  Loaded {len(df)} candles")

    # 2. Generate features
    print("[2/5] Computing features...")
    features = compute_features(df)
    if features is None or len(features) < 50:
        print("  ERROR: Feature computation failed")
        return None
    print(f"  {len(features)} rows, {len(features.columns)} features")

    # 3. Generate labels
    print("[3/5] Generating labels...")
    labels = generate_labels(
        df,
        sl_pct=config["sl_pct"],
        tp_pct=config["tp_pct"],
        lookahead=config["lookahead"],
    )
    label_summary(labels)

    # 4. Prepare & split
    print("[4/5] Preparing training data...")
    X, y = prepare_training_data(features, labels)
    if len(X) < 50:
        print("  ERROR: Not enough labeled samples")
        return None
    print(f"  Feature matrix: {X.shape}")
    print(f"  Label distribution: {pd.Series(y).value_counts().to_dict()}")

    X_train, X_test, y_train, y_test = train_test_split(
        X, y, test_size=config["test_size"], random_state=42, stratify=y
    )
    print(f"  Train: {len(X_train)} | Test: {len(X_test)}")

    # 5. Train
    print("[5/5] Training XGBoost model...")
    num_class = config["num_classes"]
    params = config["xgb_params"].copy()
    params["objective"] = "multi:softprob"
    params["num_class"] = num_class

    model = xgb.XGBClassifier(**params)
    model.fit(
        X_train, y_train,
        eval_set=[(X_test, y_test)],
        verbose=False,
    )

    # Evaluate
    print()
    print("  VALIDATION METRICS")
    print(f"  {'='*40}")
    metrics = evaluate_model(model, X_test, y_test, class_names=["SELL", "BUY", "NO_TRADE"])

    # Save
    os.makedirs(MODELS_DIR, exist_ok=True)
    model.save_model(DEFAULT_MODEL_PATH)
    print(f"\n  Model saved to: {DEFAULT_MODEL_PATH}")

    # Save config alongside
    config_path = os.path.join(MODELS_DIR, "latest_config.json")
    with open(config_path, "w") as f:
        json.dump({**config, "metrics": metrics}, f, indent=2, default=str)
    print(f"  Config saved to: {config_path}")

    # Feature importance
    if hasattr(model, "feature_importances_"):
        importances = sorted(
            zip(X.columns, model.feature_importances_),
            key=lambda x: x[1], reverse=True
        )
        print(f"\n  Top 10 Features:")
        for name, score in importances[:10]:
            print(f"    {name:<25s} {score:.4f}")

    print(f"\n  {'='*55}")
    print(f"  TRAINING COMPLETE")
    print(f"  {'='*55}")
    return model


def load_trained_model(path=None):
    """Load the trained model from disk."""
    if path is None:
        path = DEFAULT_MODEL_PATH
    if not os.path.exists(path):
        logger.error(f"Model not found at {path}")
        return None
    model = xgb.XGBClassifier()
    model.load_model(path)
    logger.info(f"Loaded model from {path}")
    return model


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    train()
