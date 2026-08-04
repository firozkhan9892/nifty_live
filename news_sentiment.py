import logging, re
logging.basicConfig(level=logging.ERROR)
logger = logging.getLogger(__name__)

BULLISH_WORDS = [
    "rally", "bullish", "buy", "green", "surge", "gain", "positive", "uptrend",
    "strong", "breakout", "recovery", "optimism", "support", "oversold",
    "accumulation", "upgrade", "outperform", "growth", "bull", "buying",
    "hopes", "rebound", "bounce", "up", "higher", "improve", "boost",
    "fii buy", "dii buy", "rate cut", "stimulus", "reform",
]

BEARISH_WORDS = [
    "sell", "bearish", "red", "crash", "fall", "drop", "negative", "downtrend",
    "weak", "breakdown", "fear", "risk", "resistance", "overbought",
    "distribution", "downgrade", "underperform", "decline", "bear", "selling",
    "panic", "slump", "down", "lower", "worsen", "cut", "pressure",
    "fii sell", "dii sell", "rate hike", "inflation", "geopolitical",
    "recession", "slowdown", "crisis", "volatile", "uncertainty",
]

_CACHED_HEADLINES = None

def _fetch_headlines():
    global _CACHED_HEADLINES
    if _CACHED_HEADLINES is not None:
        return _CACHED_HEADLINES
    headlines = []
    try:
        import requests
        from datetime import datetime, timedelta
        today = datetime.now().strftime("%Y-%m-%d")
        url = (
            "https://newsapi.org/v2/everything"
            "?q=Nifty+50+OR+Indian+stock+market+OR+India+market+today"
            "&language=en&sortBy=publishedAt&pageSize=15"
            "&apiKey=4cf5a561c59c4e1dbee85f2aeb1ebcbb"
        )
        r = requests.get(url, timeout=10)
        if r.status_code == 200:
            data = r.json()
            for article in data.get("articles", []):
                title = article.get("title", "")
                desc = article.get("description", "")
                if title:
                    headlines.append(f"{title}. {desc or ''}")
    except:
        pass
    try:
        import feedparser
        rss_url = "https://www.moneycontrol.com/rss/marketreports.xml"
        feed = feedparser.parse(rss_url)
        for entry in feed.entries[:10]:
            headlines.append(entry.get("title", ""))
    except:
        pass
    _CACHED_HEADLINES = headlines
    return headlines

def get_score():
    headlines = _fetch_headlines()
    if not headlines:
        return {"score": 0, "sentiment": "neutral", "headlines": [], "bullish": 0, "bearish": 0, "total": 0}
    total_bullish = 0
    total_bearish = 0
    scored_headlines = []
    for h in headlines[:10]:
        h_lower = h.lower()
        b_count = sum(1 for w in BULLISH_WORDS if w in h_lower)
        be_count = sum(1 for w in BEARISH_WORDS if w in h_lower)
        total_bullish += b_count
        total_bearish += be_count
        if b_count > be_count:
            sentiment = "bullish"
        elif be_count > b_count:
            sentiment = "bearish"
        else:
            sentiment = "neutral"
        scored_headlines.append({"text": h[:120], "sentiment": sentiment, "bullish_score": b_count, "bearish_score": be_count})
    total = total_bullish + total_bearish
    score = (total_bullish - total_bearish) / (total + 1) * 2
    score = max(-1, min(1, round(score, 2)))
    if score > 0.15:
        sentiment = "bullish"
    elif score < -0.15:
        sentiment = "bearish"
    else:
        sentiment = "neutral"
    return {
        "score": score,
        "sentiment": sentiment,
        "headlines": scored_headlines[:5],
        "bullish": total_bullish,
        "bearish": total_bearish,
        "total": total,
    }

def print_news(news):
    print(f"\n  NEWS SENTIMENT:")
    print(f"  {'='*55}")
    if not news or not news.get("headlines"):
        print(f"    News API unavailable")
        return
    s = news["sentiment"]
    icon = "+" if s == "bullish" else ("-" if s == "bearish" else "~")
    print(f"    Market Sentiment: {icon} {news['score']:+.2f} ({s})")
    for h in news["headlines"][:4]:
        sym = "+" if h["sentiment"] == "bullish" else ("-" if h["sentiment"] == "bearish" else "~")
        print(f"    {sym} {h['text']}")
    impacts = {"bullish": "Supports BUY", "bearish": "Supports SELL", "neutral": "No clear impact"}
    print(f"    News Impact: {impacts.get(s, 'Neutral')}")
