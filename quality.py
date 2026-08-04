def get_quality(exp, news_sentiment, final_dir, final_conf):
    is_buy = final_dir == 1
    
    # Short-term trend (from explanation factors)
    short_bullish = sum(1 for f in exp["all_bullish"] if any(k in f for k in ["RSI", "MACD", "EMA", "OBV", "BB", "VWAP"]))
    short_bearish = sum(1 for f in exp["all_bearish"] if any(k in f for k in ["RSI", "MACD", "EMA", "OBV", "BB", "VWAP"]))
    short_trend = "BUY" if short_bullish > short_bearish else ("SELL" if short_bearish > short_bullish else "NEUTRAL")
    
    # Daily trend
    daily_bullish = sum(1 for f in exp["all_bullish"] if "Daily" in f)
    daily_bearish = sum(1 for f in exp["all_bearish"] if "Daily" in f)
    daily_trend = "BUY" if daily_bullish > daily_bearish else ("SELL" if daily_bearish > daily_bullish else "NEUTRAL")
    
    # News
    news_score = news_sentiment.get("score", 0)
    news_trend = "BUY" if news_score > 0.15 else ("SELL" if news_score < -0.15 else "NEUTRAL")
    
    # Signal direction as string
    signal_trend = "BUY" if is_buy else "SELL"
    
    # Count agreements
    trends = [short_trend, daily_trend, news_trend]
    agreements = sum(1 for t in trends if t == signal_trend)
    disagrees = sum(1 for t in trends if t != "NEUTRAL" and t != signal_trend)
    
    if agreements >= 2:
        conflict = "LOW"
    elif (agreements == 1 and disagrees <= 1) or (agreements == 2 and disagrees == 1):
        conflict = "MIXED"
    else:
        conflict = "HIGH"
    
    if conflict == "LOW":
        rec = "TRADE"
    elif conflict == "MIXED":
        rec = "CAUTION"
    else:
        rec = "SKIP"
    
    return {
        "short_term_trend": short_trend,
        "daily_trend": daily_trend,
        "news_trend": news_trend,
        "signal_trend": signal_trend,
        "conflict": conflict,
        "recommendation": rec,
        "agreements": agreements,
        "disagrees": disagrees,
    }

def print_quality(q):
    conflict_label = q['conflict']
    if conflict_label == "MIXED":
        display = "MIXED"
    else:
        display = f"{conflict_label} CONFLICT"
    print(f"\n  SIGNAL QUALITY: {display}")
    print(f"  {'='*55}")
    print(f"  Signal          : {q['signal_trend']}")
    chk = "+" if q['short_term_trend'] == q['signal_trend'] else "x" if q['short_term_trend'] != "NEUTRAL" else "~"
    print(f"  Short-term Trend: {q['short_term_trend']} ({chk})")
    chk = "+" if q['daily_trend'] == q['signal_trend'] else "x" if q['daily_trend'] != "NEUTRAL" else "~"
    print(f"  Daily Trend     : {q['daily_trend']} ({chk})")
    chk = "+" if q['news_trend'] == q['signal_trend'] else "x" if q['news_trend'] != "NEUTRAL" else "~"
    print(f"  News Sentiment  : {q['news_trend']} ({chk})")
    print(f"  {'='*55}")
    print(f"  Agreements: {q['agreements']}/3 | Conflicts: {q['disagrees']}/3")
    print(f"  Recommendation: {q['recommendation']}")
