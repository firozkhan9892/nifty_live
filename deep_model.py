import numpy as np
import pandas as pd
import logging
import os

logger = logging.getLogger(__name__)

LSTM_LOOKBACK = 20

def prepare_lstm_features(df):
    df = df.copy()
    close = df["close"]
    high = df["high"]
    low = df["low"]
    open_ = df["open"]
    volume = df["volume"]
    candle_range = (high - low).replace(0, np.nan)

    feats = pd.DataFrame({
        "close_ratio": close / close.shift(1),
        "range_ratio": (high - low) / close.replace(0, np.nan),
        "body_ratio": (close - open_).abs() / candle_range,
        "upper_wick": (high - np.maximum(open_, close)) / candle_range,
        "lower_wick": (np.minimum(open_, close) - low) / candle_range,
        "return_1": close / open_ - 1,
        "volume_norm": volume / volume.rolling(20).mean().replace(0, np.nan),
        "close_position": (close - low) / candle_range,
    })
    return feats.fillna(0).replace([np.inf, -np.inf], 0)

def create_sequences(feature_df, lookback=LSTM_LOOKBACK):
    values = feature_df.values
    return np.array([values[i - lookback:i] for i in range(lookback, len(values))])

def prepare_lstm_data(df, target_type="next_2_candle"):
    df = df.copy().reset_index(drop=True)
    if target_type == "next_2_candle":
        df["target"] = (df["close"].shift(-2) > df["close"]).astype(int)
    elif target_type == "next_candle":
        df["target"] = (df["close"].shift(-1) > df["close"]).astype(int)
    else:
        return None, None, None, None
    df = df.dropna(subset=["target"]).reset_index(drop=True)
    feat_df = prepare_lstm_features(df)
    if len(feat_df) <= LSTM_LOOKBACK:
        return None, None, None, None
    X, y, ts, weights = [], [], [], []
    for i in range(LSTM_LOOKBACK, len(feat_df)):
        X.append(feat_df.iloc[i - LSTM_LOOKBACK:i].values)
        y.append(int(df.iloc[i]["target"]))
        ts.append(df.iloc[i].get("timestamp", i))
        ret = abs(df["close"].pct_change(-1).iloc[i]) * 100 if i < len(df) - 1 else 0.05
        weights.append(min(ret / 0.05, 3.0) if ret > 0 else 1.0)
    return np.array(X), np.array(y, dtype=int), np.array(ts), np.array(weights)

def create_lstm(input_shape):
    from tensorflow.keras.models import Sequential
    from tensorflow.keras.layers import LSTM, Dense, Dropout, Input
    model = Sequential([
        Input(shape=input_shape),
        LSTM(64, return_sequences=True),
        Dropout(0.2),
        LSTM(32, return_sequences=False),
        Dropout(0.2),
        Dense(16, activation="relu"),
        Dense(1, activation="sigmoid"),
    ])
    model.compile(optimizer="adam", loss="binary_crossentropy", metrics=["accuracy"])
    return model

def train_lstm(X_train, y_train, X_val=None, y_val=None):
    model = create_lstm((X_train.shape[1], X_train.shape[2]))
    from tensorflow.keras.callbacks import EarlyStopping, ReduceLROnPlateau
    callbacks = [
        EarlyStopping(patience=10, restore_best_weights=True),
        ReduceLROnPlateau(factor=0.5, patience=5, min_lr=1e-6),
    ]
    if X_val is None or y_val is None:
        split = int(len(X_train) * 0.8)
        X_val, y_val = X_train[split:], y_train[split:]
        X_train, y_train = X_train[:split], y_train[:split]
    model.fit(
        X_train, y_train,
        validation_data=(X_val, y_val),
        epochs=100, batch_size=32,
        callbacks=callbacks, verbose=0,
    )
    return model

def predict_lstm_proba(model, df):
    if model is None:
        return 0.5
    feat_df = prepare_lstm_features(df)
    if len(feat_df) < LSTM_LOOKBACK:
        return 0.5
    seq = feat_df.iloc[-LSTM_LOOKBACK:].values.reshape(1, LSTM_LOOKBACK, feat_df.shape[1])
    return float(model.predict(seq, verbose=0)[0, 0])

def predict_lstm(model, df):
    proba = predict_lstm_proba(model, df)
    direction = 1 if proba >= 0.5 else 0
    confidence = max(proba, 1 - proba) * 100
    return int(direction), float(confidence)

def evaluate_lstm(model, X_test, y_test):
    proba = model.predict(X_test, verbose=0)[:, 0]
    pred = (proba >= 0.5).astype(int)
    acc = np.mean(pred == y_test)
    from sklearn.metrics import accuracy_score
    acc = accuracy_score(y_test, pred)
    logger.info(f"LSTM test accuracy: {acc:.4f}")
    return acc, proba, pred

def save_lstm(model, path):
    if not path.endswith(".keras"):
        path = path.replace(".h5", ".keras")
    model.save(path)
    logger.info(f"LSTM saved -> {path}")

def load_lstm(path):
    if not os.path.exists(path):
        alt = path.replace(".keras", ".h5").replace(".h5", ".keras")
        if os.path.exists(alt):
            path = alt
        else:
            logger.warning(f"LSTM not found: {path}")
            return None
    from tensorflow.keras.models import load_model as tf_load
    model = tf_load(path)
    logger.info(f"LSTM loaded <- {path}")
    return model
