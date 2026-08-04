import os, sys, logging
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"
import warnings
warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.ERROR)

import numpy as np
import pandas as pd
from config import Config
from angel import AngelClient
from features import compute_features, features_to_array
from signals import compute_indicator_signals, compute_bias_score, combine_ml_and_indicators
from model import HybridModel, load_model
from deep_model import load_lstm

config = Config()
angel = AngelClient(config)

print("=" * 60)
print("  BACKTEST: Nifty 50 Signal Performance")
print("=" * 60)
print("  (Hypothetical - past performance, not future guarantee)")

angel.login()
df = angel.get_nifty_candles(days=100)
if df is None or len(df) < 100:
    import yfinance as yf
    df = yf.download("^NSEI", period="60d", interval="15m", progress=False)
    if df.empty:
        print("No data")
        exit()
    df.columns = ["_".join(col).strip() if isinstance(col, tuple) else col for col in df.columns]
    df = df.reset_index()
    df = df.rename(columns={"Datetime": "timestamp", "Open_^NSEI": "open", "High_^NSEI": "high",
        "Low_^NSEI": "low", "Close_^NSEI": "close", "Volume_^NSEI": "volume"})

print(f"\nData: {len(df)} candles ({df.timestamp.iloc[0].date()} to {df.timestamp.iloc[-1].date()})")

xgb = load_model(config.MODEL_PATH)
if xgb is None:
    print("Model not found! Run train.py first.")
    exit()
lstm = load_lstm(config.LSTM_MODEL_PATH)
model = HybridModel(xgb_model=xgb, lstm_model=lstm, xgb_weight=config.XGB_WEIGHT)

trades = []
window = 55

for i in range(window, len(df) - 2):
    chunk = df.iloc[:i + 1].reset_index(drop=True)
    feat = compute_features(chunk)
    if feat is None:
        continue
    arr = features_to_array(feat)
    ml_dir, ml_conf = model.predict(chunk, arr)
    ind = compute_indicator_signals(chunk)
    bias = compute_bias_score(ind)
    _, final_conf = combine_ml_and_indicators(ml_dir, ml_conf, bias, 0)

    if final_conf < 60:
        continue

    entry = chunk["close"].iloc[-1]
    fut_close = df["close"].iloc[i + 2]
    actual_dir = 1 if fut_close > entry else 0
    pnl_pct = (fut_close - entry) / entry * 100 * (1 if ml_dir == 1 else -1)
    correct = ml_dir == actual_dir

    trades.append({
        "time": df["timestamp"].iloc[i],
        "entry": entry,
        "exit": fut_close,
        "direction": "BUY" if ml_dir else "SELL",
        "confidence": round(final_conf, 1),
        "pnl_pct": round(pnl_pct, 2),
        "correct": correct,
        "ml_conf": round(ml_conf, 1),
    })

    if len(trades) >= 100:
        break

if len(trades) == 0:
    print("\nNo signals generated. Try lowering confidence threshold.")
    exit()

df_trades = pd.DataFrame(trades)
wins = df_trades[df_trades["correct"] == True]
losses = df_trades[df_trades["correct"] == False]

win_rate = len(wins) / len(df_trades) * 100
total_pnl = df_trades["pnl_pct"].sum()
avg_win = wins["pnl_pct"].mean() if len(wins) > 0 else 0
avg_loss = losses["pnl_pct"].mean() if len(losses) > 0 else 0
profit_factor = abs(wins["pnl_pct"].sum() / losses["pnl_pct"].sum()) if len(losses) > 0 and losses["pnl_pct"].sum() != 0 else float("inf")

cumulative = df_trades["pnl_pct"].cumsum()
max_dd = 0
peak = cumulative.iloc[0]
for val in cumulative:
    if val > peak:
        peak = val
    dd = peak - val
    if dd > max_dd:
        max_dd = dd

avg_trade = df_trades["pnl_pct"].mean()
avg_conf = df_trades["confidence"].mean()

print(f"\n{'-' * 60}")
print(f"  Total Trades:          {len(df_trades)}")
print(f"  Wins:                  {len(wins)}")
print(f"  Losses:                {len(losses)}")
print(f"  Win Rate:              {win_rate:.1f}%")
print(f"{'-' * 60}")
print(f"  Total P&L:             {total_pnl:+.2f}%")
print(f"  Avg Win:               {avg_win:+.2f}%")
print(f"  Avg Loss:              {avg_loss:+.2f}%")
print(f"  Profit Factor:         {profit_factor:.2f}x")
print(f"  Avg Trade:             {avg_trade:+.2f}%")
print(f"{'-' * 60}")
print(f"  Max Drawdown:          {max_dd:.2f}%")
print(f"  Avg Confidence:        {avg_conf:.1f}%")
print(f"  Best Trade:            {df_trades['pnl_pct'].max():+.2f}%")
print(f"  Worst Trade:           {df_trades['pnl_pct'].min():+.2f}%")
print(f"{'-' * 60}")

print(f"\n  {'#'*5}  {'Time':>8}  {'Dir':<6}  {'Conf':>5}  {'P&L%':>6}  Result")
for idx, t in enumerate(df_trades.tail(20).to_dict("records")):
    c = "WIN" if t["correct"] else "LOSS"
    print(f"  {idx+1:>4}   {t['time'].strftime('%I:%M %p').lstrip('0'):>8}  {t['direction']:<6}  {t['confidence']:>5.1f}  {t['pnl_pct']:>+6.2f}  {c}")
