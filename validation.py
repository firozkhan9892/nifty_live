import json, os, logging
from datetime import datetime, timezone, timedelta
import pandas as pd
import yfinance as yf

logging.basicConfig(level=logging.ERROR)
IST = timezone(timedelta(hours=5, minutes=30))
JOURNAL_PATH = os.path.join(os.path.dirname(__file__), "trade_journal.json")

def _load():
    if os.path.exists(JOURNAL_PATH):
        try:
            with open(JOURNAL_PATH) as f:
                return json.load(f)
        except (json.JSONDecodeError, ValueError, OSError):
            pass
    return {"trades": []}

def _save(data):
    tmp = JOURNAL_PATH + ".tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2)
    import shutil
    shutil.move(tmp, JOURNAL_PATH)

def get_current_market_data():
    import multiprocessing.dummy as mp_dummy
    result_container = []
    def _fetch():
        try:
            df = yf.download("^NSEI", period="1d", interval="5m", progress=False)
            if df.empty:
                df = yf.download("^NSEI", period="5d", interval="15m", progress=False)
            result_container.append(df)
        except Exception:
            result_container.append(None)
    t = mp_dummy.Process(target=_fetch)
    t.start()
    t.join(timeout=15)
    if t.is_alive():
        t.kill()
        return None
    df = result_container[0] if result_container else None
    if df is None or df.empty:
        return None
    df.columns = ["_".join(c).strip() if isinstance(c, tuple) else c for c in df.columns]
    df = df.reset_index()
    rename_map = {}
    for c in df.columns:
        if "Datetime" in c or "timestamp" in c.lower():
            rename_map[c] = "timestamp"
        elif "open" in c.lower():
            rename_map[c] = "open"
        elif "high" in c.lower():
            rename_map[c] = "high"
        elif "low" in c.lower():
            rename_map[c] = "low"
        elif "close" in c.lower():
            rename_map[c] = "close"
        elif "volume" in c.lower():
            rename_map[c] = "volume"
    df = df.rename(columns=rename_map)
    return df

def analyze_trade_result(trade, current_df=None):
    """Analyze why a trade succeeded or failed. Returns dict with reasons."""
    entry_ts = trade.get("time", "")
    direction = trade.get("direction", "BUY")
    result = trade.get("status", "")
    entry_price = trade.get("entry", 0)
    exit_price = trade.get("exit_price", entry_price)
    if current_df is None or current_df.empty:
        current_df = get_current_market_data()
    reasons = {"success": [], "failure": [], "observations": []}

    if current_df is None or current_df.empty or len(current_df) < 20:
        return _default_reasons(result, direction, entry_price, exit_price)

    try:
        close = current_df["close"].squeeze() if hasattr(current_df["close"], "squeeze") else current_df["close"]
        if isinstance(close, pd.Series):
            close = close.astype(float)
        price_now = float(close.iloc[-1]) if hasattr(close, "iloc") else float(close[-1])
        vol_s = current_df["volume"].squeeze() if hasattr(current_df["volume"], "squeeze") else current_df["volume"]
        vol_arr = vol_s.astype(float).values if hasattr(vol_s, "values") else [float(vol_s)]
        vol_now = vol_arr[-1] if len(vol_arr) > 0 else 0
        vol_ma20 = pd.Series(vol_arr).rolling(20).mean().iloc[-1] if len(vol_arr) >= 20 else vol_now
    except (IndexError, AttributeError):
        return _default_reasons(result, direction, entry_price, exit_price)

    from features import compute_features
    try:
        feat = compute_features(current_df)
    except Exception:
        feat = {}

    trend_before = trade.get("short_trend", "NEUTRAL")
    regime_before = trade.get("regime", "unknown")
    tf_before = trade.get("tf_alignment", "neutral")
    news_before_score = trade.get("news_adj", 0) or 0

    if result == "correct":
        is_buy = direction == "BUY"
        price_moved_for = is_buy ^ (price_now < entry_price)
        reasons["success"].append("Price moved in expected direction")
        if regime_before in ("trending_up", "trending_down"):
            reasons["success"].append(f"Regime ({regime_before}) favored the move")
        if tf_before and tf_before in ("bullish", "bearish"):
            reasons["success"].append(f"Multi-TF ({tf_before}) confirmed direction")
        if news_before_score > 0:
            reasons["success"].append("Positive news supported the signal")
        vol_trend = vol_now > vol_ma20 * 0.8 if vol_ma20 > 0 else True
        if vol_trend:
            reasons["success"].append("Volume remained adequate")
        if abs(price_now - entry_price) / entry_price > 0.003:
            reasons["success"].append(f"Price traveled {abs(price_now - entry_price)/entry_price*100:.1f}% in favor")
        if not reasons["success"]:
            reasons["success"].append("Target reached — strong directional move")
    elif result == "wrong":
        is_buy = direction == "BUY"
        regime_after, _, _ = _get_current_regime(current_df)
        tf_after = _get_current_tf(current_df)
        reasons["failure"].append("Stop Loss triggered")

        if regime_before and regime_after and regime_before != regime_after:
            reasons["failure"].append(f"Regime changed: {regime_before} -> {regime_after}")
        if tf_before and tf_after and tf_before != tf_after:
            reasons["failure"].append(f"TF alignment shifted: {tf_before} -> {tf_after}")
        vol_ratio = vol_now / vol_ma20 if vol_ma20 > 0 else 1.0
        if vol_ratio < 0.8:
            reasons["failure"].append(f"Volume collapsed ({vol_ratio:.1f}x)")
        try:
            from news_sentiment import get_score
            news_now = get_score()
            news_now_score = news_now.get("score", 0)
            if news_before_score and news_now_score and (news_before_score > 0.1 and news_now_score < -0.1) or (news_before_score < -0.1 and news_now_score > 0.1):
                reasons["failure"].append("News sentiment reversed")
        except Exception:
            pass
        if trend_before and trend_before in ("BUY", "SELL"):
            short_now = "SELL" if price_now < entry_price else "BUY"
            if short_now != trend_before:
                reasons["failure"].append("Short-term trend reversed")
        ema50_reversal = _check_ema_reversal(current_df, direction)
        if ema50_reversal:
            reasons["failure"].append("Price crossed key EMA level")
        if not reasons["failure"]:
            reasons["failure"].append("Directional move failed without clear trigger")
    return reasons

def _get_current_regime(df):
    try:
        from regime import detect_regime
        return detect_regime(df)
    except Exception:
        return ("unknown", 0, {"direction_score": 0})

def _get_current_tf(df):
    try:
        from multitf import get_multi_tf_alignment
        tf = get_multi_tf_alignment()
        return tf.get("alignment", "neutral") if tf else "neutral"
    except Exception:
        return "neutral"

def _check_ema_reversal(df, direction):
    try:
        close = df["close"].astype(float)
        ema50 = close.ewm(span=50).mean().iloc[-1] if len(close) >= 50 else None
        ema20 = close.ewm(span=20).mean().iloc[-1] if len(close) >= 20 else None
        price = float(close.iloc[-1])
        if direction == "BUY" and ema50 and price < ema50:
            return True
        if direction == "SELL" and ema50 and price > ema50:
            return True
        return False
    except Exception:
        return False

def _default_reasons(result, direction, entry, exit):
    if result == "correct":
        return {"success": ["Target reached"], "failure": [], "observations": []}
    return {"success": [], "failure": ["Stop Loss triggered"], "observations": []}

def validate_pending_trades():
    """Check all pending trades, resolve them, and analyze reasons."""
    data = _load()
    pending = [t for t in data["trades"] if t.get("status") == "pending"]
    if not pending:
        return []
    current_df = get_current_market_data()
    if current_df is None:
        return []
    high = float(current_df["high"].max()) if hasattr(current_df["high"], "max") else current_df["high"].values.max()
    low = float(current_df["low"].min()) if hasattr(current_df["low"], "min") else current_df["low"].values.min()
    from journal import check_pending_trades
    updated_ids = check_pending_trades(high, low)
    if not updated_ids:
        return []
    data = _load()
    results = []
    for tid in updated_ids:
        trade = next((t for t in data["trades"] if t["id"] == tid), None)
        if trade is None:
            continue
        reasons = analyze_trade_result(trade, current_df)
        trade["validation"] = {
            "reason": "; ".join(reasons.get("success", reasons.get("failure", []))),
            "success_factors": reasons.get("success", []),
            "failure_reasons": reasons.get("failure", []),
            "validated_at": datetime.now(IST).strftime("%Y-%m-%d %H:%M"),
        }
        result = {
            "id": tid,
            "direction": trade.get("direction"),
            "entry": trade.get("entry"),
            "exit": trade.get("exit_price"),
            "pnl": trade.get("pnl_pct"),
            "status": trade.get("status"),
            "display": "TARGET HIT" if trade.get("target_hit") else ("SL HIT" if trade.get("sl_hit") else "RESOLVED"),
            "reason": trade["validation"]["reason"],
        }
        results.append(result)
    _save(data)
    return results

def validate_all_open_trades():
    """Validate all pending trades without resolving (just analyze currently open ones)."""
    data = _load()
    pending = [t for t in data["trades"] if t.get("status") == "pending"]
    if not pending:
        return []
    current_df = get_current_market_data()
    if current_df is None:
        return []
    results = []
    for trade in pending:
        reasons = analyze_trade_result(trade, current_df)
        results.append({
            "id": trade["id"],
            "direction": trade.get("direction"),
            "entry": trade.get("entry"),
            "status": "pending",
            "analysis": reasons,
        })
    return results

def format_validation_result(result):
    lines = [f"  Signal #{result['id']}", f"  {'='*30}"]
    lines.append(f"  Direction : {result['direction']}")
    lines.append(f"  Entry     : {result['entry']}")
    lines.append(f"  Exit      : {result['exit'] or 'N/A'}")
    lines.append(f"  P&L       : {result['pnl']:+.2f}%" if result.get('pnl') is not None else "  P&L       : N/A")
    lines.append(f"  Result    : {result['display']}")
    lines.append(f"  Reason    : {result['reason']}")
    if result.get('status') == 'correct':
        lines.append(f"  Tag       : TARGET HIT")
    elif result.get('status') == 'wrong':
        lines.append(f"  Tag       : STOP LOSS HIT")
    return "\n".join(lines)

if __name__ == "__main__":
    results = validate_pending_trades()
    if results:
        for r in results:
            print(format_validation_result(r))
    else:
        print("  No new trades to validate.")
