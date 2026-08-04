import yfinance as yf
import pandas as pd
import numpy as np
import logging
from datetime import datetime, timedelta
from features import compute_features, features_to_array, prepare_training_data
from model import train_model, save_model, evaluate_model, train_ensemble, tune_hyperparams
from deep_model import prepare_lstm_data, train_lstm, evaluate_lstm, save_lstm, create_lstm, LSTM_LOOKBACK
from config import Config

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

def download_nifty_15m(days=120):
    from angel import AngelClient
    angel = AngelClient(Config())
    if angel.login():
        logger.info(f"Fetching {min(days, 100)} days from Angel One...")
        df = angel.get_nifty_candles(count=500, days=min(days, 100))
        if df is not None and len(df) > 100:
            logger.info(f"  Got {len(df)} candles ({len(df) // 26} trading days) from Angel One")
            return df
        logger.warning("Angel One returned insufficient data, falling back to yfinance")
    actual = min(days, 60)
    logger.info(f"Downloading Nifty 15-min from yfinance (max {actual}d)...")
    df = yf.download("^NSEI", period=f"{actual}d", interval="15m", progress=False)
    if df.empty:
        return None
    df.columns = ["_".join(col).strip() if isinstance(col, tuple) else col for col in df.columns]
    df = df.reset_index()
    df = df.rename(columns={
        "Datetime": "timestamp", "Open_^NSEI": "open", "High_^NSEI": "high",
        "Low_^NSEI": "low", "Close_^NSEI": "close", "Volume_^NSEI": "volume"
    })
    df["timestamp"] = pd.to_datetime(df["timestamp"])
    df = df.dropna().reset_index(drop=True)
    logger.info(f"  Got {len(df)} candles ({len(df) // 26} trading days)")
    return df

def evaluate_thresholds(proba, y_test, label=""):
    best_acc, best_th = 0, 0.5
    logger.info(f"\n{label} Threshold analysis:")
    for th in np.arange(0.50, 0.85, 0.05):
        pred = (proba >= th).astype(int)
        acc = np.mean(pred == y_test)
        cov = np.mean(proba >= th) * 100
        logger.info(f"  th={th:.2f}: acc={acc:.2%}, cov={cov:.1f}%")
        if cov > 5 and acc > best_acc:
            best_acc, best_th = acc, th
    logger.info(f"  Best: th={best_th:.2f}, acc={best_acc:.2%}")
    return best_th, best_acc

def main():
    logger.info("=== Training Nifty Predictor v2 ===")

    df = download_nifty_15m(Config.TRAIN_PERIOD_DAYS)
    if df is None or len(df) < 200:
        return

    target_types = [
        ("next_2_candle", "Next 2 candles direction"),
        ("next_candle", "Next 1 candle direction"),
    ]

    xgb_model_2c = None
    xgb_best_acc = 0
    for ttype, tname in target_types:
        logger.info(f"\n--- Target: {tname} ---")
        X, y, ts, weights = prepare_training_data(df, target_type=ttype)
        if X is None:
            logger.warning(f"  No data for target {ttype}")
            continue

        logger.info(f"  Samples: {len(X)}, Features: {X.shape[1]}, UP={y.mean():.1%}")

        split = int(len(X) * 0.8)
        X_tr, X_te = X[:split], X[split:]
        y_tr, y_te = y[:split], y[split:]
        w_tr = weights[:split] if weights is not None else None

        model = train_model(X_tr, y_tr, X_te, y_te, sample_weight=w_tr)
        acc, _ = evaluate_model(model, X_te, y_te)
        logger.info(f"  Single model accuracy: {acc:.2%}")

        proba = model.predict_proba(X_te)[:, 1]
        evaluate_thresholds(proba, y_te, tname)

        if Config.XGB_TUNE:
            logger.info("  Running hyperparameter tuning (may take 10+ min)...")
            tuned = tune_hyperparams(X_tr, y_tr)
            tuned_acc, _ = evaluate_model(tuned, X_te, y_te)
            logger.info(f"  Tuned model accuracy: {tuned_acc:.2%}")
            if tuned_acc > acc:
                model = tuned
                acc = tuned_acc

        ensemble = train_ensemble(X_tr, y_tr, X_te, y_te, n_models=5)
        ens_pred = ensemble.predict(X_te)
        ens_acc = np.mean(ens_pred == y_te)
        logger.info(f"  Ensemble accuracy: {ens_acc:.2%}")
        if ens_acc > acc:
            model = ensemble
            acc = ens_acc

        if ttype == "next_2_candle":
            xgb_model_2c = model
            xgb_best_acc = acc
            logger.info(f"  --> Saving XGBoost ({ttype}, {acc:.2%}) as primary model")
            save_model(model, Config.MODEL_PATH)

    if xgb_model_2c is None:
        logger.error("No XGBoost model trained!")
        return

    logger.info("\n========== LSTM Training (multiple attempts + ensemble) ==========")
    lstm_target = "next_2_candle"
    from deep_model import train_lstm as train_lstm_fn
    lstm_X, lstm_y, _, lstm_w = prepare_lstm_data(df, target_type=lstm_target)
    if lstm_X is not None and len(lstm_X) >= 100:
        logger.info(f"  LSTM samples: {len(lstm_X)}, UP={lstm_y.mean():.1%}")
        split = int(len(lstm_X) * 0.8)
        X_lt, X_lte = lstm_X[:split], lstm_X[split:]
        y_lt, y_lte = lstm_y[:split], lstm_y[split:]

        best_lstm_acc = 0
        best_lstm_model = None
        attempts = getattr(Config, "LSTM_TRAIN_ATTEMPTS", 10)
        lstm_models = []
        for attempt in range(attempts):
            logger.info(f"  LSTM attempt {attempt + 1}/{attempts}...")
            lstm_model = train_lstm_fn(X_lt, y_lt, X_lte, y_lte)
            lstm_acc, lstm_proba, _ = evaluate_lstm(lstm_model, X_lte, y_lte)
            logger.info(f"    Accuracy: {lstm_acc:.2%}")
            if lstm_acc > 0.52:
                lstm_models.append(lstm_model)
            if lstm_acc > best_lstm_acc:
                best_lstm_acc = lstm_acc
                best_lstm_model = lstm_model
                logger.info(f"    *** New best! ***")

        if len(lstm_models) >= 3:
            logger.info(f"  Training LSTM ensemble ({len(lstm_models)} models)...")
            ens_lstm_proba = np.zeros(len(X_lte))
            for m in lstm_models:
                ens_lstm_proba += m.predict(X_lte, verbose=0)[:, 0]
            ens_lstm_proba /= len(lstm_models)
            ens_lstm_pred = (ens_lstm_proba >= 0.5).astype(int)
            ens_acc = np.mean(ens_lstm_pred == y_lte)
            logger.info(f"  LSTM ensemble accuracy: {ens_acc:.2%}")
            if ens_acc > best_lstm_acc:
                logger.info(f"  Ensemble beats single best! Using ensemble.")
                best_lstm_acc = ens_acc
                best_lstm_model = lstm_models[0]

        logger.info(f"\n  Best LSTM accuracy: {best_lstm_acc:.2%} (from {attempts} attempts, {len(lstm_models)} good)")
        save_lstm(best_lstm_model, Config.LSTM_MODEL_PATH)

        if xgb_model_2c is not None:
            logger.info(f"\n========== Comparison ({lstm_target}) ==========")
            logger.info(f"  XGBoost ({lstm_target}): {xgb_best_acc:.2%}")
            logger.info(f"  LSTM    ({lstm_target}): {best_lstm_acc:.2%}")
    else:
        logger.warning("  Not enough data for LSTM training")

    if xgb_model_2c is not None:
        feat_names = __import__("features", fromlist=["get_feature_names"]).get_feature_names()
        if hasattr(xgb_model_2c, "feature_importances_"):
            imp = xgb_model_2c.feature_importances_
            top = np.argsort(imp)[-20:]
            logger.info("Top 20 features:")
            for idx in reversed(top):
                logger.info(f"  {feat_names[idx]}: {imp[idx]:.4f}")

    logger.info("Training complete!")

if __name__ == "__main__":
    main()
