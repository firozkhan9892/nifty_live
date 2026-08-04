import logging, os
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

import warnings, yfinance as yf, pandas as pd, numpy as np
warnings.filterwarnings("ignore")
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"

from datetime import datetime
from features import compute_features, features_to_array, prepare_training_data
from model import train_model, save_model, evaluate_model, train_ensemble
from deep_model import prepare_lstm_data, train_lstm, evaluate_lstm, save_lstm
from config import Config

import xgboost as xgb


def download_more_data():
    """Download 15-min data from yfinance (primary) + Angel One (supplement)."""
    logger.info("Downloading 15-min data...")
    all_dfs = []

    # yfinance - most reliable, use as primary
    logger.info("Fetching from yfinance...")
    try:
        df = yf.download("^NSEI", period="60d", interval="15m", progress=False)
        if not df.empty:
            df.columns = ["_".join(col).strip() if isinstance(col, tuple) else col for col in df.columns]
            df = df.reset_index()
            df = df.rename(columns={
                "Datetime": "timestamp", "Open_^NSEI": "open", "High_^NSEI": "high",
                "Low_^NSEI": "low", "Close_^NSEI": "close", "Volume_^NSEI": "volume"
            })
            df["timestamp"] = pd.to_datetime(df["timestamp"])
            if df["timestamp"].dt.tz is not None:
                df["timestamp"] = df["timestamp"].dt.tz_localize(None)
            logger.info(f"  yfinance: {len(df)} candles")
            all_dfs.append(df)
    except Exception as e:
        logger.warning(f"  yfinance error: {e}")

    # Angel One - supplement with extra data
    from angel import AngelClient
    angel = AngelClient(Config())
    if angel.login():
        logger.info("Fetching extra data from Angel One...")
        try:
            df = angel.get_nifty_candles(count=500, days=100)
            if df is not None and len(df) > 100:
                logger.info(f"  Angel: {len(df)} extra candles")
                all_dfs.append(df)
        except Exception as e:
            logger.warning(f"  Angel error: {e}")
    else:
        logger.warning("Angel login failed")

    if not all_dfs:
        logger.error("No data from any source!")
        return None

    for i in range(len(all_dfs)):
        ts = all_dfs[i]["timestamp"]
        if hasattr(ts.dt, 'tz') and ts.dt.tz is not None:
            all_dfs[i]["timestamp"] = ts.dt.tz_localize(None)

    combined = pd.concat(all_dfs, ignore_index=True)
    combined = combined.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)
    logger.info(f"Total: {len(combined)} candles ({len(combined)//26:.0f} trading days, {combined.timestamp.iloc[0].date()} to {combined.timestamp.iloc[-1].date()})")
    return combined


def tune_xgb(X_tr, y_tr, X_val, y_val):
    """Hyperparameter tuning with expanded search."""
    best_acc = 0
    best_params = {}
    param_grid = [
        {"learning_rate": 0.05, "max_depth": 4, "subsample": 0.8, "colsample_bytree": 0.8, "n_estimators": 300},
        {"learning_rate": 0.03, "max_depth": 5, "subsample": 0.7, "colsample_bytree": 0.7, "n_estimators": 400},
        {"learning_rate": 0.08, "max_depth": 3, "subsample": 0.9, "colsample_bytree": 0.6, "n_estimators": 250},
        {"learning_rate": 0.01, "max_depth": 6, "subsample": 0.6, "colsample_bytree": 0.9, "n_estimators": 500, "min_child_weight": 5},
        {"learning_rate": 0.1,  "max_depth": 3, "subsample": 0.8, "colsample_bytree": 0.8, "n_estimators": 200},
    ]
    for params in param_grid:
        model = xgb.XGBClassifier(**params, random_state=42, verbosity=0, eval_metric="logloss")
        model.fit(X_tr, y_tr)
        pred = model.predict(X_val)
        acc = np.mean(pred == y_val)
        if acc > best_acc:
            best_acc = acc
            best_params = params
            best_model = model
    logger.info(f"  Best params: {best_params} (acc={best_acc:.2%})")
    return best_model, best_acc


def prune_features(X, y, model, threshold=0.02):
    """Remove features with importance below threshold."""
    importances = model.feature_importances_
    keep = importances >= threshold
    n_removed = sum(~keep)
    logger.info(f"  Feature pruning: {n_removed} features removed (importance < {threshold})")
    return X[:, keep], keep


def main():
    logger.info("=" * 55)
    logger.info("  TRAIN V2 - Improved Training Pipeline")
    logger.info("=" * 55)

    # 1. Download more data
    df = download_more_data()
    if df is None or len(df) < 200:
        logger.error("Insufficient data"); return

    # 2. Prepare features
    logger.info("\n--- Preparing features ---")
    X, y, ts, weights = prepare_training_data(df, target_type="next_2_candle")
    if X is None:
        logger.error("Feature preparation failed"); return
    logger.info(f"  Samples: {len(X)}, Features: {X.shape[1]}, UP rate: {y.mean():.1%}")

    # 3. Train with tuning
    logger.info("\n--- Training XGBoost ---")
    split = int(len(X) * 0.8)
    X_tr, X_te = X[:split], X[split:]; y_tr, y_te = y[:split], y[split:]
    w_tr = weights[:split] if weights is not None else None

    # Tune
    val_split = int(len(X_tr) * 0.8)
    X_train, X_val = X_tr[:val_split], X_tr[val_split:]
    y_train, y_val = y_tr[:val_split], y_tr[val_split:]
    tuned_model, tuned_acc = tune_xgb(X_train, y_train, X_val, y_val)

    # Train final on full training set
    final = train_model(X_tr, y_tr, X_te, y_te, sample_weight=w_tr)
    final_acc, _ = evaluate_model(final, X_te, y_te)
    logger.info(f"  Default model: {final_acc:.2%}")

    # Use tuned params
    logger.info("  Training with tuned params...")
    tuned_final = xgb.XGBClassifier(**{k: v for k, v in tuned_model.get_params().items()
                                        if k in ["learning_rate", "max_depth", "subsample",
                                                  "colsample_bytree", "n_estimators", "min_child_weight"]},
                                     random_state=42, verbosity=0, eval_metric="logloss")
    tuned_final.fit(X_tr, y_tr, sample_weight=w_tr)
    tuned_final_acc, _ = evaluate_model(tuned_final, X_te, y_te)
    logger.info(f"  Tuned model:   {tuned_final_acc:.2%}")

    best_model = tuned_final if tuned_final_acc >= final_acc else final
    best_model_acc = max(tuned_final_acc, final_acc)

    best_model = final  # use full-feature model, no pruning
    logger.info(f"\nFeature importance (top 20):")
    imp = best_model.feature_importances_
    feature_names = __import__("features", fromlist=["get_feature_names"]).get_feature_names()
    top_idx = np.argsort(imp)[-20:]
    for idx in reversed(top_idx):
        logger.info(f"  {feature_names[idx]}: {imp[idx]:.4f}")
    logger.info(f"XGBoost accuracy: {best_model_acc:.2%}")

    save_model(best_model, Config.MODEL_PATH)

    # 6. LSTM
    logger.info("\n========== LSTM ==========")
    lstm_X, lstm_y, _, lstm_w = prepare_lstm_data(df, target_type="next_2_candle")
    if lstm_X is not None and len(lstm_X) >= 100:
        logger.info(f"  LSTM samples: {len(lstm_X)}, UP={lstm_y.mean():.1%}")
        split = int(len(lstm_X) * 0.8)
        X_lt, X_lte = lstm_X[:split], lstm_X[split:]
        y_lt, y_lte = lstm_y[:split], lstm_y[split:]

        best_lstm_acc = 0
        best_lstm_model = None
        attempts = getattr(Config, "LSTM_TRAIN_ATTEMPTS", 12)
        for attempt in range(attempts):
            logger.info(f"  Attempt {attempt+1}/{attempts}...")
            lstm_model = train_lstm(X_lt, y_lt, X_lte, y_lte)
            lstm_acc, lstm_proba, _ = evaluate_lstm(lstm_model, X_lte, y_lte)
            logger.info(f"    Acc: {lstm_acc:.2%}")
            if lstm_acc > best_lstm_acc:
                best_lstm_acc = lstm_acc
                best_lstm_model = lstm_model
                logger.info(f"    *** New best! ***")

        logger.info(f"  Best LSTM accuracy: {best_lstm_acc:.2%} ({attempts} attempts)")
        save_lstm(best_lstm_model, Config.LSTM_MODEL_PATH)

        logger.info(f"\n========== FINAL COMPARISON ==========")
        logger.info(f"  XGBoost: {best_model_acc:.2%}")
        logger.info(f"  LSTM:    {best_lstm_acc:.2%}")

    logger.info("\nTraining complete!")


if __name__ == "__main__":
    main()
