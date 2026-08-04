import os, sys, logging

# Fast-path CLI commands that don't need ML stack
if len(sys.argv) > 1 and sys.argv[1] in ("risk_report",):
    from datetime import datetime, timezone, timedelta
    from config import Config
    from risk import RiskManager
    IST = timezone(timedelta(hours=5, minutes=30))
    rm = RiskManager(Config())
    r = rm.get_report()
    print(f"  Risk Report — {r['date']}")
    print(f"  {'='*45}")
    print(f"  Daily P&L:               {r['daily_pnl_pct']:+.2f}%")
    print(f"  Trades taken today:       {r['daily_trade_count']}")
    print(f"  Pending today:            {r['pending_trades']}")
    print(f"  Closed today:             {r['closed_trades']}")
    print(f"  Consecutive losses:       {r['consecutive_losses']}")
    print(f"  Circuit breaker:          {'ACTIVE' if r['circuit_breaker'] else 'OK'} {r['circuit_breaker_reason']}")
    print(f"  Conf stability:           {'FLAGGED' if r['conf_stability_flag'] else 'OK'}")
    print(f"  Kelly fraction:           {r['kelly_fraction']:.1%}")
    print(f"  Last confidence:          {r['last_conf']}")
    exit()

os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"
import warnings
warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.ERROR)
import numpy as np
import pandas as pd

from config import Config
from angel import AngelClient
from features import compute_features, features_to_array, compute_ema, compute_atr, compute_rsi
from signals import compute_indicator_signals, compute_bias_score, combine_ml_and_indicators, combine_with_regime_and_tf, hybrid_ml_first
from regime import detect_regime, regime_to_strategy
from multitf import get_multi_tf_alignment
from model import HybridModel, load_model
from deep_model import load_lstm
from options_data import compute_options_bias, log_options_snapshot, get_option_feature_names as _opt_names
from journal import save_signal, check_trade, update_trade, close_day, print_journal, print_report, save_last_signal, check_pending_trades, can_save_signal, _load as _load_journal_data
from explain import build_explanation, print_explanation
from news_sentiment import get_score, print_news
from quality import get_quality, print_quality
from risk import RiskManager
from datetime import datetime, timezone, timedelta

IST = timezone(timedelta(hours=5, minutes=30))
config = Config()
angel = AngelClient(config)
risk_mgr = RiskManager(config)

print("=" * 60)
print("  NIFTY 50 SIGNAL CHECKER")
print("=" * 60)

if len(sys.argv) > 1:
    if sys.argv[1] == "journal":
        from webpage import open_journal
        open_journal()
        exit()
    elif sys.argv[1] == "report":
        period = sys.argv[2] if len(sys.argv) > 2 else "daily"
        from webpage import open_report
        open_report(period)
        exit()
    elif sys.argv[1] == "analyze":
        from webpage import open_analyze
        open_analyze()
        exit()
    elif sys.argv[1] == "update":
        from webpage import open_update
        open_update()
        exit()
    elif sys.argv[1] == "csv":
        from analyze import export_csv
        export_csv()
        exit()
    elif sys.argv[1] == "dashboard":
        from dashboard import build
        build()
        exit()
    elif sys.argv[1] == "backtest":
        from backtest_report import run as run_bt
        run_bt()
        exit()
    elif sys.argv[1] == "train":
        from train_v2 import main as train_main
        train_main()
        exit()
    elif sys.argv[1] == "fetch_data":
        logging.getLogger().setLevel(logging.INFO)
        from angel import AngelClient, DATA_DIR
        from data_quality import check_data_quality, print_quality_report
        from regime import detect_regime
        import os
        days = int(sys.argv[2]) if len(sys.argv) > 2 else 720
        chunk = int(sys.argv[3]) if len(sys.argv) > 3 else 30
        print(f"  Fetching {days} days of NIFTY 15-min data ({chunk}-day chunks)...")
        angel = AngelClient(config)
        angel.login()
        df = angel.fetch_nifty_data(days=days, chunk_days=chunk)
        if df is None or len(df) < 100:
            print("  FAILED: No data returned")
            exit(1)
        report = check_data_quality(df)
        print(f"\n--- Data Summary ---")
        print_quality_report(report)
        cache_path = os.path.join(DATA_DIR, "nifty_15m.parquet")
        if os.path.exists(cache_path):
            size_mb = os.path.getsize(cache_path) / (1024 * 1024)
            print(f"  Cache file    : {cache_path} ({size_mb:.1f} MB)")
        print(f"\n--- Regime Diversity ---")
        df_daily = df.resample("D", on="timestamp").agg({
            "open": "first", "high": "max", "low": "min",
            "close": "last", "volume": "sum"
        }).dropna().reset_index()
        df_daily.columns = ["timestamp", "open", "high", "low", "close", "volume"]
        qkey = df_daily["timestamp"].dt.year.astype(str) + "-Q" + df_daily["timestamp"].dt.quarter.astype(str)
        regime_counts = {}
        for q, grp in df_daily.groupby(qkey):
            if len(grp) < 40:
                continue
            regime_info, _, _ = detect_regime(grp.reset_index(drop=True))
            if regime_info and regime_info != "unknown":
                regime_counts[regime_info] = regime_counts.get(regime_info, 0) + 1
        total = sum(regime_counts.values()) if regime_counts else 1
        for reg in ["trending_up", "trending_down", "sideways", "volatile"]:
            count = regime_counts.get(reg, 0)
            pct = count / total * 100
            marker = " OK" if count > 0 else " MISSING"
            print(f"  {reg:<20s}: {count:>4d} quarters ({pct:>5.1f}%){marker}")
        if regime_counts:
            missing = [r for r in ["trending_up", "trending_down", "sideways", "volatile"] if regime_counts.get(r, 0) == 0]
            if missing:
                print(f"  WARNING: regimes missing: {', '.join(missing)}")
            else:
                print(f"  Regime diversity: ALL REGIMES COVERED ({total} quarters)")
        else:
            print(f"  WARNING: no regimes detected")
        print(f"\n  To use in backtest, run: python check_signal.py backtest")
        exit()

angel.login()
ltp = angel.get_ltp()
if ltp is None:
    import yfinance as yf
    df_yf = yf.download("^NSEI", period="2d", interval="15m", progress=False)
    if not df_yf.empty:
        ltp = round(float(df_yf["Close"].iloc[-1].iloc[0] if hasattr(df_yf["Close"].iloc[-1], 'iloc') else df_yf["Close"].iloc[-1]), 2)
if not ltp:
    print("  Price not available"); exit()

xgb = load_model(config.MODEL_PATH)
if xgb is None:
    print("  Model not found! Run: python train.py"); exit()
lstm = load_lstm(config.LSTM_MODEL_PATH)
hybrid = HybridModel(xgb_model=xgb, lstm_model=lstm, xgb_weight=config.XGB_WEIGHT)

keep_idx = None
if os.path.exists("keep_mask.npy"):
    km = np.load("keep_mask.npy")
    keep_idx = np.where(km)[0]

df = angel.get_nifty_candles(config.HISTORICAL_CANDLES)
if df is None or len(df) < 55:
    import yfinance as yf
    df = yf.download("^NSEI", period="15d", interval="15m", progress=False)
    if df.empty: print("  No data"); exit()
    df.columns = ["_".join(col).strip() if isinstance(col, tuple) else col for col in df.columns]
    df = df.reset_index().rename(columns={"Datetime": "timestamp",
        "Open_^NSEI": "open", "High_^NSEI": "high", "Low_^NSEI": "low",
        "Close_^NSEI": "close", "Volume_^NSEI": "volume"}).dropna().reset_index(drop=True)
    if len(df) < 55: print("  Insufficient data"); exit()

feat = compute_features(df)
arr = features_to_array(feat)
if keep_idx is not None:
    arr = arr[keep_idx]
ml_dir, ml_conf = hybrid.predict(df, arr)
ind = compute_indicator_signals(df)
bias = compute_bias_score(ind)
options_score = compute_options_bias(ltp)
regime_info, dir_score, regime_details = detect_regime(df)
tf_info = get_multi_tf_alignment()
strategy = regime_to_strategy(regime_info, dir_score)

final_dir, final_conf, source = hybrid_ml_first(
    ml_dir, ml_conf, bias, options_score, regime_details, tf_info
)
if final_dir == 2:
    final_dir = ml_dir
    final_conf = ml_conf
signal = "BUY" if final_dir else "SELL"
entry = ltp

# Log options features snapshot for forward-testing (internal cooldown)
opt_feat = {k: feat.get(k, 0) for k in _opt_names()}
log_options_snapshot(ltp, signal, final_conf, opt_feat)

close_s = df["close"]
last_close = float(close_s.iloc[-1])
ema50_val = float(compute_ema(close_s, 50).iloc[-1]) if len(df) >= 50 else last_close
has_ema200 = len(df) >= 200
ema200_val = float(compute_ema(close_s, 200).iloc[-1]) if has_ema200 else None
atr_val = float(compute_atr(df).iloc[-1]) if len(df) >= 14 else last_close * 0.005

print(f"  ML Direction: {'BUY' if ml_dir else 'SELL'}")
print(f"  ML Confidence: {ml_conf:.1f}%")
print(f"  Direction Source: {source}")
print(f"  Final Signal: {signal}")
print(f"  Final Confidence: {final_conf:.1f}%")

daily_trend = feat.get("daily_trend", 0)
daily_rsi = feat.get("daily_rsi", 50)

vol_ratio = feat.get("vol_sma20_ratio", 0)
vol_spike = feat.get("vol_spike", 0)
obv_trend = feat.get("obv_trend", 0)
obv_dir = "UP" if obv_trend > 0 else "DOWN"
vwap_dist = feat.get("vwap_dist", 0)

now_ist = datetime.now(IST)
now_floor = now_ist.replace(microsecond=0)
trade_start = now_ist.replace(hour=9, minute=45, second=0, microsecond=0)
trade_end = now_ist.replace(hour=14, minute=30, second=0, microsecond=0)
in_trade_window = trade_start <= now_floor <= trade_end

exp = build_explanation(signal, final_dir, final_conf, ml_dir, ml_conf, bias, options_score, entry, feat, df)
news = get_score()

is_sell = not final_dir
news_dir = "SELL" if news["score"] < -0.15 else ("BUY" if news["score"] > 0.15 else "NEUTRAL")
news_matches = (news_dir == "NEUTRAL") or (is_sell and news_dir == "SELL") or (not is_sell and news_dir == "BUY")
news_weight = 0.02
news_adj = abs(news["score"]) * news_weight * 100
if not news_matches:
    news_adj = -news_adj
adjusted_conf = final_conf + news_adj

q = get_quality(exp, news, final_dir, final_conf)
short_trend = q["short_term_trend"]

obv_ok = (signal == "SELL" and obv_dir == "DOWN") or (signal == "BUY" and obv_dir == "UP")
volume_ok = vol_ratio >= 1.0

index_without_volume = (df["volume"] == 0).all()
if index_without_volume:
    obv_ok = True
    volume_ok = True

if not obv_ok:
    adjusted_conf -= config.PENALTY_OBV_MISMATCH
if short_trend not in ("NEUTRAL", signal):
    adjusted_conf -= config.PENALTY_CONFLICT_TREND
if not volume_ok:
    adjusted_conf -= config.PENALTY_LOW_VOLUME

adjusted_conf = max(0, min(100, adjusted_conf))

atr_mult_sl = config.REGIME_SL_MAP.get(regime_info, 2.0)
atr_mult_tp = config.REGIME_TP_MAP.get(regime_info, 4.0)
if adjusted_conf < config.CONF_LOW_THRESHOLD:
    atr_mult_sl = min(atr_mult_sl, config.ATR_SL_MAX_LOW_CONF)
    atr_mult_tp = min(atr_mult_tp, config.ATR_TP_MAX_LOW_CONF)
elif adjusted_conf > config.CONF_HIGH_THRESHOLD:
    atr_mult_sl = max(atr_mult_sl, config.ATR_SL_MIN_HIGH_CONF)
    atr_mult_tp = max(atr_mult_tp, config.ATR_TP_MIN_HIGH_CONF)
sl = entry - atr_val * atr_mult_sl if final_dir else entry + atr_val * atr_mult_sl
target = entry + atr_val * atr_mult_tp if final_dir else entry - atr_val * atr_mult_tp
sl_pct = abs(entry - sl) / entry
target_pct = abs(target - entry) / entry
rr = abs((target - entry) / (entry - sl)) if abs(entry - sl) > 0 else 0

conf_req = int(os.environ.get("CONF_REQ", "85"))
conf_mode = {85: "Quality", 83: "Balanced", 80: "Aggressive"}.get(conf_req, f"Custom-{conf_req}")

# Base position size from confidence (then risk layer adjusts)
position_size = 1.0 if adjusted_conf >= conf_req else (0.5 if adjusted_conf >= conf_req - 5 else 0.25)

trade_signal = adjusted_conf >= conf_req and in_trade_window and rr >= config.RR_MINIMUM and obv_ok and volume_ok

# Risk management layer
atr_pct = risk_mgr.compute_atr_pct(df)
risk_blocks, risk_halve = risk_mgr.can_trade(df, adjusted_conf, atr_pct)

if trade_signal and risk_blocks:
    trade_signal = False  # risk layer blocks the trade

# Apply risk-based position sizing override
final_pos_pct, pos_details = risk_mgr.final_position_size(
    position_size * 100, atr_pct
)
if risk_halve:
    final_pos_pct = round(final_pos_pct * 0.5, 1)
position_size = final_pos_pct / 100.0

print(f"  {'='*55}")
print(f"  || SIGNAL: {signal:<6} | Nifty: {entry:<8.2f} | Mode: {conf_mode:<10} ||")
print(f"  {'='*55}")
print(f"  || Entry: {entry:<10.2f}  | SL: {sl:<10.2f}  | Target: {target:<10.2f} ||")
print(f"  || RR Ratio: {rr:<.2f}  | Risk: {sl_pct*100:.1f}%  | Reward: {target_pct*100:.1f}%            ||")
print(f"  {'='*55}")
print(f"  || ML: {ml_conf:.1f}%  | Tech: {bias:+.3f}  | Opt: {options_score:+.3f}  | Vol: {vol_ratio:.2f}x{'!' if vol_spike else ''} ||")
daily_icon = "+" if daily_trend == 1 else ("-" if daily_trend == -1 else "~")
print(f"  |{'='*53}|")
content = []
content.append("  CONFIDENCE BREAKDOWN")
content.append("-" * 47)
content.append(f"  ML          : {ml_conf:.1f}%")
content.append(f"  Technical   : {bias:+.3f}")
content.append(f"  Options     : {options_score:+.3f}")
content.append(f"  Base Signal : {final_conf:>5.1f}%")
if abs(news_adj) > 1:
    lbl = "News Penalty" if not news_matches else "News Boost"
    content.append(f"  {lbl}: {news_adj:+5.1f}%")
content.append("-" * 47)
content.append(f"  Final Score : {adjusted_conf:>5.1f}%")
content.append(f"  Threshold   : {conf_req}.0%")
tf_label = f"Daily: {daily_icon} | Vol: {'OK' if volume_ok else 'LOW'} | Window: {'In' if in_trade_window else 'OUT'}"
content.append(f"  {tf_label}")
content.append(f"  Position    : {final_pos_pct:.0f}% (ATR: {pos_details.get('atr_pct','?'):.1f}% Kelly: {pos_details.get('kelly',1):.0%})")
dec = "TRADE" if trade_signal else "SKIP"
content.append(f"  Decision    : {dec}")
content.append(f"  Regime: {regime_info:<12} | Strategy: {strategy}")
tf_alignment = tf_info.get("alignment", "?") if tf_info else "?"
tf_strength = tf_info.get("strength", 0) if tf_info else 0
content.append(f"  Multi-TF: {tf_alignment:<7} | Strength: {tf_strength:.2f}")
content.append("-" * 47)
content.append(f"  OBV: {obv_dir:<4}  VWAP: {vwap_dist:+.2f}%")
for c in content:
    print(f"  | {c:<49}|")
print(f"  {'='*55}")

if trade_signal:
    print(f"  || {'='*49} ||")
    ct_tag = "CT " if short_trend not in ("NEUTRAL", signal) else ""
    print(f"  ||  TRADE SIGNAL: {signal} at {entry:.2f} ({conf_req}%+ OK)            ||")
    print(f"  ||  Position Size: {position_size*100:.0f}%                               ||")
    conflict = q.get("conflict", "LOW") if final_conf >= 60 else "LOW"
    news_adj_val = news_adj if abs(news_adj) > 1 else 0
    regime_bonus = 0
    tf_bonus = 0
    if regime_details and tf_info:
        reg_align = 1 if (regime_details.get("direction_score", 0) > 0 and final_dir) or (regime_details.get("direction_score", 0) < 0 and not final_dir) else -1
        regime_bonus = 0.1 if reg_align == 1 else -0.1
        tf_align = tf_info.get("alignment", "neutral")
        tf_bonus_val = 0.15 if (tf_align == "bullish" and final_dir) or (tf_align == "bearish" and not final_dir) else (-0.15 if (tf_align == "bullish" and not final_dir) or (tf_align == "bearish" and final_dir) else 0)
        tf_bonus = tf_bonus_val
    # Log blocked reasons to risk manager
    for rb in risk_blocks:
        risk_mgr.log_blocked(rb)
    if can_save_signal():
        trade_id = save_signal(entry, signal, adjusted_conf, obv_dir, rr, sl, target,
            "SPIKE" if vol_spike else "normal", conflict,
            regime=regime_info, regime_score=dir_score, tf_alignment=tf_info.get("alignment") if tf_info else None,
            tf_strength=tf_info.get("strength") if tf_info else None, strategy=strategy,
            ml_conf=ml_conf, tech_bias=bias, options_score=options_score,
            news_adj=news_adj_val, regime_bonus=regime_bonus, tf_bonus=tf_bonus)
        print(f"  ||  Trade ID: {trade_id}                                                ||")
        print(f"  ||  Saved to journal!                                              ||")
        if pos_details.get("kelly", 1.0) < 0.9 or pos_details.get("atr_size", 100) < 100:
            print(f"  ||  Position: {final_pos_pct:.0f}% (ATR={pos_details.get('atr_pct','?'):.1f}% "
                  f"Kelly={pos_details.get('kelly',1):.0%})                       ||")
    else:
        print(f"  ||  SKIPPED (cooldown): last signal <25 min ago                        ||")
else:
    reasons = []
    if adjusted_conf < conf_req: reasons.append(f"Conf {adjusted_conf:.1f}% < {conf_req}%")
    if not in_trade_window:
        reasons.append("Before 9:45 AM" if now_ist < trade_start else "After 2:30 PM")
    if rr < config.RR_MINIMUM: reasons.append(f"RR {rr:.2f} < {config.RR_MINIMUM}")
    if not obv_ok: reasons.append("OBV mismatch")
    if not volume_ok: reasons.append("Low volume")
    if risk_blocks:
        reasons.append(f"Risk: {'; '.join(risk_blocks)}")
    print(f"  || STATUS: SKIP - {'; '.join(reasons)}     ||")

print(f"  {'='*55}")

if final_conf >= 60:
    print_quality(q)
    print_explanation(exp)
    print_news(news)

state = dict(
    signal=signal, price=entry, timestamp=datetime.now(IST).strftime("%Y-%m-%d %I:%M %p"),
    entry=entry, sl=sl, target=target,
    adjusted_conf=round(adjusted_conf, 1), rr=round(rr, 2),
    decision="TRADE" if trade_signal else "SKIP",
    ml_conf=round(ml_conf, 1), bias=round(bias, 3), options_score=round(options_score, 3),
    final_conf=round(final_conf, 1),
    news_label=("News Penalty" if not news_matches else "News Boost") if abs(news_adj) > 1 else "News",
    news_adj=round(news_adj, 1),
    obv_dir=obv_dir, vwap_dist=round(vwap_dist, 2), vol_ratio=round(vol_ratio, 2),
    vol_spike=int(vol_spike),
    conflict_display=q.get("conflict", "LOW") if q else "LOW",
    short_trend=q.get("short_term_trend", "") if q else "",
    daily_trend=q.get("daily_trend", "") if q else "",
    news_trend=q.get("news_trend", "") if q else "",
    agreements=q.get("agreements", 0) if q else 0,
    disagrees=q.get("disagrees", 0) if q else 0,
    rec=q.get("recommendation", "") if q else "",
    risk_blocked=risk_blocks,
    position_pct=final_pos_pct,
    kelly=pos_details.get("kelly", 1.0),
)
save_last_signal(state)



if config.TELEGRAM_BOT_TOKEN and config.TELEGRAM_CHAT_ID:
    try:
        import requests as tg_req
        dec_icon = "🟢" if trade_signal else "⏭️"
        risk_info = ""
        if risk_blocks:
            risk_info = f"\nRisk: {'; '.join(risk_blocks[:2])}"
        elif trade_signal and (pos_details.get("kelly", 1.0) < 0.9 or pos_details.get("atr_size", 100) < 100):
            risk_info = f"\nSize: {final_pos_pct:.0f}% (Kelly {pos_details.get('kelly',1):.0%})"
        msg = f"{dec_icon} NIFTY SIGNAL\n{signal} @ {entry:.2f}\nConf: {adjusted_conf:.1f}% | Dec: {dec}\nSL: {sl:.2f} | Tgt: {target:.2f}\nRR: {rr:.2f} | Size: {final_pos_pct:.0f}%{risk_info}\n{datetime.now(IST).strftime('%I:%M %p')}"
        tg_req.post(f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
                    json={"chat_id": config.TELEGRAM_CHAT_ID, "text": msg}, timeout=5)
    except Exception as e:
        logging.error(f"Telegram send failed: {e}")

print(f"  Browse:")
print(f"    python check_signal.py journal       (opens in browser)")
print(f"    python check_signal.py report daily  (opens in browser)")
print(f"    python check_signal.py report weekly (opens in browser)")
print(f"    python check_signal.py analyze       (opens in browser)")
print(f"    python check_signal.py update        (opens in browser)")
print(f"    python check_signal.py dashboard     (opens in browser)")
print(f"    python check_signal.py backtest      (opens in browser)")
print(f"    python check_signal.py train         (train improved model)")
print(f"  Export:")
print(f"    python check_signal.py csv           (saves trades_export.csv)")

# Auto-check pending trades (with EOD force-close if past 14:30)
pending_trades = [t for t in _load_journal_data().get("trades", []) if t["status"] == "pending"]
if pending_trades:
    import yfinance as yf
    df_yf = yf.download("^NSEI", period="1d", interval="5m", progress=False)
    if not df_yf.empty:
        high = float(df_yf["High"].max().iloc[0] if hasattr(df_yf["High"].max(), 'iloc') else df_yf["High"].max())
        low = float(df_yf["Low"].min().iloc[0] if hasattr(df_yf["Low"].min(), 'iloc') else df_yf["Low"].min())
        close_val = float(df_yf["Close"].iloc[-1].iloc[0] if hasattr(df_yf["Close"].iloc[-1], 'iloc') else df_yf["Close"].iloc[-1])
        is_eod = datetime.now(IST).hour >= 15 or (datetime.now(IST).hour == 14 and datetime.now(IST).minute >= 30)
        updated = check_pending_trades(high, low, close_price=close_val if is_eod else None)
        if updated:
            print(f"  Pending trades resolved: {updated} (EOD close @ {close_val:.2f})" if is_eod else f"  SL/target hit for trades: {updated}")
            risk_mgr.update_pnl()  # refresh risk state counters
