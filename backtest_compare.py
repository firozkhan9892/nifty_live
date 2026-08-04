import os, sys, logging
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"
import warnings
warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.ERROR)

import numpy as np
from config import Config
from angel import AngelClient
from features import compute_features, features_to_array, compute_atr
from signals import compute_indicator_signals, compute_bias_score, combine_ml_and_indicators
from regime import detect_regime
from model import HybridModel, load_model
from deep_model import load_lstm

config = Config()
angel = AngelClient(config)

print("=" * 65)
print("  BACKTEST: Confidence Threshold Comparison (with SL/target)")
print("=" * 65)

angel.login()
df = angel.get_nifty_candles_extended(days=180, chunk_days=45)
if df is None or len(df) < 100:
    df = angel.get_nifty_candles(days=100)
if df is None or len(df) < 100:
    import yfinance as yf
    df = yf.download("^NSEI", period="60d", interval="15m", progress=False)
    df.columns = ["_".join(col).strip() if isinstance(col, tuple) else col for col in df.columns]
    df = df.reset_index().rename(columns={"Datetime": "timestamp",
        "Open_^NSEI": "open", "High_^NSEI": "high", "Low_^NSEI": "low",
        "Close_^NSEI": "close", "Volume_^NSEI": "volume"})

print(f"  Data: {len(df)} candles ({df.timestamp.iloc[0].date()} to {df.timestamp.iloc[-1].date()})")

xgb = load_model(config.MODEL_PATH)
lstm = load_lstm(config.LSTM_MODEL_PATH)
model = HybridModel(xgb_model=xgb, lstm_model=lstm, xgb_weight=config.XGB_WEIGHT)


def compute_sl_target(entry, atr_val, regime_info, adjusted_conf, is_buy):
    atr_mult_sl = config.REGIME_SL_MAP.get(regime_info, 2.0)
    atr_mult_tp = config.REGIME_TP_MAP.get(regime_info, 4.0)
    if adjusted_conf < config.CONF_LOW_THRESHOLD:
        atr_mult_sl = min(atr_mult_sl, config.ATR_SL_MAX_LOW_CONF)
        atr_mult_tp = min(atr_mult_tp, config.ATR_TP_MAX_LOW_CONF)
    elif adjusted_conf > config.CONF_HIGH_THRESHOLD:
        atr_mult_sl = max(atr_mult_sl, config.ATR_SL_MIN_HIGH_CONF)
        atr_mult_tp = max(atr_mult_tp, config.ATR_TP_MIN_HIGH_CONF)
    if is_buy:
        sl = entry - atr_val * atr_mult_sl
        target = entry + atr_val * atr_mult_tp
    else:
        sl = entry + atr_val * atr_mult_sl
        target = entry - atr_val * atr_mult_tp
    return sl, target


def simulate_trade(df, entry_idx, entry_price, sl, target, is_buy):
    entry_date = df["timestamp"].iloc[entry_idx].date()
    for j in range(entry_idx + 1, min(entry_idx + config.MAX_HOLD_BARS + 1, len(df))):
        bar_date = df["timestamp"].iloc[j].date()
        if bar_date != entry_date:
            exit_price = df["open"].iloc[j]
            pnl_pct = (exit_price - entry_price) / entry_price * 100 if is_buy else (entry_price - exit_price) / entry_price * 100
            return round(pnl_pct, 2), "EOD", j
        bar_high = df["high"].iloc[j]
        bar_low = df["low"].iloc[j]
        if is_buy:
            if bar_low <= sl:
                pnl_pct = (sl - entry_price) / entry_price * 100
                return round(pnl_pct, 2), "SL", j
            if bar_high >= target:
                pnl_pct = (target - entry_price) / entry_price * 100
                return round(pnl_pct, 2), "TP", j
        else:
            if bar_high >= sl:
                pnl_pct = (entry_price - sl) / entry_price * 100
                return round(pnl_pct, 2), "SL", j
            if bar_low <= target:
                pnl_pct = (entry_price - target) / entry_price * 100
                return round(pnl_pct, 2), "TP", j
    last_j = min(entry_idx + config.MAX_HOLD_BARS, len(df) - 1)
    exit_price = df["close"].iloc[last_j]
    pnl_pct = (exit_price - entry_price) / entry_price * 100 if is_buy else (entry_price - exit_price) / entry_price * 100
    return round(pnl_pct, 2), "MAX_HOLD", last_j


print("  Pre-computing features with SL/target simulation...")
pre = []
step = max(1, (len(df) - 55) // 500)
for i in range(55, len(df) - 2, step):
    chunk = df.iloc[:i + 1].reset_index(drop=True)
    feat = compute_features(chunk)
    if feat is None: continue
    arr = features_to_array(feat)
    ml_dir, ml_conf = model.predict(chunk, arr)
    ind = compute_indicator_signals(chunk)
    bias = compute_bias_score(ind)
    _, final_conf = combine_ml_and_indicators(ml_dir, ml_conf, bias, 0)

    signal = "BUY" if ml_dir else "SELL"
    is_buy = ml_dir == 1

    vol_ratio = feat.get("vol_sma20_ratio", 0)
    obv_trend = feat.get("obv_trend", 0)
    obv_dir = "UP" if obv_trend > 0 else "DOWN"
    obv_ok = (signal == "BUY" and obv_dir == "UP") or (signal == "SELL" and obv_dir == "DOWN")
    volume_ok = vol_ratio >= 1.0

    t = df["timestamp"].iloc[i]
    if hasattr(t, "hour"):
        h, m = t.hour, t.minute
        in_window = (h == 9 and m >= 45) or (10 <= h <= 13) or (h == 14 and m <= 30)
    else:
        in_window = True

    adjusted_conf = float(final_conf)
    if not obv_ok:
        adjusted_conf -= config.PENALTY_OBV_MISMATCH
    if not volume_ok:
        adjusted_conf -= config.PENALTY_LOW_VOLUME
    adjusted_conf = max(0, min(100, adjusted_conf))

    if not in_window: continue

    entry_idx = i + 1
    if entry_idx >= len(df): continue
    entry = df["open"].iloc[entry_idx]

    atr_val = float(compute_atr(chunk).iloc[-1]) if len(chunk) >= 14 else entry * 0.004
    regime_info, _, _ = detect_regime(chunk)
    sl, target = compute_sl_target(entry, atr_val, regime_info, adjusted_conf, is_buy)

    pnl_pct, exit_reason, exit_idx = simulate_trade(df, entry_idx, entry, sl, target, is_buy)

    pre.append({
        "ml_dir": ml_dir, "final_conf": final_conf, "adjusted_conf": adjusted_conf,
        "entry": entry, "sl": sl, "target": target,
        "pnl_pct": pnl_pct, "correct": pnl_pct > 0,
        "exit_reason": exit_reason, "bars_held": exit_idx - entry_idx,
    })


def run_backtest(min_conf, max_trades=500):
    trades = [t for t in pre if t["adjusted_conf"] >= min_conf][:max_trades]
    if not trades: return {"trades": 0, "win_rate": 0, "total_pnl": 0, "avg_conf": 0, "max_dd": 0, "profit_factor": 0, "avg_bars": 0, "exits": {}}
    wins = [t for t in trades if t["correct"]]
    losses = [t for t in trades if not t["correct"]]
    win_rate = len(wins) / len(trades) * 100
    total_pnl = sum(t["pnl_pct"] for t in trades)
    gp = sum(t["pnl_pct"] for t in wins) if wins else 0
    gl = abs(sum(t["pnl_pct"] for t in losses)) if losses else 1e-6
    pf = gp / gl if gl else float("inf")
    cumulative = np.cumsum([t["pnl_pct"] for t in trades])
    peak = cumulative[0]; max_dd = 0
    for val in cumulative:
        if val > peak: peak = val
        dd = peak - val
        if dd > max_dd: max_dd = dd
    avg_win = np.mean([t["pnl_pct"] for t in wins]) if wins else 0
    avg_loss = np.mean([t["pnl_pct"] for t in losses]) if losses else 0
    avg_bars = np.mean([t["bars_held"] for t in trades])
    exits = {}
    for t in trades:
        exits[t["exit_reason"]] = exits.get(t["exit_reason"], 0) + 1
    return {"trades": len(trades), "win_rate": win_rate, "total_pnl": total_pnl,
        "avg_conf": np.mean([t["adjusted_conf"] for t in trades]), "max_dd": max_dd,
        "profit_factor": pf, "avg_win": avg_win, "avg_loss": avg_loss,
        "avg_bars": avg_bars, "exits": exits}

results = {}
for threshold in [60, 65, 70, 80]:
    results[threshold] = run_backtest(threshold)
    r = results[threshold]
    exit_str = " | ".join(f"{k}:{v}" for k, v in sorted(r["exits"].items()))
    print(f"  >{threshold}% complete ({r['trades']} trades) exits: {exit_str}")

print(f"\n{'='*95}")
print(f"  {'Threshold':<10} {'Trades':<8} {'WinRate':<9} {'Total P&L':<11} {'AvgWin':<9} {'AvgLoss':<9} {'MaxDD':<9} {'PF':<7} {'AvgBars':<8}")
print(f"  {'-'*10} {'-'*8} {'-'*9} {'-'*11} {'-'*9} {'-'*9} {'-'*9} {'-'*7} {'-'*8}")
for t in [60, 65, 70, 80]:
    r = results[t]
    print(f"  >{t}%{'':6} {r['trades']:<8} {r['win_rate']:<8.1f}% {r['total_pnl']:<+10.2f}% {r['avg_win']:<+8.2f}% {r['avg_loss']:<+8.2f}% {r['max_dd']:<8.2f}% {r['profit_factor']:<6.2f}x {r['avg_bars']:<7.1f}")
print(f"{'='*95}")

best = max(results, key=lambda k: results[k]["win_rate"] * results[k]["profit_factor"] if results[k]["trades"] > 0 else 0)
r = results[best]
print(f"\n  Best: >{best}% | Win Rate: {r['win_rate']:.1f}% | P&L: {r['total_pnl']:+.2f}% | PF: {r['profit_factor']:.2f}x | Trades: {r['trades']}")
