import os, sys, time, logging
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"
import warnings
warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.ERROR)

from datetime import datetime, timezone, timedelta
from config import Config
from angel import AngelClient
from features import compute_features, features_to_array
from signals import compute_indicator_signals, compute_bias_score, combine_ml_and_indicators, hybrid_ml_first
from model import HybridModel, load_model
from deep_model import load_lstm
from options_data import compute_options_bias
from regime import detect_regime, regime_to_strategy
from multitf import get_multi_tf_alignment
from journal import save_signal, check_pending_trades, save_last_signal, _load as _load_journal_data
from explain import build_explanation
from news_sentiment import get_score
from quality import get_quality

IST = timezone(timedelta(hours=5, minutes=30))

MARKET_OPEN = 9 * 60 + 15   # 9:15 AM
MARKET_CLOSE = 15 * 60 + 30  # 3:30 PM
MONDAY = 0
FRIDAY = 4
CHECK_INTERVAL = 15 * 60  # 15 minutes

ALREADY_SAVED = set()

def is_market_open():
    now = datetime.now(IST)
    if now.weekday() > FRIDAY:
        return False, "Weekend"
    minutes = now.hour * 60 + now.minute
    if minutes < MARKET_OPEN:
        wait = (MARKET_OPEN - minutes) * 60
        return False, f"Before market open (opens in {wait//60}m)"

    # Check if we're within 15 min of next 15-min candle
    return True, "Open"

def time_to_next_cycle():
    now = datetime.now(IST)
    minutes = now.hour * 60 + now.minute
    if minutes >= MARKET_CLOSE:
        wait_sec = ((24 * 60 - minutes + MARKET_OPEN) * 60)
        return wait_sec
    next_slot = ((minutes // 15) + 1) * 15
    if next_slot >= MARKET_CLOSE:
        next_slot = MARKET_CLOSE
    wait_sec = (next_slot - minutes) * 60 - now.second
    return max(wait_sec, 10)

def run_cycle(angel, hybrid, config, log_cb):
    log_cb("=== CYCLE START ===")

    if not angel.logged_in:
        log_cb("Logging in to Angel One...")
        if not angel.login():
            log_cb("Angel login failed, will retry next cycle")
            return
        log_cb("Login OK")

    ltp = angel.get_ltp()
    if ltp is None:
        try:
            import yfinance as yf
            df_yf = yf.download("^NSEI", period="2d", interval="15m", progress=False)
            if not df_yf.empty:
                ltp = round(float(df_yf["Close"].iloc[-1].iloc[0] if hasattr(df_yf["Close"].iloc[-1], 'iloc') else df_yf["Close"].iloc[-1]), 2)
        except: pass
    if not ltp:
        log_cb("No price data available")
        return

    df = angel.get_nifty_candles(config.HISTORICAL_CANDLES)
    if df is None or len(df) < 55:
        try:
            import yfinance as yf
            df = yf.download("^NSEI", period="15d", interval="15m", progress=False)
            if df.empty: raise Exception("No data")
            df.columns = ["_".join(col).strip() if isinstance(col, tuple) else col for col in df.columns]
            df = df.reset_index().rename(columns={"Datetime": "timestamp",
                "Open_^NSEI": "open", "High_^NSEI": "high", "Low_^NSEI": "low",
                "Close_^NSEI": "close", "Volume_^NSEI": "volume"}).dropna().reset_index(drop=True)
        except:
            log_cb("No data available")
            return
    if len(df) < 55:
        log_cb("Insufficient data")
        return

    feat = compute_features(df)
    arr = features_to_array(feat)
    ml_dir, ml_conf = hybrid.predict(df, arr)
    ind = compute_indicator_signals(df)
    bias = compute_bias_score(ind)
    options_score = compute_options_bias(ltp)
    regime_info, dir_score, regime_details = detect_regime(df)
    tf_info = get_multi_tf_alignment()
    strategy = regime_to_strategy(regime_info, dir_score)
    final_dir, final_conf, source = hybrid_ml_first(ml_dir, ml_conf, bias, options_score, regime_details, tf_info)
    if final_dir == 2:
        final_dir = ml_dir
        final_conf = ml_conf
    signal = "BUY" if final_dir else "SELL"
    sl_pct, target_pct = 0.005, 0.01
    sl = ltp * (1 - sl_pct) if final_dir else ltp * (1 + sl_pct)
    target = ltp * (1 + target_pct) if final_dir else ltp * (1 - target_pct)
    rr = abs((target - ltp) / (ltp - sl))
    vol_ratio = feat.get("vol_sma20_ratio", 0)
    vol_spike = feat.get("vol_spike", 0)
    obv_trend = feat.get("obv_trend", 0)
    obv_dir = "UP" if obv_trend > 0 else "DOWN"
    vwap_dist = feat.get("vwap_dist", 0)

    exp = build_explanation(signal, final_dir, final_conf, ml_dir, ml_conf, bias, options_score, ltp, feat, df)
    news = get_score()

    is_sell = not final_dir
    news_dir = "SELL" if news["score"] < -0.15 else ("BUY" if news["score"] > 0.15 else "NEUTRAL")
    news_matches = (news_dir == "NEUTRAL") or (is_sell and news_dir == "SELL") or (not is_sell and news_dir == "BUY")
    news_weight = 0.10
    news_adj = abs(news["score"]) * news_weight * 100
    if not news_matches:
        news_adj = -news_adj
    adjusted_conf = final_conf + news_adj
    adjusted_conf = max(0, min(100, adjusted_conf))

    trade_signal = (
        adjusted_conf >= 80
        and ((signal == "SELL" and obv_dir == "DOWN") or (signal == "BUY" and obv_dir == "UP"))
        and rr >= 2
    )

    ts = datetime.now(IST).strftime("%I:%M %p")
    log_cb(f"Signal: {signal} | Price: {ltp:.2f} | Conf: {adjusted_conf:.1f}% | {ts}")

    if trade_signal:
        trade_key = f"{ltp:.0f}_{signal}"
        if trade_key not in ALREADY_SAVED:
            q = get_quality(exp, news, final_dir, final_conf) if final_conf >= 60 else None
            conflict = q.get("conflict", "LOW") if q else "LOW"
            trade_id = save_signal(ltp, signal, adjusted_conf, obv_dir, rr, sl, target,
                "SPIKE" if vol_spike else "normal", conflict)
            ALREADY_SAVED.add(trade_key)
            log_cb(f">> TRADE #{trade_id}: {signal} at {ltp:.2f}")
        else:
            log_cb(">> Duplicate trade (same price + direction already saved)")
    else:
        reasons = []
        if adjusted_conf < 80: reasons.append(f"Conf {adjusted_conf:.1f}% < 80")
        if (signal == "SELL" and obv_dir == "UP") or (signal == "BUY" and obv_dir == "DOWN"):
            reasons.append(f"OBV {obv_dir} mismatch")
        if rr < 2: reasons.append(f"RR {rr:.2f}")
        log_cb(f"Skip: {'; '.join(reasons)}")

    state = dict(
        signal=signal, price=ltp, timestamp=datetime.now(IST).strftime("%Y-%m-%d %I:%M %p"),
        entry=ltp, sl=sl, target=target,
        adjusted_conf=round(adjusted_conf, 1), rr=round(rr, 2),
        decision="TRADE" if trade_signal else "SKIP",
        ml_conf=round(ml_conf, 1), bias=round(bias, 3), options_score=round(options_score, 3),
        final_conf=round(final_conf, 1),
        news_label=("News Penalty" if not news_matches else "News Boost") if abs(news_adj) > 1 else "News",
        news_adj=round(news_adj, 1),
        obv_dir=obv_dir, vwap_dist=round(vwap_dist, 2), vol_ratio=round(vol_ratio, 2),
        vol_spike=int(vol_spike),
        conflict_display="", short_trend="", daily_trend="", news_trend="",
        agreements=0, disagrees=0, rec="",
    )
    save_last_signal(state)

    # Check pending trades with validation
    pending = [t for t in _load_journal_data().get("trades", []) if t["status"] == "pending"]
    if pending:
        try:
            from validation import validate_pending_trades, format_validation_result
            validated = validate_pending_trades()
            if validated:
                for vr in validated:
                    lbl = "WIN" if vr["status"] == "correct" else "LOSS"
                    log_cb(f">> Trade #{vr['id']} RESULT: {lbl} | P&L: {vr['pnl']:+.2f}%")
                    log_cb(f">> Reason: {vr['reason']}")
        except Exception as e:
            log_cb(f"Trade update error: {e}")

    log_cb(f"=== CYCLE END ===")


def main():
    print("=" * 55)
    print("  NIFTY 50 AUTO-PILOT")
    print("  Runs every 15 min during market hours")
    print("  Ctrl+C to stop")
    print("=" * 55)

    config = Config()
    angel = AngelClient(config)

    xgb = load_model(config.MODEL_PATH)
    if xgb is None:
        print("  Model not found! Run: python train.py")
        return
    lstm = load_lstm(config.LSTM_MODEL_PATH)
    hybrid = HybridModel(xgb_model=xgb, lstm_model=lstm, xgb_weight=config.XGB_WEIGHT)
    print("  Models loaded")

    cycle_count = 0
    while True:
        try:
            now = datetime.now(IST)
            open_status, reason = is_market_open()

            if not open_status:
                if "Before" in reason:
                    print(f"  {now.strftime('%I:%M %p')} - {reason}")
                else:
                    print(f"  {now.strftime('%I:%M %p')} - {reason}")

                if now.weekday() > FRIDAY:
                    days_until_monday = 7 - now.weekday()
                    wait_sec = days_until_monday * 86400
                    today_elapsed = now.hour * 3600 + now.minute * 60 + now.second
                    wait_sec = wait_sec - today_elapsed + MARKET_OPEN * 60
                else:
                    minutes_today = now.hour * 60 + now.minute
                    if minutes_today >= MARKET_CLOSE:
                        wait_sec = ((24 * 60 - minutes_today + MARKET_OPEN) * 60)
                    else:
                        wait_sec = (MARKET_OPEN - minutes_today) * 60
                wait_sec = max(wait_sec, 60)
                wait_min = wait_sec // 60
                print(f"  Next check in ~{wait_min}m")

                def noop(msg): pass
                time.sleep(min(wait_sec, 300))
                continue

            cycle_start = datetime.now(IST)
            print(f"\n  [{cycle_start.strftime('%H:%M:%S')}] Cycle {cycle_count + 1}")

            def log(msg):
                print(f"  {msg}")

            run_cycle(angel, hybrid, config, log)
            cycle_count += 1

            if datetime.now(IST).hour * 60 + datetime.now(IST).minute >= MARKET_CLOSE:
                print(f"\n  Market closed. Exiting.")
                break

            wait = time_to_next_cycle()
            print(f"  Next check in {wait//60}m {wait%60}s")
            time.sleep(wait)

        except KeyboardInterrupt:
            print(f"\n  Auto-Pilot stopped by user.")
            break
        except Exception as e:
            print(f"\n  Error: {e}")
            time.sleep(60)
            continue

    print("  Auto-Pilot ended.")


if __name__ == "__main__":
    main()
