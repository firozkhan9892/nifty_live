import os, sys, logging, time
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"
import warnings
warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.ERROR)

import numpy as np
import pandas as pd
import webbrowser
from config import Config
from angel import AngelClient
from features import compute_features, features_to_array, compute_atr, get_feature_names
from signals import compute_indicator_signals, compute_bias_score, combine_ml_and_indicators
from regime import detect_regime
from model import HybridModel, load_model
from deep_model import load_lstm

BASE = os.path.dirname(__file__)


def svg_line_chart(values, width=600, height=220, color="#3fb950"):
    if not values:
        return ""
    mn, mx = min(values), max(values)
    rng = mx - mn if mx != mn else 1
    pts = []
    for i, v in enumerate(values):
        x = i / (len(values) - 1) * (width - 40) + 20
        y = height - 20 - ((v - mn) / rng) * (height - 40)
        pts.append(f"{x:.1f},{y:.1f}")
    return f"<polyline points='{' '.join(pts)}' fill='none' stroke='{color}' stroke-width='1.5'/>"


def svg_bar_chart(labels, values, width=600, height=200, color_pos="#3fb950", color_neg="#f85149"):
    if not values:
        return ""
    mx = max(abs(v) for v in values) if values else 1
    bars = ""
    n = len(values)
    bw = max(8, (width - 40) / n * 0.7)
    for i, v in enumerate(values):
        x = i / n * (width - 40) + 20 + (width - 40) / n * 0.15
        bh = abs(v) / mx * (height - 40)
        c = color_pos if v >= 0 else color_neg
        y = height - 20 - (bh if v >= 0 else 0)
        h = max(bh, 1)
        bars += f"<rect x='{x:.1f}' y='{y:.1f}' width='{bw:.1f}' height='{h:.1f}' fill='{c}' rx='2'/>"
    bars += f"<line x1='20' y1='{height-20}' x2='{width-20}' y2='{height-20}' stroke='#30363d' stroke-width='1'/>"
    return bars


def compute_transaction_cost(entry_price, exit_price, is_buy, config):
    notional = (entry_price + exit_price) / 2
    brokerage = min(config.BROKERAGE_PER_TRADE, notional * 0.0003)
    slippage_cost = notional * (config.SLIPPAGE_PCT / 100) * 2
    stt = exit_price * (config.STT_SELL_PCT / 100) if not is_buy else 0
    exchange = notional * (config.EXCHANGE_CHARGE_PCT / 100) * 2
    gst = (brokerage + exchange) * (config.GST_PCT / 100)
    sebi = notional * 2 * (config.SEBI_CHARGE_PER_CRORE / 10000000)
    total_cost = brokerage + slippage_cost + stt + exchange + gst + sebi
    return round(total_cost / notional * 100, 4)


def compute_sl_target(entry, atr_val, regime_info, adjusted_conf, is_buy, config):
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


def simulate_trade(df, entry_idx, entry_price, sl, target, is_buy, config):
    entry_date = df["timestamp"].iloc[entry_idx].date()
    for j in range(entry_idx + 1, min(entry_idx + config.MAX_HOLD_BARS + 1, len(df))):
        bar_date = df["timestamp"].iloc[j].date()
        if bar_date != entry_date:
            exit_price = df["open"].iloc[j]
            pnl_pct = (exit_price - entry_price) / entry_price * 100 if is_buy else (entry_price - exit_price) / entry_price * 100
            return round(exit_price, 2), round(pnl_pct, 2), "EOD", j
        bar_high = df["high"].iloc[j]
        bar_low = df["low"].iloc[j]
        if is_buy:
            if bar_low <= sl:
                pnl_pct = (sl - entry_price) / entry_price * 100
                return round(sl, 2), round(pnl_pct, 2), "SL", j
            if bar_high >= target:
                pnl_pct = (target - entry_price) / entry_price * 100
                return round(target, 2), round(pnl_pct, 2), "TP", j
        else:
            if bar_high >= sl:
                pnl_pct = (entry_price - sl) / entry_price * 100
                return round(sl, 2), round(pnl_pct, 2), "SL", j
            if bar_low <= target:
                pnl_pct = (entry_price - target) / entry_price * 100
                return round(target, 2), round(pnl_pct, 2), "TP", j
    last_j = min(entry_idx + config.MAX_HOLD_BARS, len(df) - 1)
    exit_price = df["close"].iloc[last_j]
    pnl_pct = (exit_price - entry_price) / entry_price * 100 if is_buy else (entry_price - exit_price) / entry_price * 100
    return round(exit_price, 2), round(pnl_pct, 2), "MAX_HOLD", last_j


def compute_sharpe(returns, risk_free_annual=6.5):
    if len(returns) < 2:
        return 0
    trades_per_year = len(returns) * 252 / max(1, (len(returns) * 2.5 / 6.5))
    rf_per_trade = risk_free_annual / trades_per_year if trades_per_year > 0 else 0
    mean_excess = np.mean(returns) - rf_per_trade
    std = np.std(returns, ddof=1)
    return round(mean_excess / std * np.sqrt(trades_per_year), 2) if std > 0 else 0


def compute_sortino(returns, risk_free_annual=6.5):
    if len(returns) < 2:
        return 0
    trades_per_year = len(returns) * 252 / max(1, (len(returns) * 2.5 / 6.5))
    rf_per_trade = risk_free_annual / trades_per_year if trades_per_year > 0 else 0
    mean_excess = np.mean(returns) - rf_per_trade
    downside = returns[returns < 0]
    downside_std = np.std(downside, ddof=1) if len(downside) > 1 else 0
    return round(mean_excess / downside_std * np.sqrt(trades_per_year), 2) if downside_std > 0 else 0


def compute_trade_stats(trades, label=""):
    if not trades:
        return {"trades": 0, "label": label}
    dft = pd.DataFrame(trades)
    wins = dft[dft["correct"] == True]
    losses = dft[dft["correct"] == False]
    n = len(dft)
    win_rate = len(wins) / n * 100
    total_pnl = dft["pnl_gross"].sum()
    total_net = dft["pnl_net"].sum()
    total_costs = dft["cost_pct"].sum()
    gp = dft.loc[dft["pnl_net"] > 0, "pnl_net"].sum() if len(wins) > 0 else 0
    gl = abs(dft.loc[dft["pnl_net"] < 0, "pnl_net"].sum()) if len(losses) > 0 else 1e-6
    pf = gp / gl if gl else float("inf")
    cumulative = dft["pnl_net"].cumsum()
    max_dd = 0
    peak = cumulative.iloc[0]
    for v in cumulative:
        if v > peak:
            peak = v
        dd = peak - v
        if dd > max_dd:
            max_dd = dd
    avg_win = dft.loc[dft["pnl_net"] > 0, "pnl_net"].mean() if len(wins) > 0 else 0
    avg_loss = dft.loc[dft["pnl_net"] < 0, "pnl_net"].mean() if len(losses) > 0 else 0
    avg_bars = dft["bars_held"].mean()
    sharpe = compute_sharpe(dft["pnl_net"].values)
    sortino = compute_sortino(dft["pnl_net"].values)
    exit_counts = dft["exit_reason"].value_counts().to_dict()
    regime_stats = {}
    if "regime" in dft.columns:
        for reg, grp in dft.groupby("regime"):
            rw = len(grp[grp["correct"] == True])
            regime_stats[reg] = {
                "trades": len(grp), "win_rate": round(rw / len(grp) * 100, 1),
                "pnl": round(grp["pnl_net"].sum(), 2),
                "avg_pnl": round(grp["pnl_net"].mean(), 3),
                "pf": round(grp.loc[grp["pnl_net"] > 0, "pnl_net"].sum() / max(abs(grp.loc[grp["pnl_net"] < 0, "pnl_net"].sum()), 1e-6), 2),
            }
    return {
        "trades": n, "wins": len(wins), "losses": len(losses),
        "win_rate": round(win_rate, 1),
        "pnl_gross": round(total_pnl, 2), "pnl_net": round(total_net, 2),
        "total_costs": round(total_costs, 2),
        "profit_factor": round(pf, 2),
        "avg_win": round(avg_win, 3), "avg_loss": round(avg_loss, 3),
        "avg_bars": round(avg_bars, 1),
        "max_dd": round(max_dd, 2),
        "sharpe": sharpe, "sortino": sortino,
        "exits": exit_counts, "regime_stats": regime_stats,
        "label": label,
    }


def precompute_signals(df, model, config, step=4, keep_idx=None):
    """Pre-compute all ML signals and adjusted confidence for the entire dataframe.
    Returns a list of dicts, one per eligible bar, containing:
      abs_idx, time, ml_dir, signal, adjusted_conf, is_buy, atr, regime
    If keep_idx is provided (list of feature indices), slice the array before prediction.
    """
    results = []
    min_bars = 55
    n = len(df)
    total = max(1, (n - min_bars) // step)
    count = 0
    t_start = time.time()
    for i in range(min_bars, n - 2, step):
        count += 1
        if count % 200 == 0:
            elapsed = time.time() - t_start
            rate = count / elapsed
            eta = (total - count) / rate if rate > 0 else 0
            print(f"    ... {count}/{total} bars processed ({elapsed:.0f}s elapsed, ~{eta:.0f}s remaining)")
        chunk = df.iloc[:i + 1].reset_index(drop=True)
        feat = compute_features(chunk)
        if feat is None:
            continue
        arr = features_to_array(feat)
        if keep_idx is not None:
            arr = arr[keep_idx]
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

        if (df["volume"] == 0).all():
            obv_ok = True
            volume_ok = True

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

        if not in_window:
            continue

        atr_val = float(compute_atr(chunk).iloc[-1]) if len(chunk) >= 14 else df["open"].iloc[i] * 0.004
        regime_info, _, _ = detect_regime(chunk)

        results.append({
            "abs_idx": i,
            "time": df["timestamp"].iloc[i],
            "ml_dir": ml_dir,
            "signal": signal,
            "is_buy": is_buy,
            "adjusted_conf": round(adjusted_conf, 1),
            "atr": atr_val,
            "regime": regime_info,
        })

    elapsed = time.time() - t_start
    print(f"    Done: {len(results)} signals in {elapsed:.0f}s ({elapsed/60:.1f} min)")
    return results


def trades_from_signals(df, signals, config, min_conf=65, max_trades=2000):
    """Simulate trades from pre-computed signals, filtered by confidence threshold."""
    trades = []
    occupied_until = -1
    for sig in signals:
        if sig["adjusted_conf"] < min_conf:
            continue
        abs_i = sig["abs_idx"]
        if abs_i <= occupied_until:
            continue
        entry_idx = abs_i + 1
        if entry_idx >= len(df):
            continue
        entry = df["open"].iloc[entry_idx]
        sl, target = compute_sl_target(entry, sig["atr"], sig["regime"], sig["adjusted_conf"], sig["is_buy"], config)
        exit_price, pnl_gross, exit_reason, exit_idx = simulate_trade(df, entry_idx, entry, sl, target, sig["is_buy"], config)
        correct = pnl_gross > 0
        cost_pct = compute_transaction_cost(entry, exit_price, sig["is_buy"], config)
        pnl_net = round(pnl_gross - cost_pct, 3)
        trades.append({
            "time": sig["time"],
            "entry": round(entry, 2),
            "exit": exit_price,
            "sl": round(sl, 2),
            "target": round(target, 2),
            "direction": sig["signal"],
            "confidence": sig["adjusted_conf"],
            "pnl_gross": pnl_gross,
            "cost_pct": cost_pct,
            "pnl_net": pnl_net,
            "correct": correct,
            "exit_reason": exit_reason,
            "bars_held": exit_idx - entry_idx,
            "regime": sig["regime"],
        })
        occupied_until = exit_idx
        if len(trades) >= max_trades:
            break
    return trades


def get_feature_importance(model):
    xgb = model.xgb
    if not hasattr(xgb, "feature_importances_"):
        return []
    imp = xgb.feature_importances_
    names = get_feature_names()
    pairs = list(zip(names, imp))
    pairs.sort(key=lambda x: x[1], reverse=True)
    return pairs


def run():
    config = Config()
    angel = AngelClient(config)

    angel.login()
    print("Fetching 24 months of data (paginated)...")
    df = angel.get_nifty_candles_extended(days=720, chunk_days=45)
    if df is None or len(df) < 500:
        print("  Angel API insufficient, trying yfinance 60d fallback...")
        df = angel.get_nifty_candles(days=100)
    if df is None or len(df) < 100:
        import yfinance as yf
        df = yf.download("^NSEI", period="60d", interval="15m", progress=False)
        if df.empty:
            print("No data")
            return
        df.columns = ["_".join(col).strip() if isinstance(col, tuple) else col for col in df.columns]
        df = df.reset_index()
        df = df.rename(columns={"Datetime": "timestamp", "Open_^NSEI": "open", "High_^NSEI": "high",
            "Low_^NSEI": "low", "Close_^NSEI": "close", "Volume_^NSEI": "volume"})

    df = df.reset_index(drop=True)

    date_range = f"{df.timestamp.iloc[0].date()} to {df.timestamp.iloc[-1].date()}"
    n_days = (df["timestamp"].iloc[-1] - df["timestamp"].iloc[0]).days
    print(f"Data: {len(df)} candles ({date_range}, {n_days} days)")

    df["date"] = df["timestamp"].dt.date
    uptrend_days = 0
    downtrend_days = 0
    sideways_days = 0
    for d, grp in df.groupby("date"):
        if len(grp) < 10:
            continue
        ret = (grp["close"].iloc[-1] - grp["close"].iloc[0]) / grp["close"].iloc[0]
        if ret > 0.002:
            uptrend_days += 1
        elif ret < -0.002:
            downtrend_days += 1
        else:
            sideways_days += 1
    print(f"Regime coverage: {uptrend_days} uptrend days, {downtrend_days} downtrend days, {sideways_days} sideways days")

    keep_idx = None
    if os.path.exists("keep_mask.npy"):
        keep_mask = np.load("keep_mask.npy")
        keep_idx = np.where(keep_mask)[0]
        n_kept = keep_mask.sum()
        n_total = len(keep_mask)
        print(f"\n--- Using feature mask ({n_kept}/{n_total} features kept) ---")

    xgb = load_model(config.MODEL_PATH)
    if xgb is None:
        print("Model not found")
        return
    lstm = load_lstm(config.LSTM_MODEL_PATH)
    model = HybridModel(xgb_model=xgb, lstm_model=lstm, xgb_weight=config.XGB_WEIGHT)

    print("\n--- Feature Importance (XGBoost) ---")
    feat_imp = get_feature_importance(model)
    for rank, (name, imp) in enumerate(feat_imp[:20], 1):
        flag = " *** HIGH" if imp > 0.05 else (" * LOW" if imp < 0.005 else "")
        print(f"  {rank:2d}. {name:<25s} {imp:.4f}{flag}")
    top_features = [n for n, i in feat_imp[:10]]
    zero_features = [n for n, i in feat_imp if i < 0.001]
    print(f"  Top 10: {', '.join(top_features)}")
    if zero_features:
        print(f"  Near-zero importance (candidates for removal): {', '.join(zero_features[:10])}")

    holdout_cutoff = df["timestamp"].iloc[-1] - pd.Timedelta(days=config.HOLDOUT_DAYS)
    df_backtest = df[df["timestamp"] <= holdout_cutoff].reset_index(drop=True)
    df_holdout = df[df["timestamp"] > holdout_cutoff].reset_index(drop=True)
    print(f"\nBacktest: {len(df_backtest)} candles | Holdout: {len(df_holdout)} candles ({df_holdout.timestamp.iloc[0].date()} to {df_holdout.timestamp.iloc[-1].date()})")

    print("\n--- Pre-computing all signals (one pass over full data, step=4) ---")
    print(f"  Total bars: {len(df)}")
    all_signals = precompute_signals(df, model, config, step=4, keep_idx=keep_idx)
    print(f"  Computed {len(all_signals)} total signal points")

    holdout_cutoff_ts = df_backtest["timestamp"].iloc[-1]
    backtest_signals = [s for s in all_signals if s["time"] <= holdout_cutoff_ts]
    holdout_signals = [s for s in all_signals if s["time"] > holdout_cutoff_ts]
    print(f"  Split: {len(backtest_signals)} backtest + {len(holdout_signals)} holdout")

    print("\n--- Walk-Forward Validation (3mo train / 1mo test) ---")
    window_ms = config.WF_TRAIN_MONTHS * 30
    window_me = config.WF_TEST_MONTHS * 30
    total_days_backtest = (df_backtest["timestamp"].iloc[-1] - df_backtest["timestamp"].iloc[0]).days

    wf_results = []
    wf_start = 0
    wf_window = 0
    while wf_start + window_ms + window_me <= total_days_backtest:
        t1 = df_backtest["timestamp"].iloc[0] + pd.Timedelta(days=wf_start + window_ms)
        t2 = df_backtest["timestamp"].iloc[0] + pd.Timedelta(days=wf_start + window_ms + window_me)

        window_signals = [s for s in all_signals if s["time"] >= t1 and s["time"] < t2]
        window_trades = trades_from_signals(df, window_signals, config, min_conf=65)
        ws = compute_trade_stats(window_trades, f"Window {wf_window}")
        ws["test_start"] = t1.strftime("%Y-%m-%d")
        ws["test_end"] = t2.strftime("%Y-%m-%d")
        wf_results.append(ws)
        wr = ws.get('win_rate', 0)
        pn = ws.get('pnl_net', 0)
        pf = ws.get('profit_factor', 0)
        dd = ws.get('max_dd', 0)
        print(f"  WF-{wf_window}: {ws['test_start']} to {ws['test_end']} | {ws['trades']} trades | WR: {wr}% | Net: {pn:+.2f}% | PF: {pf}x | DD: {dd}%")
        wf_start += window_me
        wf_window += 1

    if not wf_results:
        print("  Not enough data for walk-forward windows")
        return

    profitable_regimes = set()
    regime_window_count = {}
    for ws in wf_results:
        for reg, rs in ws.get("regime_stats", {}).items():
            if reg not in regime_window_count:
                regime_window_count[reg] = {"profitable": 0, "total": 0}
            regime_window_count[reg]["total"] += 1
            if rs.get("pnl", 0) > 0:
                regime_window_count[reg]["profitable"] += 1
    print("\n--- Regime Consistency Across WF Windows ---")
    for reg, counts in sorted(regime_window_count.items()):
        pct = counts["profitable"] / counts["total"] * 100
        status = "CONSISTENT" if pct >= 60 else "INCONSISTENT"
        if pct >= 60:
            profitable_regimes.add(reg)
        print(f"  {reg:<20s}: {counts['profitable']}/{counts['total']} windows profitable ({pct:.0f}%) -> {status}")
    print(f"  Recommended regimes for trading: {', '.join(sorted(profitable_regimes)) if profitable_regimes else 'NONE'}")

    print("\n--- Cost-Aware Threshold Sweep ---")
    threshold_results = {}
    for thr in [65, 70, 75, 80, 85]:
        filtered = trades_from_signals(df, backtest_signals, config, min_conf=thr)
        ts = compute_trade_stats(filtered, f">{thr}%")
        threshold_results[thr] = ts
        print(f"  >{thr}%: {ts['trades']} trades | WR: {ts['win_rate']}% | Net: {ts['pnl_net']:+.2f}% | PF: {ts['profit_factor']}x | Costs: {ts['total_costs']:.2f}%")

    best_thr = max(threshold_results, key=lambda k: threshold_results[k]["pnl_net"] if threshold_results[k]["trades"] >= 10 else -999)

    print(f"\n--- Running best threshold ({best_thr}%) on holdout ---")
    holdout_trades = trades_from_signals(df, holdout_signals, config, min_conf=best_thr)
    for tr in holdout_trades:
        tr["wf_window"] = -1
    oos_stats = compute_trade_stats(holdout_trades, "Out-of-Sample")
    print(f"  Holdout: {oos_stats.get('trades',0)} trades | WR: {oos_stats.get('win_rate',0)}% | Net: {oos_stats.get('pnl_net',0):+.2f}% | PF: {oos_stats.get('profit_factor',0)}x")

    all_is_trades = trades_from_signals(df, backtest_signals, config, min_conf=best_thr)
    is_stats = compute_trade_stats(all_is_trades, "In-Sample")

    full_trades = all_is_trades + holdout_trades
    full_stats = compute_trade_stats(full_trades, "Full")

    cumulative_full = pd.Series([tr["pnl_net"] for tr in full_trades]).cumsum()
    eq_vals = cumulative_full.tolist()
    eq_svg = svg_line_chart(eq_vals)
    dd_vals = []
    peak = eq_vals[0]
    for v in eq_vals:
        if v > peak:
            peak = v
        dd_vals.append(peak - v)
    dd_svg = svg_line_chart(dd_vals, color="#d29922")

    dft_full = pd.DataFrame(full_trades)
    dft_full["month"] = pd.to_datetime(dft_full["time"]).dt.strftime("%Y-%m")
    monthly = dft_full.groupby("month")["pnl_net"].sum().to_dict()
    months = sorted(monthly.keys())
    mon_svg = svg_bar_chart([m[-2:] for m in months], [monthly[m] for m in months])
    trade_svg = svg_bar_chart(list(range(len(dft_full))), dft_full["pnl_net"].tolist(), height=140)

    last20 = dft_full.tail(20).to_dict("records")
    trade_rows = ""
    for idx, t in enumerate(last20):
        cl = "win" if t["correct"] else "loss"
        lbl = "WIN" if t["correct"] else "LOSS"
        oos_tag = " [OOS]" if t.get("wf_window", 0) == -1 else ""
        trade_rows += f"<tr><td>{idx+1}</td><td>{t['time'].strftime('%m/%d %H:%M')}{oos_tag}</td><td>{t['direction']}</td><td>{t.get('regime','?')}</td><td>{t['entry']:.2f}</td><td>{t['exit']:.2f}</td><td>{t['exit_reason']}</td><td>{t['bars_held']}</td><td>{t['pnl_gross']:+.2f}%</td><td>{t['cost_pct']:.3f}%</td><td class='{cl}'>{t['pnl_net']:+.2f}%</td><td class='{cl}'>{lbl}</td></tr>"

    regime_rows = ""
    rs = full_stats.get("regime_stats", {})
    for reg in ["trending_up", "trending_down", "sideways", "volatile"]:
        if reg in rs:
            r = rs[reg]
            pnl_cls = "green" if r["pnl"] > 0 else "red"
            regime_rows += f"<tr><td>{reg}</td><td>{r['trades']}</td><td>{r['win_rate']}%</td><td class='{pnl_cls}'>{r['pnl']:+.2f}%</td><td>{r['pf']}x</td></tr>"

    wf_rows = ""
    for ws in wf_results:
        pnl_cls = "green" if ws.get("pnl_net", 0) > 0 else "red"
        warn = " !" if ws["trades"] < 30 else ""
        wf_rows += f"<tr><td>{ws['test_start']} to {ws['test_end']}</td><td>{ws['trades']}{warn}</td><td>{ws.get('win_rate',0)}%</td><td class='{pnl_cls}'>{ws.get('pnl_net',0):+.2f}%</td><td>{ws.get('profit_factor',0)}x</td><td>{ws.get('max_dd',0)}%</td><td>{ws.get('sharpe',0)}</td><td>{ws.get('sortino',0)}</td></tr>"

    thr_rows = ""
    for thr in [65, 70, 75, 80, 85]:
        r = threshold_results[thr]
        pnl_cls = "green" if r["pnl_net"] > 0 else "red"
        best_tag = " <- BEST" if thr == best_thr else ""
        thr_rows += f"<tr><td>>{thr}%{best_tag}</td><td>{r['trades']}</td><td>{r['win_rate']}%</td><td class='{pnl_cls}'>{r['pnl_net']:+.2f}%</td><td>{r['profit_factor']}x</td><td>{r['total_costs']:.2f}%</td></tr>"

    feat_rows = ""
    for rank, (name, imp) in enumerate(feat_imp[:15], 1):
        flag = "HIGH" if imp > 0.05 else ("candidate for removal" if imp < 0.005 else "")
        feat_rows += f"<tr><td>{rank}</td><td>{name}</td><td>{imp:.4f}</td><td>{flag}</td></tr>"

    pnl_cls = "green" if full_stats["pnl_net"] > 0 else "red"
    oos_cls = "green" if oos_stats.get("pnl_net", 0) > 0 else "red"
    warn_banner = ""
    if full_stats["trades"] < 30:
        warn_banner = '<div class="card" style="border-color:#f85149"><h2 style="color:#f85149">LOW SAMPLE SIZE</h2><p>Only ' + str(full_stats['trades']) + ' trades. Results NOT statistically significant.</p></div>'
    if oos_stats.get("pnl_net", 0) < 0 and is_stats.get("pnl_net", 0) > 0:
        warn_banner += '<div class="card" style="border-color:#f85149"><h2 style="color:#f85149">OVERFITTING DETECTED</h2><p>In-sample profitable but out-of-sample negative. Model does not generalize.</p></div>'

    regime_filter_note = ""
    if profitable_regimes:
        regime_filter_note = f'<div class="card"><h2>Regime Filter Recommendation</h2><p>Only trade in: <strong>{", ".join(sorted(profitable_regimes))}</strong>. Skip trading in: {", ".join(sorted(set(["trending_up","trending_down","sideways","volatile"]) - profitable_regimes))}</p></div>'

    html = f"""<!DOCTYPE html><html lang=en><head><meta charset=UTF-8>
<title>Backtest Report</title>
<style>
*{{margin:0;padding:0;box-sizing:border-box}}
body{{background:#0d1117;color:#c9d1d9;font-family:Segoe UI,sans-serif;padding:20px}}
.container{{max-width:1100px;margin:0 auto}}
h1{{color:#58a6ff;font-size:24px;margin-bottom:20px}}
h2{{color:#58a6ff;font-size:16px;margin:16px 0 8px}}
.card{{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:20px;margin-bottom:16px}}
.g{{display:grid;grid-template-columns:1fr 1fr 1fr;gap:12px;margin:8px 0}}
.stat{{background:#0d1117;border:1px solid #21262d;border-radius:6px;padding:12px;text-align:center}}
.lbl{{font-size:11px;color:#8b949e;text-transform:uppercase;margin-bottom:4px}}
.vl{{font-size:20px;font-weight:600}}
.green{{color:#3fb950}}
.red{{color:#f85149}}
.yellow{{color:#d29922}}
table{{width:100%;border-collapse:collapse;font-size:11px}}
th{{background:#0d1117;padding:5px 6px;text-align:left;color:#8b949e;border-bottom:2px solid #30363d}}
td{{padding:4px 6px;border-bottom:1px solid #21262d}}
.win{{color:#3fb950;font-weight:600}}
.loss{{color:#f85149;font-weight:600}}
svg{{display:block;margin:8px 0;max-width:100%}}
</style>
</head><body>
<div class=container>
<h1>BACKTEST REPORT</h1>
{warn_banner}

<div class="card">
<h2>Data Summary</h2>
<div class=g>
<div class=stat><div class=lbl>Total Candles</div><div class=vl>{len(df)}</div></div>
<div class=stat><div class=lbl>Date Range</div><div class=vl' style='font-size:12px'>{date_range}</div></div>
<div class=stat><div class=lbl>Days</div><div class=vl>{n_days}</div></div>
</div>
<div class=g>
<div class=stat><div class=lbl>Uptrend Days</div><div class=vl green>{uptrend_days}</div></div>
<div class=stat><div class=lbl>Downtrend Days</div><div class=vl red>{downtrend_days}</div></div>
<div class=stat><div class=lbl>Sideways Days</div><div class=vl yellow>{sideways_days}</div></div>
</div>
</div>

<div class="card">
<h2>In-Sample (Best Threshold: >{best_thr}%)</h2>
<div class=g>
<div class=stat><div class=lbl>Trades</div><div class=vl>{is_stats.get('trades',0)}</div></div>
<div class=stat><div class=lbl>Win Rate</div><div class='vl green'>{is_stats.get('win_rate',0)}%</div></div>
<div class=stat><div class=lbl>Net P&amp;L</div><div class='vl {pnl_cls}'>{is_stats.get('pnl_net',0):+.2f}%</div></div>
</div>
<div class=g>
<div class=stat><div class=lbl>Profit Factor</div><div class='vl green'>{is_stats.get('profit_factor',0)}x</div></div>
<div class=stat><div class=lbl>Max DD</div><div class='vl red'>{is_stats.get('max_dd',0)}%</div></div>
<div class=stat><div class=lbl>Sharpe / Sortino</div><div class=vl' style='font-size:14px'>{is_stats.get('sharpe',0)} / {is_stats.get('sortino',0)}</div></div>
</div>
</div>

<div class="card">
<h2>Out-of-Sample Holdout ({oos_stats.get('trades',0)} trades, conf &ge; {best_thr}%)</h2>
<div class=g>
<div class=stat><div class=lbl>Win Rate</div><div class='vl green'>{oos_stats.get('win_rate',0)}%</div></div>
<div class=stat><div class=lbl>Net P&amp;L</div><div class='vl {oos_cls}'>{oos_stats.get('pnl_net',0):+.2f}%</div></div>
<div class=stat><div class=lbl>Profit Factor</div><div class='vl green'>{oos_stats.get('profit_factor',0)}x</div></div>
</div>
<div class=g>
<div class=stat><div class=lbl>Max DD</div><div class='vl red'>{oos_stats.get('max_dd',0)}%</div></div>
<div class=stat><div class=lbl>Sharpe</div><div class=vl>{oos_stats.get('sharpe',0)}</div></div>
<div class=stat><div class=lbl>Sortino</div><div class=vl>{oos_stats.get('sortino',0)}</div></div>
</div>
</div>

{regime_filter_note}

<div class="card">
<h2>Walk-Forward Windows</h2>
<table><tr><th>Period</th><th>Trades</th><th>Win Rate</th><th>Net P&amp;L</th><th>PF</th><th>Max DD</th><th>Sharpe</th><th>Sortino</th></tr>
{wf_rows}
</table>
</div>

<div class="card">
<h2>Regime Breakdown (Full Period)</h2>
<table><tr><th>Regime</th><th>Trades</th><th>Win Rate</th><th>Net P&amp;L</th><th>PF</th></tr>
{regime_rows}
</table>
</div>

<div class="card">
<h2>Cost-Aware Threshold Sweep</h2>
<table><tr><th>Threshold</th><th>Trades</th><th>Win Rate</th><th>Net P&amp;L</th><th>PF</th><th>Costs</th></tr>
{thr_rows}
</table>
</div>

<div class="card">
<h2>Feature Importance (Top 15)</h2>
<table><tr><th>Rank</th><th>Feature</th><th>Importance</th><th>Flag</th></tr>
{feat_rows}
</table>
</div>

<div class="card">
<h2>Equity Curve (Full)</h2>
<svg viewBox='0 0 600 220' width='100%' height='220'>
<rect x='0' y='0' width='600' height='220' fill='#0d1117' rx='6'/>
{eq_svg}
<line x1='20' y1='20' x2='20' y2='200' stroke='#30363d' stroke-width='1'/>
<line x1='20' y1='200' x2='580' y2='200' stroke='#30363d' stroke-width='1'/>
</svg>
</div>

<div class="card">
<h2>Drawdown</h2>
<svg viewBox='0 0 600 120' width='100%' height='120'>
<rect x='0' y='0' width='600' height='120' fill='#0d1117' rx='6'/>
{dd_svg}
</svg>
</div>

<div class="card">
<h2>Monthly P&amp;L</h2>
<svg viewBox='0 0 600 200' width='100%' height='200'>
<rect x='0' y='0' width='600' height='200' fill='#0d1117' rx='6'/>
{mon_svg}
</svg>
</div>

<div class="card">
<h2>Trade P&amp;L Distribution</h2>
<svg viewBox='0 0 600 140' width='100%' height='140'>
<rect x='0' y='0' width='600' height='140' fill='#0d1117' rx='6'/>
{trade_svg}
</svg>
</div>

<div class="card">
<h2>Last 20 Trades</h2>
<table><tr><th>#</th><th>Time</th><th>Dir</th><th>Regime</th><th>Entry</th><th>Exit</th><th>Reason</th><th>Bars</th><th>Gross</th><th>Cost</th><th>Net</th><th>Result</th></tr>
{trade_rows}
</table>
</div>
</div></body></html>"""

    path = os.path.join(BASE, "backtest_report.html")
    with open(path, "w", encoding="utf-8") as f:
        f.write(html)
    webbrowser.open(f"file://{os.path.abspath(path)}")

    print(f"\n{'='*70}")
    print(f"  FINAL SUMMARY")
    print(f"{'='*70}")
    print(f"  Data: {len(df)} candles ({date_range})")
    print(f"  Best threshold: >{best_thr}%")
    print(f"  In-Sample:  {is_stats.get('trades',0)} trades | WR: {is_stats.get('win_rate',0)}% | Net: {is_stats.get('pnl_net',0):+.2f}% | PF: {is_stats.get('profit_factor',0)}x | DD: {is_stats.get('max_dd',0)}%")
    print(f"  Out-Sample: {oos_stats.get('trades',0)} trades | WR: {oos_stats.get('win_rate',0)}% | Net: {oos_stats.get('pnl_net',0):+.2f}% | PF: {oos_stats.get('profit_factor',0)}x | DD: {oos_stats.get('max_dd',0)}%")
    print(f"  Profitable regimes: {', '.join(sorted(profitable_regimes)) if profitable_regimes else 'NONE'}")
    print(f"  Report: {path}")
    print(f"{'='*70}")


if __name__ == "__main__":
    run()
