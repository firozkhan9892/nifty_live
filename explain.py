import logging
logging.basicConfig(level=logging.ERROR)
logger = logging.getLogger(__name__)

def build_explanation(signal, final_dir, final_conf, ml_dir, ml_conf, bias, options_score, ltp, feat, df):
    is_buy = final_dir == 1
    direction = "BUY" if is_buy else "SELL"
    bullish, bearish = [], []

    ml_dir_str = "UP" if ml_dir == 1 else "DOWN"
    if ml_dir == final_dir:
        bullish.append(f"ML agrees: {direction} ({ml_conf:.1f}%)")
    else:
        bearish.append(f"ML disagrees: {ml_dir_str} ({ml_conf:.1f}%)")

    rsi = feat.get("rsi_14", 50)
    if rsi < 35:
        bullish.append(f"RSI(14) oversold: {rsi:.1f} (reversal possible)")
    elif rsi > 65:
        bearish.append(f"RSI(14) overbought: {rsi:.1f}")
    elif 40 <= rsi <= 60:
        pass
    elif rsi < 40:
        bullish.append(f"RSI(14) near oversold: {rsi:.1f}")
    else:
        bearish.append(f"RSI(14) near overbought: {rsi:.1f}")

    macd = feat.get("macd_bullish", 0)
    macd_hist = feat.get("macd_hist", 0)
    if macd == 1 and macd_hist > 0:
        bullish.append("MACD bullish and expanding")
    elif macd == 1:
        bullish.append("MACD bullish")
    elif macd == 0 and macd_hist < 0:
        bearish.append("MACD bearish and weakening")
    elif macd == 0:
        bearish.append("MACD bearish")

    ema9 = feat.get("ema_ratio_9_21", 1)
    ema_bull = feat.get("ema_bullish", 0)
    ema_cross_up = feat.get("ema_cross_up", 0)
    ema_cross_down = feat.get("ema_cross_down", 0)
    if ema_cross_up:
        bullish.append("EMA 9/21 golden cross (bullish)")
    elif ema_cross_down:
        bearish.append("EMA 9/21 death cross (bearish)")
    elif ema_bull:
        bullish.append("Price above short-term EMA trend")
    else:
        bearish.append("Price below short-term EMA trend")

    daily_trend = feat.get("daily_trend", 0)
    if daily_trend == 1:
        bullish.append("Daily trend: UP")
    elif daily_trend == -1:
        bearish.append("Daily trend: DOWN")
    daily_rsi = feat.get("daily_rsi", 50)
    if daily_rsi < 40:
        bullish.append("Daily RSI oversold")
    elif daily_rsi > 60:
        bearish.append("Daily RSI overbought")

    obv_trend = feat.get("obv_trend", 0)
    obv_div = feat.get("obv_divergence", 0)
    vol_ratio = feat.get("vol_sma20_ratio", 1)
    vol_spike = feat.get("vol_spike", 0)
    if obv_trend == 1:
        bullish.append("OBV trending UP (accumulation)")
    else:
        bearish.append("OBV trending DOWN (distribution)")
    if obv_div == 1:
        bullish.append("OBV bullish divergence")
    elif obv_div == -1:
        bearish.append("OBV bearish divergence")
    if vol_spike:
        if is_buy:
            bullish.append("Volume spike - strong buying")
        else:
            bearish.append("Volume spike - strong selling")
    if vol_ratio > 1.5:
        if is_buy:
            bullish.append(f"Volume {vol_ratio:.1f}x average - conviction")
        else:
            bearish.append(f"Volume {vol_ratio:.1f}x average - heavy selling")

    vwap = feat.get("vwap_dist", 0)
    vwap_above = feat.get("vwap_above", 0)
    if vwap_above and not is_buy:
        bearish.append(f"Price above VWAP (resistance zone)")
    elif not vwap_above and is_buy:
        bullish.append(f"Price below VWAP (support zone)")

    bb_pct = feat.get("bb_pct", 0.5)
    if bb_pct > 0.9:
        bearish.append("Price at upper Bollinger Band")
    elif bb_pct < 0.1:
        bullish.append("Price at lower Bollinger Band")

    atr = feat.get("atr_ratio", 0)
    if atr > 0.02:
        bearish.append("High volatility")
    elif atr < 0.008:
        pass

    if bias > 0.3:
        bullish.append(f"Technical score bullish ({bias:+.3f})")
    elif bias < -0.3:
        bearish.append(f"Technical score bearish ({bias:+.3f})")

    if options_score > 0.2:
        bullish.append(f"Options bias bullish ({options_score:+.3f})")
    elif options_score < -0.2:
        bearish.append(f"Options bias bearish ({options_score:+.3f})")

    pivot_dist = feat.get("pivot_dist", 0)
    s1_dist = feat.get("s1_dist", 0)
    r1_dist = feat.get("r1_dist", 0)
    if s1_dist < 0.3 and not is_buy:
        bearish.append("Near S1 support - breakdown risk")
    elif r1_dist < 0.3 and is_buy:
        bullish.append("Near R1 resistance - breakout possible")

    vix = feat.get("vix_close", 15)
    vix_high = feat.get("vix_high", 0)
    if vix_high:
        bearish.append(f"VIX elevated ({vix:.1f}) - fear in market")

    daily_change_5d = feat.get("daily_change_5d", 0)
    if daily_change_5d > 0.02:
        bullish.append(f"Up {daily_change_5d*100:.1f}% in 5 days (momentum)")
    elif daily_change_5d < -0.02:
        bearish.append(f"Down {daily_change_5d*100:.1f}% in 5 days (weakness)")

    daily_atr = feat.get("daily_atr_ratio", 0)
    daily_bb = feat.get("daily_bb_pct", 0.5)
    if daily_bb > 0.9:
        bearish.append("Daily BB upper band - extended")
    elif daily_bb < 0.1:
        bullish.append("Daily BB lower band - bounce zone")

    all_factors = bullish + bearish
    short_bullish = [b for b in bullish if len(b) < 50][:3]
    short_bearish = [b for b in bearish if len(b) < 50][:3]

    if is_buy:
        supporting = bullish[:5]
        opposing = bearish[:3]
    else:
        supporting = bearish[:5]
        opposing = bullish[:3]

    return {
        "direction": direction,
        "bullish_count": len(bullish),
        "bearish_count": len(bearish),
        "supporting_factors": supporting,
        "opposing_factors": opposing,
        "all_bullish": bullish,
        "all_bearish": bearish,
        "short_bullish": short_bullish,
        "short_bearish": short_bearish,
    }

def print_explanation(exp):
    d = exp["direction"]
    bull = exp["bullish_count"]
    bear = exp["bearish_count"]
    total = bull + bear

    print(f"\n  REASON FOR {d}:")
    print(f"  {'='*55}")
    for f in exp["supporting_factors"]:
        print(f"    [+] {f}")
    for f in exp["opposing_factors"]:
        print(f"    [-] {f}")
    print(f"  {'='*55}")
    print(f"  Supporting factors: {len(exp['supporting_factors'])}/{total}")
    print(f"  Opposing factors:   {len(exp['opposing_factors'])}/{total}")
    print(f"  (Bullish: {bull}, Bearish: {bear})")
