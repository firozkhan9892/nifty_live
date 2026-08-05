import asyncio
import json
import os
import csv
import logging
import socket
from functools import partial
from datetime import datetime, timezone, timedelta

from telegram import Update
from telegram.ext import Application, CommandHandler, ContextTypes
from telegram.request import HTTPXRequest
from config import Config

# Override DNS for api.telegram.org (some hosting providers cannot resolve it)
_orig_getaddrinfo = socket.getaddrinfo
def _patched_getaddrinfo(host, port, family=0, type=0, proto=0, flags=0):
    if host == "api.telegram.org":
        return _orig_getaddrinfo("149.154.166.110", port, family, type, proto, flags)
    return _orig_getaddrinfo(host, port, family, type, proto, flags)
socket.getaddrinfo = _patched_getaddrinfo

from angel import AngelClient
from features import compute_features, features_to_array
from signals import compute_indicator_signals, compute_bias_score, combine_ml_and_indicators
from model import load_model, predict_next, save_model, HybridModel
from deep_model import load_lstm
from options_data import compute_options_bias
from regime import detect_regime, regime_to_strategy
from multitf import get_multi_tf_alignment
from signals import combine_with_regime_and_tf, hybrid_ml_first
from event_filter import get_upcoming_events, apply_event_filter
try:
    from whatsapp_web import send_signal as wa_send, init_driver as wa_init, close as wa_close
except ImportError:
    wa_send = wa_init = wa_close = None

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

IST = timezone(timedelta(hours=5, minutes=30))

config = Config()
angel = AngelClient(config)
model = None
hybrid_model = None
use_whatsapp = bool(config.WA_TO)

def is_market_hours():
    now = datetime.now(IST)
    if now.weekday() >= 5:
        return False
    minutes = now.hour * 60 + now.minute
    return 555 <= minutes <= 931

def get_trade_grade(score):
    if score >= 95:
        return "\u2b50", "Elite", "100%"
    elif score >= 90:
        return "\U0001f7e2", "A+", "100%"
    elif score >= 85:
        return "\U0001f7e2", "A", "75%"
    elif score >= 75:
        return "\U0001f7e1", "B", "50%"
    elif score >= 65:
        return "\U0001f7e0", "C", "25%"
    else:
        return "\U0001f534", "D", "No Trade"

def _compute_rating(final_dir, final_conf, ml_conf, bias, options_bias, regime_info, regime_details, tf_info, feat):
    scores = {}
    reasons = []

    # 1. ML Confidence (30 pts)
    ml_score = min(ml_conf, 100) * 0.30
    scores["ML Confidence"] = ml_score
    if ml_conf >= 85:
        reasons.append("✅ ML Strong")
    elif ml_conf >= 70:
        reasons.append("✅ ML Decent")
    else:
        reasons.append("⚠️ ML Weak")

    # 2. Trend Alignment (20 pts)
    trend_score = 0
    tf_align = tf_info.get("alignment", "neutral") if tf_info else "neutral"
    tf_str = tf_info.get("strength", 0) if tf_info else 0
    ml_dir_str = "up" if final_dir == 1 else "down"
    reg_trend = regime_info if regime_info else "sideways"
    if reg_trend == "trending_up" or reg_trend == "trending":
        trend_score += 10
        reasons.append("✅ Trend Confirmed")
    elif reg_trend == "sideways":
        trend_score += 3
        reasons.append("⚠️ Sideways Market")
    elif reg_trend == "volatile":
        trend_score += 5
        reasons.append("⚠️ Volatile")
    else:
        trend_score += 5
        reasons.append("✅ Trend Detected")
    if ml_dir_str == tf_align or (ml_dir_str == "up" and tf_align == "bullish") or (ml_dir_str == "down" and tf_align == "bearish"):
        trend_score += 10
    elif tf_align in ("mixed", "neutral"):
        trend_score += 5
        reasons.append("⚠️ Mixed TF Signals")
    else:
        trend_score += 2
        reasons.append("⚠️ TF Conflict")
    scores["Trend"] = trend_score

    # 3. Volume Confirmation (15 pts)
    vol_ratio = feat.get("vol_sma20_ratio", 1)
    vol_spike = feat.get("vol_spike", 0)
    vol_score = 0
    if vol_spike:
        vol_score += 10
        reasons.append("✅ Volume Above Average")
    elif vol_ratio >= 1.2:
        vol_score += 7
        reasons.append("✅ Volume Above Average")
    elif vol_ratio >= 0.8:
        vol_score += 4
        reasons.append("✅ Volume Normal")
    else:
        vol_score += 1
        reasons.append("⚠️ Low Volume")
    obv_trend = feat.get("obv_trend", 0)
    if (final_dir == 1 and obv_trend > 0) or (final_dir == 0 and obv_trend < 0):
        vol_score += 5
        reasons.append("✅ OBV Confirms")
    elif obv_trend != 0:
        vol_score += 2
    scores["Volume"] = min(vol_score, 15)

    # 4. Options Bias (15 pts)
    obs = options_bias if options_bias else 0
    opt_score = abs(obs) * 50
    if obs > 0.05 and final_dir == 1:
        reasons.append("✅ Options Bullish")
        opt_score = max(opt_score, 10)
    elif obs < -0.05 and final_dir == 0:
        reasons.append("✅ Options Bearish")
        opt_score = max(opt_score, 10)
    elif abs(obs) <= 0.05:
        reasons.append("⚪ Options Neutral")
        opt_score = 5
    else:
        reasons.append("⚠️ Options Conflict")
        opt_score = 2
    scores["Options"] = min(opt_score, 15)

    # 5. Regime Quality (10 pts)
    reg_score = 0
    if reg_trend in ("trending_up", "trending"):
        reg_score = 10
    elif reg_trend == "trending_down":
        reg_score = 7
    elif reg_trend == "sideways":
        reg_score = 3
        if reasons and reasons[-1] == "":
            pass
    elif reg_trend == "volatile":
        reg_score = 4
    else:
        reg_score = 5
    scores["Regime"] = reg_score

    # 6. Technical Quality (10 pts)
    tech_score = 0
    ema_bullish = feat.get("ema_bullish", 0)
    macd_bullish = feat.get("macd_bullish", 0)
    rsi = feat.get("rsi_14", 50)
    if (final_dir == 1 and ema_bullish) or (final_dir == 0 and not ema_bullish):
        tech_score += 3
    if (final_dir == 1 and macd_bullish) or (final_dir == 0 and not macd_bullish):
        tech_score += 3
    if (final_dir == 1 and 40 <= rsi <= 60) or (final_dir == 0 and 40 <= rsi <= 60):
        tech_score += 2
    elif (final_dir == 1 and rsi > 60) or (final_dir == 0 and rsi < 40):
        tech_score += 1
    bb_pct = feat.get("bb_pct", 0.5)
    if 0.2 <= bb_pct <= 0.8:
        tech_score += 2
    scores["Technical"] = min(tech_score, 10)

    total = sum(scores.values())
    total = min(max(total, 0), 100)

    rating = "D"
    if total >= 90:
        rating = "A+"
    elif total >= 85:
        rating = "A"
    elif total >= 75:
        rating = "B"
    elif total >= 65:
        rating = "C"

    rating_emoji = {"A+": "\U0001f7e2", "A": "\U0001f7e2", "B": "\U0001f7e1", "C": "\U0001f7e0", "D": "\U0001f534"}
    emoji = rating_emoji.get(rating, "\u26ab")

    unique_reasons = []
    seen = set()
    for r in reasons:
        if r not in seen:
            unique_reasons.append(r)
            seen.add(r)

    return total, rating, emoji, unique_reasons

def _compute_adx(df, period=14):
    try:
        import numpy as _np
        import pandas as _pd
        high, low, close = df["high"], df["low"], df["close"]
        tr = _pd.concat([high - low, (high - close.shift()).abs(), (low - close.shift()).abs()], axis=1).max(axis=1)
        atr = tr.rolling(period).mean()
        plus_dm = high.diff().clip(lower=0)
        minus_dm = low.diff().clip(upper=0).abs()
        plus_di = 100 * (plus_dm.ewm(alpha=1/period).mean() / atr.replace(0, _np.nan))
        minus_di = 100 * (minus_dm.ewm(alpha=1/period).mean() / atr.replace(0, _np.nan))
        dx = 100 * (plus_di - minus_di).abs() / (plus_di + minus_di).replace(0, _np.nan)
        adx = dx.rolling(period).mean()
        return float(adx.iloc[-1]) if adx is not None and len(adx) and not _np.isnan(adx.iloc[-1]) else 0.0
    except Exception:
        return 0.0

def _vol_status(result):
    try:
        ratio = result.get("vol_ratio", 1)
        spike = result.get("vol_spike", 0)
        if spike or ratio >= 1.5:
            return "H"
        if ratio >= 1.0:
            return "M"
        return "L"
    except Exception:
        return "M"

def _h1_label(tf_info):
    try:
        align = tf_info.get("alignment", "neutral")
        if align == "bullish":
            return "Bullish"
        if align == "bearish":
            return "Bearish"
        return "Neutral"
    except Exception:
        return "Neutral"

def generate_signal():
    global model, hybrid_model
    if hybrid_model is None:
        xgb = load_model(config.MODEL_PATH)
        lstm = load_lstm(config.LSTM_MODEL_PATH)
        if xgb is None:
            return None
        hybrid_model = HybridModel(xgb_model=xgb, lstm_model=lstm, xgb_weight=config.XGB_WEIGHT)
        model = xgb
    try:
        df = angel.get_nifty_candles(config.HISTORICAL_CANDLES)
        if df is None or len(df) < 55:
            import yfinance as yf
            import pandas as pd
            yf_df = yf.download(config.NIFTY_YAHOO, period="15d", interval="15m", progress=False)
            if yf_df.empty:
                return None
            yf_df.columns = ["_".join(col).strip() if isinstance(col, tuple) else col for col in yf_df.columns]
            yf_df = yf_df.reset_index()
            yf_df = yf_df.rename(columns={"Datetime": "timestamp",
                f"Open_{config.NIFTY_YAHOO}": "open", f"High_{config.NIFTY_YAHOO}": "high",
                f"Low_{config.NIFTY_YAHOO}": "low", f"Close_{config.NIFTY_YAHOO}": "close",
                f"Volume_{config.NIFTY_YAHOO}": "volume"})
            yf_df["timestamp"] = pd.to_datetime(yf_df["timestamp"])
            df = yf_df.dropna().reset_index(drop=True)
        if df is None or len(df) < 55:
            return None

        feat = compute_features(df)
        arr = features_to_array(feat)
        ml_dir, ml_conf = hybrid_model.predict(df, arr)
        ind = compute_indicator_signals(df)
        bias = compute_bias_score(ind)
        ltp = angel.get_ltp() if angel.logged_in else None
        if ltp is None and df is not None:
            ltp = round(float(df["close"].iloc[-1]), 2)
        options_bias = compute_options_bias(ltp)
        regime_info, dir_score, regime_details = detect_regime(df)
        tf_info = get_multi_tf_alignment()
        final_dir, final_conf, source = hybrid_ml_first(
            ml_dir, ml_conf, bias, options_bias, regime_details, tf_info
        )
        if final_dir == 2:
            final_dir = ml_dir
            final_conf = ml_conf

        atr_ratio = feat.get("atr_ratio", 0.004)
        sl_mult = 1.5 if regime_info in ("trending",) else 2.0
        tp_mult = 3.0 if regime_info in ("trending",) else 2.5
        sl_pct = max(atr_ratio * sl_mult, 0.003)
        tp_pct = max(atr_ratio * tp_mult, 0.005)
        entry = ltp
        if final_dir == 1:
            sl = round(entry * (1 - sl_pct), 2)
            target = round(entry * (1 + tp_pct), 2)
        else:
            sl = round(entry * (1 + sl_pct), 2)
            target = round(entry * (1 - tp_pct), 2)

        now = datetime.now(IST)
        labels = {0: ("DOWN", "\u2b07", "\U0001f534"), 1: ("UP", "\U0001f53c", "\U0001f7e2")}
        dl, arrw, emj = labels.get(final_dir, ("NEUTRAL", "\u27a1\ufe0f", "\u26aa"))

        now_ist = now
        trade_start = now_ist.replace(hour=9, minute=45, second=0, microsecond=0)
        trade_end = now_ist.replace(hour=14, minute=30, second=0, microsecond=0)
        in_window = trade_start <= now_ist <= trade_end

        decision = _smart_decision(final_conf, in_window)

        events = get_upcoming_events(now, lookahead_days=3)
        adj_conf, event_reasons = apply_event_filter(final_conf, events)
        if adj_conf < final_conf:
            final_conf = adj_conf
            decision = _smart_decision(final_conf, in_window)

        rr = round(abs(target - entry) / abs(sl - entry), 2) if abs(sl - entry) > 0 else 0
        grade_emoji, grade_label, position_size = get_trade_grade(final_conf)

        rating_score, rating_label, rating_emoji, reasons = _compute_rating(
            final_dir, final_conf, ml_conf, bias, options_bias,
            regime_info, regime_details, tf_info, feat
        )
        adx_val = _compute_adx(df)
        result = {
            "direction": dl, "direction_code": final_dir,
            "confidence": round(final_conf, 1), "ltp": ltp,
            "entry": entry, "sl": sl, "target": target,
            "rr": rr,
            "grade_emoji": grade_emoji, "grade_label": grade_label, "position_size": position_size,
            "potential_dir": f"Potential {dl}" if decision in ("WATCH", "SKIP") else dl,
            "ml_direction": "UP" if ml_dir else "DOWN",
            "ml_confidence": round(ml_conf, 1), "bias_score": round(bias, 3),
            "options_bias": round(options_bias, 3),
            "time": now.strftime("%I:%M %p"), "arrow": arrw, "emoji": emj,
            "decision": decision,
            "rating_score": round(rating_score, 1),
            "rating_label": rating_label,
            "rating_emoji": rating_emoji,
            "reasons": reasons + event_reasons,
            "events": events,
            "adx": round(adx_val, 1),
            "vol_ratio": feat.get("vol_sma20_ratio", 1),
            "vol_spike": int(feat.get("vol_spike", 0)),
            "h1_alignment": tf_info.get("alignment", "neutral") if tf_info else "neutral",
        }
        _save_prediction(result)
        logger.info(f"Signal: {dl} ({final_conf:.1f}%) | SL: {sl} Target: {target}")
        return result
    except Exception as e:
        logger.error(f"Signal: {e}")
        return None

def _save_prediction(result):
    path = config.ACCURACY_DB
    stats = {"total": 0, "correct": 0, "history": []}
    if os.path.exists(path):
        with open(path) as f:
            stats = json.load(f)
    stats["history"].append({"time": result["time"], "direction": result["direction"],
        "confidence": result["confidence"], "ltp": result["ltp"], "result": "waiting"})
    if len(stats["history"]) > 500:
        stats["history"] = stats["history"][-500:]
    stats["total"] = len(stats["history"])
    stats["correct"] = sum(1 for h in stats["history"] if h.get("result") == "correct")
    with open(path, "w") as f:
        json.dump(stats, f, indent=2)

def _load_stats():
    path = config.ACCURACY_DB
    if os.path.exists(path):
        with open(path) as f:
            return json.load(f)
    return {"total": 0, "correct": 0, "history": []}

def _journal_stats():
    try:
        from journal import _load as _load_journal
        data = _load_journal()
    except Exception as e:
        logger.debug(f"Journal stats load: {e}")
        return None
    trades = data.get("trades", [])
    executed = [t for t in trades if t.get("status") in ("correct", "wrong")]
    if not executed:
        return {"total": len(trades), "executed": 0, "wins": 0, "losses": 0,
                "win_rate": 0.0, "pnl": 0.0, "last30_wr": 0.0, "avg_conf_win": 0.0, "avg_conf_loss": 0.0}
    wins = [t for t in executed if t["status"] == "correct"]
    losses = [t for t in executed if t["status"] == "wrong"]
    pnl = sum(t.get("pnl_pct") or 0 for t in executed)
    last30 = executed[-30:]
    l30_wins = sum(1 for t in last30 if t["status"] == "correct")
    def avg_conf(ts):
        cs = [t.get("confidence") or 0 for t in ts]
        return round(sum(cs) / len(cs), 1) if cs else 0.0
    return {
        "total": len(trades),
        "executed": len(executed),
        "wins": len(wins),
        "losses": len(losses),
        "win_rate": len(wins) / len(executed) * 100 if executed else 0.0,
        "pnl": round(pnl, 2),
        "last30_wr": sum(1 for t in last30 if t["status"] == "correct") / len(last30) * 100 if last30 else 0.0,
        "avg_conf_win": avg_conf(wins),
        "avg_conf_loss": avg_conf(losses),
    }

def _bucket_of(conf):
    return min(int(conf) // 5 * 5, 100)

def _wilson_lb(wins, n, z=1.96):
    if n == 0:
        return 0.0
    p = wins / n
    denom = 1 + z * z / n
    centre = p + z * z / (2 * n)
    half = z * ((p * (1 - p) / n + z * z / (4 * n * n)) ** 0.5)
    return (centre - half) / denom

def _journal_bucket_rates():
    try:
        from journal import _load as _load_journal
        trades = _load_journal().get("trades", [])
    except Exception as e:
        logger.debug(f"Bucket rates load: {e}")
        return {}
    rates = {}
    for t in trades:
        if t.get("status") not in ("correct", "wrong"):
            continue
        b = _bucket_of(t.get("confidence") or 0)
        rates.setdefault(b, [0, 0])
        rates[b][0 if t["status"] == "correct" else 1] += 1
    return rates

def _good_buckets():
    """Buckets where historical win-rate (Wilson lower bound) clears the edge."""
    rates = _journal_bucket_rates()
    good = {}
    for b, (w, l) in rates.items():
        n = w + l
        if n >= config.SMART_MIN_N and b >= config.SMART_CONF_FLOOR:
            lb = _wilson_lb(w, n)
            if lb >= config.SMART_EDGE:
                good[b] = round(lb, 3)
    return good

def _smart_min_display():
    good = _good_buckets()
    if not good:
        return config.BASE_TRADE_CONF
    return min(good.keys())

def _smart_decision(final_conf, in_window):
    """Data-driven TRADE/WATCH/SKIP. Falls back to flat gates only when no
    statistically-usable bucket history exists yet."""
    if not in_window:
        return "SKIP"
    if not config.SMART_TRADE_ENABLED:
        if final_conf >= config.BASE_TRADE_CONF:
            return "TRADE"
        return "WATCH" if final_conf >= config.BASE_WATCH_CONF else "SKIP"
    rates = _journal_bucket_rates()
    good = _good_buckets()
    b = _bucket_of(final_conf)
    if not rates:
        if final_conf >= config.BASE_TRADE_CONF:
            return "TRADE"
        return "WATCH" if final_conf >= config.BASE_WATCH_CONF else "SKIP"
    max_studied = max(rates.keys())
    if b < config.SMART_CONF_FLOOR:
        return "SKIP"
    if b in good:
        return "TRADE"
    if b <= max_studied or good:
        return "WATCH"
    return "WATCH"

async def start_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "\U0001f916 *Nifty Signal Bot*\n\n"
        "\U0001f4c1 Har 15 min Nifty ka agla 30 min direction predict karta hoon\n\n"
        "*Commands:*\n"
        "/start       \u25b6\ufe0f Start trading\n"
        "/next        \u25b6\ufe0f Latest market analysis\n"
        "/status      \u25b6\ufe0f System status\n"
        "/last        \u25b6\ufe0f Last 10 trades\n"
        "/accuracy    \u25b6\ufe0f Performance\n"
        "/report      \u25b6\ufe0f daily/weekly/monthly/all\n"
        "/help        \u25b6\ufe0f Show this help\n\n"
        "*Version:* 2.0.0"
    )

async def help_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "\U0001f916 *Nifty Signal Bot Commands*\n\n"
        "/start       \u25b6\ufe0f Start trading\n"
        "/next        \u25b6\ufe0f Latest market analysis\n"
        "/status      \u25b6\ufe0f System status\n"
        "/last        \u25b6\ufe0f Last 10 signals\n"
        "/accuracy    \u25b6\ufe0f Performance\n"
        "/report      \u25b6\ufe0f daily/weekly/monthly/all\n"
        "/help        \u25b6\ufe0f Show this help\n\n"
        "*Version:* 2.0.0"
    )

async def next_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text("Generating signal...")
    result = await asyncio.to_thread(generate_signal)
    if result:
        signal = "BUY" if result["direction"] == "UP" else "SELL"
        msg = _format_quality_msg(result, signal)
        try:
            await update.message.reply_text(msg, parse_mode="Markdown")
        except:
            if use_whatsapp:
                await asyncio.to_thread(wa_send, config, msg)
    else:
        await update.message.reply_text("Signal generate nahi ho paaya")

async def accuracy_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    s = _journal_stats()
    if s is None or s["executed"] == 0:
        await update.message.reply_text("Abhi tak koi record nahi")
        return
    txt = (
        f"\U0001f4ca *Accuracy*  (\U0001f4ce from trade journal)\n\n"
        f"All-Time: {s['total']} signals | {s['wins']} wins / {s['losses']} losses\n"
        f"Win Rate: {s['win_rate']:.1f}%\n"
        f"Net P&L: {s['pnl']:+.2f}%\n"
        f"Last 30: {s['last30_wr']:.1f}%\n\n"
        f"Avg conf \u2014 wins: {s['avg_conf_win']:.1f}% | losses: {s['avg_conf_loss']:.1f}%"
    )
    await update.message.reply_text(txt, parse_mode="Markdown")

async def last_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    try:
        from journal import _load as _load_journal
        trades = _load_journal().get("trades", [])
    except Exception as e:
        logger.debug(f"Last trades load: {e}")
        trades = []
    if not trades:
        await update.message.reply_text("Koi trade nahi")
        return
    lines = []
    for t in trades[-10:]:
        pnl = t.get("pnl_pct")
        icon = "\U0001f7e2" if t.get("status") == "correct" else ("\U0001f534" if t.get("status") == "wrong" else "\u26aa")
        pnl_txt = f"{pnl:+.2f}%" if pnl is not None else ""
        entry = f"{t.get('entry'):,.2f}"
        lines.append(f"{icon} {t.get('time','')} {t.get('direction','')} @ {entry} {pnl_txt}")
    await update.message.reply_text("\U0001f9fe *Last 10 Trades*\n" + "\n".join(lines), parse_mode="Markdown")

async def status_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    m = "Loaded" if model else "Not loaded"
    now = datetime.now(IST)
    market = "Open" if is_market_hours() else "Closed"
    await update.message.reply_text(f"Model: {m}\nMarket: {market}\nTime: {now.strftime('%I:%M %p')} IST")

async def report_cmd(update: Update, context: ContextTypes.DEFAULT_TYPE):
    raw = (context.args[0] if context.args else "daily").lower()
    period = "daily" if raw.startswith("d") else ("weekly" if raw.startswith("w") else ("monthly" if raw.startswith("m") else ("all" if raw.startswith("a") else "daily")))
    try:
        from journal import daily_report, weekly_report, monthly_report, all_time_report
        r = {"daily": daily_report, "weekly": weekly_report, "monthly": monthly_report, "all": all_time_report}[period]()
    except Exception as e:
        logger.debug(f"Report: {e}")
        r = None
    if r is None:
        await update.message.reply_text(f"{period.title()} me koi trade nahi")
        return
    wr = r["wins"] / r["executed"] * 100 if r["executed"] > 0 else 0
    label = {"daily": "Daily", "weekly": "Weekly", "monthly": "Monthly", "all": "All-Time"}[period]
    txt = (
        f"\U0001f4c5 *{label} Report*\n\n"
        f"Signals: {r['signals']}\n"
        f"Executed: {r['executed']} ({r['wins']}W / {r['losses']}L)\n"
        f"Win Rate: {wr:.1f}%\n"
        f"P&L: {r['pnl']:+.2f}%"
    )
    await update.message.reply_text(txt, parse_mode="Markdown")

async def send_signal_msg(app, text):
    if config.EMERGENCY_KILL:
        logger.info(f"EMERGENCY_KILL active — message blocked: {text.split(chr(10))[0]}")
        return
    if use_whatsapp:
        await asyncio.to_thread(wa_send, config, text)
    elif app is not None:
        try:
            await app.bot.send_message(chat_id=config.TELEGRAM_CHAT_ID, text=text)
        except Exception as e:
            logger.warning(f"Telegram send failed: {e}")

_last_state = None
_trade_closed_flag = False
_SAFETY_LOCK_PATH = os.path.join(os.path.dirname(__file__), "safety_lock.json")
_JOURNAL_CSV = os.path.join(os.path.dirname(__file__), "trade_journal.csv")
_summary_sent_today = False

def _init_journal_csv():
    if not os.path.exists(_JOURNAL_CSV):
        with open(_JOURNAL_CSV, "w", newline="") as f:
            w = csv.writer(f)
            w.writerow(["date", "time", "signal", "entry", "sl", "target", "confidence", "result", "pnl", "reason"])

def _append_journal(row):
    _init_journal_csv()
    with open(_JOURNAL_CSV, "a", newline="") as f:
        w = csv.writer(f)
        w.writerow([
            row.get("date", ""), row.get("time", ""),
            row.get("signal", ""), row.get("entry", ""),
            row.get("sl", ""), row.get("target", ""),
            row.get("confidence", ""), row.get("result", ""),
            row.get("pnl", ""), row.get("reason", ""),
        ])

def _load_safety_lock():
    if os.path.exists(_SAFETY_LOCK_PATH):
        try:
            return json.load(open(_SAFETY_LOCK_PATH))
        except Exception:
            pass
    return {"date": "", "trade_count": 0, "locked": False, "lock_reason": ""}

def _save_safety_lock(data):
    with open(_SAFETY_LOCK_PATH, "w") as f:
        json.dump(data, f, indent=2)

def _check_safety_lock():
    lock = _load_safety_lock()
    today = datetime.now(IST).strftime("%Y-%m-%d")
    if lock.get("date") != today:
        lock = {"date": today, "trade_count": 0, "locked": False, "lock_reason": ""}
        _save_safety_lock(lock)
    return lock

def _increment_trade_count():
    lock = _load_safety_lock()
    today = datetime.now(IST).strftime("%Y-%m-%d")
    if lock.get("date") != today:
        lock = {"date": today, "trade_count": 0, "locked": False, "lock_reason": ""}
    lock["trade_count"] += 1
    _save_safety_lock(lock)
    return lock["trade_count"]

def _apply_daily_pnl_lock():
    lock = _load_safety_lock()
    today = datetime.now(IST).strftime("%Y-%m-%d")
    if lock.get("date") != today:
        lock = {"date": today, "trade_count": 0, "locked": False, "lock_reason": ""}
    try:
        from papertrade import PaperTrader
        pt = PaperTrader()
        s = pt.daily_summary()
        day_pnl = s.get("day_pnl", 0)
        if day_pnl <= config.DAILY_LOSS_LIMIT and not lock.get("locked"):
            lock["locked"] = True
            lock["lock_reason"] = f"Daily loss limit hit ({day_pnl:+.2f}% <= {config.DAILY_LOSS_LIMIT:+.2f}%)"
            logger.warning(lock["lock_reason"])
            _save_safety_lock(lock)
        elif day_pnl >= config.DAILY_PROFIT_TARGET and not lock.get("locked"):
            lock["locked"] = True
            lock["lock_reason"] = f"Daily profit target hit ({day_pnl:+.2f}% >= {config.DAILY_PROFIT_TARGET:+.2f}%)"
            logger.warning(lock["lock_reason"])
            _save_safety_lock(lock)
    except Exception as e:
        logger.debug(f"P&L lock check: {e}")

def _daily_summary_text():
    try:
        from papertrade import PaperTrader
        pt = PaperTrader()
        s = pt.daily_summary()
        today = s.get("day", "")
        trades = s.get("closed_today", 0)
        wins = s.get("wins", 0)
        losses = s.get("losses", 0)
        pnl = s.get("day_pnl", 0)
        best = worst = None
        for t in pt.positions.get("closed", []):
            if t.get("open_date") == today:
                p = t.get("pnl_pct", 0)
                if best is None or p > best: best = p
                if worst is None or p < worst: worst = p
        lines = [
            f"\U0001f4c5 *Daily Summary — {today}*",
            f"",
            f"Trades: {trades}",
            f"Wins: {wins} | Losses: {losses}",
            f"Net P&L: {pnl:+.2f}%",
            f"Best Trade: {best:+.2f}%" if best is not None else "Best Trade: N/A",
            f"Worst Trade: {worst:+.2f}%" if worst is not None else "Worst Trade: N/A",
        ]
        return "\n".join(lines)
    except Exception as e:
        logger.debug(f"Daily summary: {e}")
        return None

def _state_hash(r):
    bracket = round(r["confidence"] / 5) * 5
    return f"{r['decision']}|{r['direction']}|{bracket}|{r.get('entry',0):.1f}|{r.get('sl',0):.1f}|{r.get('target',0):.1f}"

def _fmt_num(x):
    try:
        return f"{float(x):,.2f}"
    except Exception:
        return str(x)

def _format_quality_msg(result, signal=None):
    decision = result.get("decision", "SKIP")
    signal = signal or ("BUY" if result.get("direction_code") == 1 else "SELL")
    conf = result.get("confidence", 0)
    if decision == "TRADE":
        min_conf = _smart_min_display() if config.SMART_TRADE_ENABLED else config.BASE_TRADE_CONF
    else:
        min_conf = config.BASE_WATCH_CONF
    decision_label = {"TRADE": "TRADE (Live)", "WATCH": "WATCH (Paper)"}.get(decision, "NO TRADE (Paper)")
    adx = result.get("adx", 0)
    vol = _vol_status(result)
    h1 = _h1_label({"alignment": result.get("h1_alignment", "neutral")})
    entry = result.get("entry") or result.get("ltp")
    sl = result.get("sl")
    target = result.get("target")
    reasons = result.get("reasons") or []
    if decision == "TRADE":
        reason = "Signal quality above threshold. Execute."
    elif decision == "WATCH":
        reason = "Waiting for confirmation."
    else:
        reason = "Confidence below minimum threshold."
    if reasons:
        reason = "; ".join(str(r) for r in reasons[:2])
    lines = [
        "\U0001f6a8 *Nifty Signal Quality*",
        "",
        f"Signal: {signal} @ {_fmt_num(entry)}",
        "",
        f"Confidence: {conf:.0f}% (Min {min_conf}%)",
        f"Decision: {decision_label}",
        "",
        f"SL: {_fmt_num(sl)}",
        f"Target: {_fmt_num(target)}",
        "",
        f"ADX: {adx} | Vol: {vol} | 1H: {h1}",
        "",
        f"Reason: {reason}",
    ]
    return "\n".join(lines)

async def scheduler(app):
    await asyncio.sleep(15)
    global _last_state, _trade_closed_flag, _summary_sent_today
    while True:
        try:
            if not is_market_hours():
                if not _summary_sent_today and datetime.now(IST).weekday() < 5:
                    now = datetime.now(IST)
                    if now.hour >= 15 or (now.hour == 14 and now.minute >= 45):
                        summary = _daily_summary_text()
                        if summary:
                            await send_signal_msg(app, summary)
                            logger.info("Daily summary sent")
                        _summary_sent_today = True
                await asyncio.sleep(120)
                if datetime.now(IST).hour < 9:
                    _summary_sent_today = False
                continue
            now = datetime.now(IST)
            minutes = now.hour * 60 + now.minute
            r = minutes % 15
            target = minutes - r + 14
            if target <= minutes:
                target += 15
            sleep_sec = (target - minutes) * 60 - now.second
            if sleep_sec > 300:
                sleep_sec = 30
            if sleep_sec > 0:
                await asyncio.sleep(sleep_sec)
            if not is_market_hours():
                continue

            today = datetime.now(IST).strftime("%Y-%m-%d")

            # --- Check pending trades for SL/Target hit ---
            try:
                from validation import validate_pending_trades
                resolved = validate_pending_trades()
                if resolved:
                    _trade_closed_flag = True
                    _apply_daily_pnl_lock()
                    for vr in resolved:
                        tag = vr.get("display", "TARGET HIT" if vr.get("status") == "correct" else "SL HIT")
                        emoji = "✅" if vr.get("status") == "correct" else "❌"
                        reason = vr.get("reason", "")
                        msg = (
                            f"{emoji} *Trade #{vr['id']} RESULT*\n"
                            f"Direction: {vr['direction']}\n"
                            f"Entry: {vr['entry']} \u2192 Exit: {vr['exit']}\n"
                            f"P&L: {vr.get('pnl', 0):+.2f}%\n"
                            f"Result: {tag}\n"
                            f"Reason: {reason}"
                        )
                        await send_signal_msg(app, msg)
                        _append_journal({
                            "date": today,
                            "time": datetime.now(IST).strftime("%H:%M"),
                            "signal": vr.get("direction", ""),
                            "entry": vr.get("entry", ""),
                            "sl": "", "target": "",
                            "confidence": "",
                            "result": tag,
                            "pnl": f"{vr.get('pnl', 0):+.2f}%",
                            "reason": reason,
                        })
            except Exception as e:
                logger.warning(f"Validation check: {e}")

            # --- Signal generation ---
            result = await asyncio.to_thread(generate_signal)
            if result and result["direction_code"] != 2:
                signal = "BUY" if result["direction"] == "UP" else "SELL"
                conf = result["confidence"]
                decision = result.get("decision", "SKIP")
                log_msg = f"Signal: {signal} | Conf: {conf:.1f}% | Decision: {decision} | LTP: {result['ltp']}"
                logger.info(log_msg)

                new_state = _state_hash(result)
                direction_changed = _last_state is not None and result["direction"] != _last_state.split("|")[1]
                state_changed = new_state != _last_state

                should_send = False
                if _last_state is None:
                    should_send = True
                elif direction_changed:
                    should_send = True
                elif _trade_closed_flag and decision == "TRADE":
                    should_send = True
                elif state_changed:
                    should_send = True

                # --- Daily safety lock check (only blocks TRADE) ---
                lock = _check_safety_lock()
                if should_send and decision == "TRADE":
                    if lock.get("locked"):
                        logger.info(f"Safety lock active: {lock.get('lock_reason')} — TRADE READY blocked")
                        should_send = False
                    elif lock.get("trade_count", 0) >= config.MAX_DAILY_TRADES:
                        logger.info(f"Max daily trades ({config.MAX_DAILY_TRADES}) reached — blocking TRADE READY")
                        lock["locked"] = True
                        lock["lock_reason"] = f"Max {config.MAX_DAILY_TRADES} trades/day reached"
                        _save_safety_lock(lock)
                        should_send = False

                if should_send:
                    if direction_changed and _last_state is not None:
                        old_dir = _last_state.split("|")[1]
                        change_msg = (
                            f"\U0001f500 *Signal Change Alert*\n"
                            f"{old_dir} \u2192 {signal}\n"
                            f"Confidence: {conf:.0f}%\n"
                            f"Nifty: {result['ltp']}\n"
                            f"Time: {result['time']} IST"
                        )
                        await send_signal_msg(app, change_msg)
                        logger.info(f"Signal changed: {old_dir} -> {signal}")

                    ge = result.get("grade_emoji", "")
                    gl = result.get("grade_label", "")
                    ps = result.get("position_size", "")

                    if decision == "TRADE":
                        _increment_trade_count()
                        _rr = result.get("rr", 0)
                        msg = _format_quality_msg(result, signal)
                        msg += f"\n\n\u2696\ufe0f RR: 1:{_rr} | Size: {ps}"
                        await send_signal_msg(app, msg)
                        lock = _check_safety_lock()
                        logger.info(f"Trade #{lock.get('trade_count', 0)}/{config.MAX_DAILY_TRADES} sent")
                        _append_journal({
                            "date": today,
                            "time": result.get("time", ""),
                            "signal": signal,
                            "entry": result.get("entry", ""),
                            "sl": result.get("sl", ""),
                            "target": result.get("target", ""),
                            "confidence": f"{conf:.0f}%",
                            "result": "TRADE READY",
                            "pnl": "", "reason": "",
                        })

                    elif decision == "WATCH":
                        msg = _format_quality_msg(result, signal)
                        await send_signal_msg(app, msg)

                    else:
                        msg = _format_quality_msg(result, signal)
                        await send_signal_msg(app, msg)

                    _last_state = new_state
                    _trade_closed_flag = False
                else:
                    logger.info(f"State unchanged — Telegram skipped (state: {new_state})")
        except Exception as e:
            logger.error(f"Scheduler: {e}")
            await asyncio.sleep(30)

def _run_health_server():
    """Start FastAPI health server on 0.0.0.0:PORT (deployment healthcheck)."""
    try:
        from fastapi import FastAPI
        import uvicorn
        health_app = FastAPI()

        @health_app.get("/")
        async def root():
            return {"status": "ok", "service": "nifty-predictor"}

        @health_app.get("/health")
        async def health():
            return {"status": "ok", "service": "nifty-predictor"}

        port = int(os.environ.get("PORT", "8080"))
        uvicorn.run(health_app, host="0.0.0.0", port=port, log_level="warning")
    except Exception as e:
        logger.warning(f"Health server failed to start: {e}")


async def main():
    global model
    logger.info("Starting Nifty Predictor Bot...")

    import threading
    threading.Thread(target=_run_health_server, daemon=True).start()

    model = load_model(config.MODEL_PATH)
    if model is None:
        logger.warning("Model not found - run python train.py")

    ok = angel.login()
    if not ok:
        logger.warning("Angel One failed - using yfinance")

    if use_whatsapp:
        logger.info("WhatsApp Web mode - opening Chrome...")
        try:
            await asyncio.to_thread(wa_init)
            logger.info("WhatsApp Web ready!")
        except Exception as e:
            logger.error(f"Chrome init failed: {e}")
            return
        asyncio.create_task(scheduler(None))
        logger.info("Bot started (WhatsApp mode)!")
        try:
            await asyncio.Event().wait()
        finally:
            wa_close()
        return

    req_kwargs = {"connect_timeout": 60, "read_timeout": 60}
    request = HTTPXRequest(**req_kwargs)
    app = Application.builder().token(config.TELEGRAM_BOT_TOKEN).request(request).build()
    app.add_handler(CommandHandler("start", start_cmd))
    app.add_handler(CommandHandler("help", help_cmd))
    app.add_handler(CommandHandler("next", next_cmd))
    app.add_handler(CommandHandler("accuracy", accuracy_cmd))
    app.add_handler(CommandHandler("last", last_cmd))
    app.add_handler(CommandHandler("status", status_cmd))
    app.add_handler(CommandHandler("report", report_cmd))

    asyncio.create_task(scheduler(app))

    while True:
        try:
            logger.info("Connecting to Telegram...")
            await app.initialize()
            await app.start()
            await app.updater.start_polling()
            logger.info("Bot connected and polling!")
            await asyncio.Event().wait()
        except Exception as e:
            logger.warning(f"Telegram unavailable: {e.__class__.__name__}")
            await asyncio.sleep(300)

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logger.info("Stopped")
    except Exception as e:
        logger.error(f"Fatal: {e}")
        import traceback
        traceback.print_exc()
