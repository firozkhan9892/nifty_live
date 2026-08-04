import asyncio, logging, os, sys, requests
os.environ["TF_CPP_MIN_LOG_LEVEL"] = "3"
os.environ["TF_ENABLE_ONEDNN_OPTS"] = "0"
import warnings
warnings.filterwarnings("ignore")
logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")

from datetime import datetime, timezone, timedelta
import pandas as pd
import numpy as np
from telegram import Update
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
from telegram.request import HTTPXRequest

# PID file to prevent multiple instances — kill any previous bot_live process
_PID_FILE = os.path.join(os.path.dirname(__file__), "bot_live.pid")
try:
    if os.path.exists(_PID_FILE):
        with open(_PID_FILE) as f:
            old_pid = int(f.read().strip())
        try:
            os.kill(old_pid, 9)
            logging.warning(f"Killed previous bot instance (PID {old_pid})")
        except (OSError, PermissionError):
            pass
    with open(_PID_FILE, "w") as f:
        f.write(str(os.getpid()))
except Exception as e:
    logging.warning(f"PID file: {e}")

from config import Config
from angel import AngelClient
from features import compute_features, features_to_array, compute_atr
from signals import compute_indicator_signals, compute_bias_score, combine_ml_and_indicators, combine_with_regime_and_tf, hybrid_ml_first
from model import HybridModel, load_model
from deep_model import load_lstm
from options_data import compute_options_bias
from explain import build_explanation
from news_sentiment import get_score
from quality import get_quality
from journal import save_signal, can_save_signal, check_pending_trades, _load as _load_journal_data
from risk import RiskManager
from regime import detect_regime, regime_to_strategy
from multitf import get_multi_tf_alignment

IST = timezone(timedelta(hours=5, minutes=30))
config = Config()
angel = AngelClient(config)
risk_mgr = RiskManager(config)

NO_TRADE_MODE = True
CONF_REQ = int(os.environ.get("CONF_REQ", "85"))
CONF_MODE = {85: "Quality", 83: "Balanced", 80: "Aggressive"}.get(CONF_REQ, f"Custom-{CONF_REQ}")

def compute_adx(df, period=14):
    high, low, close = df["high"], df["low"], df["close"]
    tr = pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
    atr = tr.rolling(period).mean()
    plus_dm = high.diff().clip(lower=0)
    minus_dm = low.diff().clip(upper=0).abs()
    plus_di = 100 * (plus_dm.ewm(alpha=1/period).mean() / atr.replace(0, np.nan))
    minus_di = 100 * (minus_dm.ewm(alpha=1/period).mean() / atr.replace(0, np.nan))
    dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, np.nan)
    return dx.rolling(period).mean()

def fetch_1h_trend():
    try:
        import yfinance as yf
        df1h = yf.download("^NSEI", period="5d", interval="60m", progress=False)
        if df1h.empty or len(df1h) < 26:
            return "NEUTRAL"
        close = df1h["Close"] if "Close" in df1h.columns else df1h["Close_^NSEI"]
        ema20 = close.ewm(span=20).mean()
        ema50 = close.ewm(span=50).mean()
        if close.iloc[-1] > ema20.iloc[-1] > ema50.iloc[-1]:
            return "BUY"
        elif close.iloc[-1] < ema20.iloc[-1] < ema50.iloc[-1]:
            return "SELL"
        return "NEUTRAL"
    except:
        return "NEUTRAL"

xgb = load_model(config.MODEL_PATH)
lstm = load_lstm(config.LSTM_MODEL_PATH)
hybrid = HybridModel(xgb_model=xgb, lstm_model=lstm, xgb_weight=config.XGB_WEIGHT) if xgb else None

def is_market_hours():
    now = datetime.now(IST)
    if now.weekday() >= 5: return False
    h, m = now.hour, now.minute
    mins = h * 60 + m
    return 555 <= mins <= 930

def generate_signal():
    if hybrid is None: return None
    angel.login()
    ltp = angel.get_ltp()
    if ltp is None:
        import yfinance as yf
        df_yf = yf.download("^NSEI", period="2d", interval="15m", progress=False)
        if not df_yf.empty:
            c = df_yf["Close"].iloc[-1]
            ltp = round(float(c.iloc[0] if hasattr(c, "iloc") else c), 2)
        else:
            return None
    if not ltp: return None

    df = angel.get_nifty_candles(100)
    if df is None or len(df) < 55:
        import yfinance as yf
        df = yf.download("^NSEI", period="15d", interval="15m", progress=False)
        if df.empty: return None
        df.columns = ["_".join(c).strip() if isinstance(c, tuple) else c for c in df.columns]
        df = df.reset_index().rename(columns={"Datetime": "timestamp",
            "Open_^NSEI": "open", "High_^NSEI": "high", "Low_^NSEI": "low",
            "Close_^NSEI": "close", "Volume_^NSEI": "volume"}).dropna().reset_index(drop=True)
        if len(df) < 55: return None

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
    entry = ltp

    vol_ratio = feat.get("vol_sma20_ratio", 0)
    obv_trend = feat.get("obv_trend", 0)
    obv_dir = "UP" if obv_trend > 0 else "DOWN"
    vol_spike = feat.get("vol_spike", 0)

    now = datetime.now(IST)
    now_floor = now.replace(microsecond=0)
    trade_start = now.replace(hour=9, minute=45, second=0, microsecond=0)
    trade_end = now.replace(hour=14, minute=30, second=0, microsecond=0)
    in_window = trade_start <= now_floor <= trade_end

    exp = build_explanation(signal, final_dir, final_conf, ml_dir, ml_conf, bias, options_score, entry, feat, df)
    news = get_score()
    is_sell = not final_dir
    news_dir = "SELL" if news["score"] < -0.15 else ("BUY" if news["score"] > 0.15 else "NEUTRAL")
    news_matches = (news_dir == "NEUTRAL") or (is_sell and news_dir == "SELL") or (not is_sell and news_dir == "BUY")
    news_adj = abs(news["score"]) * 0.02 * 100
    if not news_matches: news_adj = -news_adj
    adjusted_conf = max(0, min(100, final_conf + news_adj))

    q = get_quality(exp, news, final_dir, final_conf)
    short_trend = q["short_term_trend"]
    volume_ok = vol_ratio >= 1.0
    obv_ok = (signal == "BUY" and obv_dir == "UP") or (signal == "SELL" and obv_dir == "DOWN")

    if not obv_ok: adjusted_conf -= 5
    if short_trend not in ("NEUTRAL", signal): adjusted_conf -= 7
    if not volume_ok: adjusted_conf -= 5
    adjusted_conf = max(0, min(100, adjusted_conf))

    position_size = 1.0 if adjusted_conf >= CONF_REQ else (0.5 if adjusted_conf >= CONF_REQ - 5 else 0.25)

    # Risk management checks
    atr_pct = risk_mgr.compute_atr_pct(df)
    risk_blocks, risk_halve = risk_mgr.can_trade(df, adjusted_conf, atr_pct)
    final_pos_pct, pos_details = risk_mgr.final_position_size(position_size * 100, atr_pct)
    if risk_halve:
        final_pos_pct = round(final_pos_pct * 0.5, 1)
    position_size = final_pos_pct / 100.0

    atr_val = float(compute_atr(df).iloc[-1]) if len(df) >= 14 else entry * 0.005
    sl = entry + atr_val * 2.0 if not final_dir else entry - atr_val * 2.0
    target = entry - atr_val * 4.0 if not final_dir else entry + atr_val * 4.0

    close_s = df["close"]
    ema50_val = close_s.ewm(span=50).mean().iloc[-1] if len(df) >= 50 else None
    ema200_val = close_s.ewm(span=200).mean().iloc[-1] if len(df) >= 200 else None
    adx_series = compute_adx(df)
    adx_val = float(adx_series.iloc[-1]) if adx_series is not None and not adx_series.empty else 0

    strong_trend_ok = True
    strong_trend_reason = ""
    if ema50_val is not None:
        price = float(close_s.iloc[-1])
        if signal == "BUY":
            if ema200_val is not None:
                if not (price > ema50_val > ema200_val):
                    strong_trend_ok = False
                    strong_trend_reason = f"Price {price:.0f} / EMA50 {ema50_val:.0f} / EMA200 {ema200_val:.0f} not aligned BUY"
            elif not (price > ema50_val):
                strong_trend_ok = False
                strong_trend_reason = f"Price {price:.0f} < EMA50 {ema50_val:.0f}"
        else:
            if ema200_val is not None:
                if not (price < ema50_val < ema200_val):
                    strong_trend_ok = False
                    strong_trend_reason = f"Price {price:.0f} / EMA50 {ema50_val:.0f} / EMA200 {ema200_val:.0f} not aligned SELL"
            elif not (price < ema50_val):
                strong_trend_ok = False
                strong_trend_reason = f"Price {price:.0f} > EMA50 {ema50_val:.0f}"
    if adx_val <= 25:
        strong_trend_ok = False
        strong_trend_reason += f" | ADX {adx_val:.1f} <= 25"

    vol_ma20 = df["volume"].rolling(20).mean().iloc[-1]
    current_vol = float(df["volume"].iloc[-1])
    volume_spike_ok = current_vol > vol_ma20 * 1.5

    h1_trend = fetch_1h_trend()
    h1_conflict = h1_trend not in ("NEUTRAL", signal)

    rsi_14 = feat.get("rsi_14", 50)
    rsi_tight_ok = True
    if signal == "BUY" and not (55 < rsi_14 < 70):
        rsi_tight_ok = False
    elif signal == "SELL" and not (30 < rsi_14 < 45):
        rsi_tight_ok = False

    vol_status = "high" if vol_spike else ("low" if vol_ratio < 1.0 else "normal")
    reg_align = 1 if (regime_details.get("direction_score", 0) > 0 and final_dir) or (regime_details.get("direction_score", 0) < 0 and not final_dir) else -1 if regime_details else 0
    regime_bonus = 0.1 if reg_align == 1 else (-0.1 if reg_align == -1 else 0)
    tf_align = tf_info.get("alignment", "neutral") if tf_info else "neutral"
    tf_bonus_val = 0.15 if (tf_align == "bullish" and final_dir) or (tf_align == "bearish" and not final_dir) else (-0.15 if (tf_align == "bullish" and not final_dir) or (tf_align == "bearish" and final_dir) else 0)
    try:
        if can_save_signal():
            save_signal(entry, signal, adjusted_conf, obv_dir, 2.0, sl, target, vol_status, q.get("conflict", "LOW"),
                        regime=regime_info, regime_score=dir_score,
                        tf_alignment=tf_info.get("alignment") if tf_info else None,
                        tf_strength=tf_info.get("strength") if tf_info else None, strategy=strategy,
                        ml_conf=ml_conf, tech_bias=bias, options_score=options_score,
                        news_adj=news_adj if abs(news_adj) > 1 else 0,
                        regime_bonus=regime_bonus, tf_bonus=tf_bonus_val)
    except Exception as e:
        logging.error(f"save_signal failed: {e}")

    return {
        "signal": signal, "entry": entry, "sl": sl, "target": target,
        "conf": round(adjusted_conf, 1), "obv": obv_dir,
        "regime": regime_info, "tf_alignment": tf_info.get("alignment") if tf_info else None,
        "strategy": strategy,
        "in_window": in_window, "timestamp": now.strftime("%I:%M %p"),
        "final_dir": final_dir,
        "position_pct": final_pos_pct,
        "risk_blocks": risk_blocks,
        "filters": {
            "trend_ok": strong_trend_ok,
            "obv_ok": obv_ok,
            "rsi_ok": rsi_tight_ok,
            "vol_spike_ok": volume_spike_ok,
            "h1_ok": not h1_conflict,
            "no_trade": NO_TRADE_MODE,
            "adx": round(adx_val, 1),
        },
    }

def format_signal(s):
    if s is None: return "Signal generate nahi ho paaya"
    f = s.get("filters", {})
    no_trade = f.get("no_trade", False)
    obv_ok = f.get("obv_ok", True)
    trend_ok = f.get("trend_ok", True)
    rsi_ok = f.get("rsi_ok", True)
    vol_spike_ok = f.get("vol_spike_ok", True)
    h1_ok = f.get("h1_ok", True)
    conf_ok = s["conf"] >= CONF_REQ
    in_window = s["in_window"]

    if no_trade:
        decision = "NO TRADE (Paper Mode)"
    elif not trend_ok:
        decision = f"BLOCKED (Trend {f.get('adx','?')})"
    elif not obv_ok:
        decision = "BLOCKED (OBV)"
    elif not vol_spike_ok:
        decision = "BLOCKED (Volume)"
    elif not h1_ok:
        decision = "BLOCKED (1H conflict)"
    elif not rsi_ok:
        decision = "BLOCKED (RSI)"
    elif conf_ok and in_window:
        decision = f"TRADE (R:{s['conf']:.0f} A:{f.get('adx','?')})"
    else:
        decision = f"SKIP ({s['conf']:.0f}%)"

    return (
        f" Nifty Signal [{CONF_MODE}]\n"
        f"Signal: {s['signal']} @ {s['entry']:.2f}\n"
        f"Confidence: {s['conf']:.0f}% (min 85) | Decision: {decision}\n"
        f"SL: {s['sl']:.0f} | Target: {s['target']:.0f}\n"
        f"ADX: {f.get('adx','?')} Vol: {'H' if vol_spike_ok else 'L'} 1H: {'OK' if h1_ok else 'X'}"
    )

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        " Nifty Signal Bot (V3)\n\n"
        f"Mode: *{CONF_MODE}* (conf ≥{CONF_REQ}%)\n"
        "Auto signal every 30 min (9:45-2:30)\n"
        "Just type any message to get instant signal\n\n"
        "/next - Manual signal\n"
        "/status - Bot health",
        parse_mode="Markdown"
    )

async def next_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(" Generating signal...")
    try:
        s = await asyncio.to_thread(generate_signal)
        await update.message.reply_text(format_signal(s), parse_mode="Markdown")
    except Exception as e:
        import traceback
        err = traceback.format_exc()
        logging.error(f"next_cmd error: {err}")
        await update.message.reply_text(f"Error: {str(e)[:150]}")

async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    m = " Model loaded" if hybrid else " No model"
    now = datetime.now(IST)
    mk = " Open" if is_market_hours() else " Closed"
    await update.message.reply_text(
        f"🤖 *Bot Status*\n{m}\nMarket: {mk}\nTime: {now.strftime('%I:%M %p')} IST\nMode: {CONF_MODE} (≥{CONF_REQ}%)\nInterval: 30 min",
        parse_mode="Markdown"
    )

async def report_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    from journal import print_report
    import io, contextlib
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        print_report("all")
    await update.message.reply_text(f"📊 *Paper Trading Report*\n```\n{buf.getvalue()}```", parse_mode="Markdown")

async def handle_text(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(" Generating signal...")
    try:
        s = await asyncio.to_thread(generate_signal)
        await update.message.reply_text(format_signal(s), parse_mode="Markdown")
    except Exception as e:
        import traceback
        err = traceback.format_exc()
        logging.error(f"handle_text error: {err}")
        await update.message.reply_text(f"Error: {str(e)[:150]}")

async def scheduler(app):
    await asyncio.sleep(15)
    logging.info("Scheduler: started — checking every wake cycle")
    while True:
        try:
            now = datetime.now(IST)
            if not is_market_hours():
                await asyncio.sleep(60)
                continue
            logging.info(f"Scheduler: market open at {now.strftime('%H:%M')}, generating signal")
            s = await asyncio.to_thread(generate_signal)
            if s:
                f = s.get("filters", {})
                all_ok = all([
                    f.get("obv_ok", True),
                    f.get("trend_ok", True),
                    f.get("rsi_ok", True),
                    f.get("vol_spike_ok", True),
                    f.get("h1_ok", True),
                ])
                if all_ok and s["conf"] >= CONF_REQ and s["in_window"]:
                    # Check risk blocks
                    risk_b = s.get("risk_blocks", [])
                    if risk_b:
                        for rb in risk_b:
                            risk_mgr.log_blocked(rb)
                        logging.info(f"Scheduler: risk blocked: {risk_b}")
                    else:
                        logging.info(f"Scheduler: SENDING {s['signal']} @ {s['entry']} conf={s['conf']:.0f} pos={s.get('position_pct',100)}%")
                        msg = format_signal(s)
                        try:
                            await app.bot.send_message(chat_id=config.TELEGRAM_CHAT_ID, text=msg, parse_mode="Markdown")
                            logging.info("Scheduler: message sent via bot OK")
                        except Exception:
                            try:
                                requests.post(
                                    f"https://api.telegram.org/bot{config.TELEGRAM_BOT_TOKEN}/sendMessage",
                                    json={"chat_id": config.TELEGRAM_CHAT_ID, "text": msg, "parse_mode": "Markdown"},
                                    timeout=10,
                                )
                                logging.info("Scheduler: message sent via requests OK")
                            except Exception as se:
                                logging.error(f"Scheduler: send failed: {se}")
                else:
                    risk_str = f" risk={s.get('risk_blocks',[])}" if s.get('risk_blocks') else ""
                    logging.info(f"Scheduler: blocked (conf={s['conf']:.0f} filters={all_ok} window={s['in_window']}{risk_str})")
            else:
                logging.warning("Scheduler: generate_signal returned None")
            # EOD force-close for pending trades if past 14:30
            now_ist = datetime.now(IST)
            if now_ist.hour >= 15 or (now_ist.hour == 14 and now_ist.minute >= 30):
                pending_list = [t for t in _load_journal_data().get("trades", []) if t["status"] == "pending"]
                if pending_list:
                    try:
                        import yfinance as yf
                        df_eod = yf.download("^NSEI", period="1d", interval="5m", progress=False)
                        if not df_eod.empty:
                            ck = df_eod["Close"].iloc[-1]
                            eod_close = float(ck.iloc[0] if hasattr(ck, "iloc") else ck)
                            hi = float((df_eod["High"].max().iloc[0] if hasattr(df_eod["High"].max(), 'iloc') else df_eod["High"].max()))
                            lo = float((df_eod["Low"].min().iloc[0] if hasattr(df_eod["Low"].min(), 'iloc') else df_eod["Low"].min()))
                            resolved = check_pending_trades(hi, lo, close_price=eod_close)
                            if resolved:
                                logging.info(f"Scheduler: EOD closed trades {resolved} @ {eod_close:.2f}")
                                risk_mgr.update_pnl()
                    except Exception as ex:
                        logging.error(f"Scheduler: EOD close failed: {ex}")
            # Sleep until next 30-min mark
            now = datetime.now(IST)
            if now.minute < 30:
                next_mark = now.replace(minute=30, second=0, microsecond=0)
            else:
                next_mark = now.replace(minute=0, second=0, microsecond=0) + timedelta(hours=1)
            sleep_sec = max(1, (next_mark - now).total_seconds())
            logging.info(f"Scheduler: sleeping {sleep_sec:.0f}s until {next_mark.strftime('%H:%M')}")
            await asyncio.sleep(sleep_sec)
        except Exception as e:
            logging.error(f"Scheduler error: {e}", exc_info=True)
            await asyncio.sleep(30)

async def main():
    if hybrid is None:
        print("Model not found. Run python train.py first.")
        return
    # Retry Angel login with backoff
    for attempt in range(5):
        try:
            angel.login()
            break
        except Exception as e:
            if attempt < 4:
                logging.warning(f"Angel login attempt {attempt+1} failed: {e}, retrying in {2**attempt}s")
                await asyncio.sleep(2 ** attempt)
            else:
                logging.error(f"Angel login failed after 5 attempts: {e}")

    req_kwargs = {"connect_timeout": 20, "read_timeout": 20}
    if config.TELEGRAM_PROXY:
        req_kwargs["proxy_url"] = config.TELEGRAM_PROXY
    request = HTTPXRequest(**req_kwargs)
    app = Application.builder().token(config.TELEGRAM_BOT_TOKEN).request(request).build()

    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("next", next_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CommandHandler("report", report_cmd))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text))

    # Start scheduler regardless of Telegram connectivity
    asyncio.create_task(scheduler(app))

    # Retry Telegram initialization with backoff
    for attempt in range(10):
        try:
            await app.initialize()
            await app.start()
            await app.updater.start_polling(drop_pending_updates=True)
            print("Bot started! Auto signal every 30 min. Type any message for instant signal.")
            await asyncio.Event().wait()
            return
        except Exception as e:
            wait = min(30, 2 ** attempt)
            logging.warning(f"Telegram init attempt {attempt+1} failed: {e}, retrying in {wait}s")
            await asyncio.sleep(wait)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        print("Stopped")
    finally:
        try:
            if os.path.exists(_PID_FILE):
                os.remove(_PID_FILE)
        except Exception:
            pass
