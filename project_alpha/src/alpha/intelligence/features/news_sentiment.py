"""News sentiment feature — RSS headline fetching + VADER scoring.

Provides a FeatureCalculator that fetches headlines from Moneycontrol RSS
feeds, scores them with VADER sentiment analysis, and attaches a daily
aggregate score and headline count to each candle timestamp.

Graceful degradation: if feeds are unreachable or a date has no headlines,
defaults to score=0.0 and count=0 with a logged warning.
"""

from __future__ import annotations

import logging
import time
from datetime import date, datetime, timedelta, timezone
from typing import Any

from alpha.intelligence.features.calculators.base import FeatureCalculator
from alpha.intelligence.features.models import FeatureGroup, FeatureSchema, FeatureVector
from alpha.intelligence.market_data.models import Candle, TimeFrame

logger = logging.getLogger(__name__)

_MARKET_KEYWORDS = {
    "nifty", "sensex", "nse", "bse", "bank nifty", "nifty 50",
    "stock market", "stock markets",
    "market rally", "market surge",
    "crude oil", "rupee", "ipo", "sebi", "fii", "dii",
    "inflation", "gdp", "fed", "rbi",
}

_DEFAULT_FEEDS = [
    "https://economictimes.indiatimes.com/markets/rssfeeds/1977021501.cms",
    "https://news.google.com/rss/search?q=nifty+when:1d",
]

SENTIMENT_SCORE_FIELD = "news_sentiment_score"
HEADLINE_COUNT_FIELD = "news_headline_count"


# ---------------------------------------------------------------------------
# RSS fetch + VADER scoring (standalone, testable without FeatureCalculator)
# ---------------------------------------------------------------------------


def _parse_rss_date(entry: Any) -> datetime | None:
    """Extract a timezone-aware datetime from an RSS entry."""
    for attr in ("published_parsed", "updated_parsed"):
        struct = getattr(entry, attr, None)
        if struct:
            try:
                return datetime(*struct[:6], tzinfo=timezone.utc)
            except (TypeError, ValueError):
                pass
    return None


def _matches_keywords(text: str) -> bool:
    t = text.lower()
    return any(kw in t for kw in _MARKET_KEYWORDS)


def fetch_headlines(
    feed_urls: list[str] | None = None,
    max_age_hours: int = 48,
    timeout_seconds: int = 10,
) -> list[dict[str, Any]]:
    """Fetch all headlines from RSS feeds, filtered by market keywords.

    Args:
        feed_urls: RSS feed URLs (defaults to ET Markets + Google News).
        max_age_hours: Maximum age of entries to keep.
        timeout_seconds: HTTP timeout per feed.

    Returns:
        List of dicts with keys ``text``, ``date`` (date), ``dt`` (datetime or None).
    """
    import feedparser

    urls = feed_urls or _DEFAULT_FEEDS
    headlines: list[dict[str, Any]] = []
    cutoff = datetime.now(timezone.utc) - timedelta(hours=max_age_hours)
    any_feed_had_entries = False

    for url in urls:
        try:
            feed = feedparser.parse(url)
            if feed.bozo and not feed.entries:
                logger.warning("RSS feed returned no entries: %s", url)
                continue
            for entry in feed.entries:
                dt = _parse_rss_date(entry)
                if dt and dt < cutoff:
                    continue
                title = getattr(entry, "title", "") or ""
                if _matches_keywords(title):
                    headlines.append({
                        "text": title.strip(),
                        "date": dt.date() if dt else date.today(),
                        "dt": dt,
                    })
            if feed.entries:
                any_feed_had_entries = True
        except Exception:
            logger.warning("Failed to fetch RSS feed: %s", url, exc_info=True)
            continue

    if not headlines and any_feed_had_entries:
        logger.warning(
            "No fresh news data available within %d-hour window — "
            "sentiment feature defaulting to neutral",
            max_age_hours,
        )

    return headlines


def score_headline(text: str) -> tuple[float, dict[str, float]]:
    """Compute VADER sentiment for a single headline.

    Returns:
        (compound_score, details_dict) where compound_score is in [-1.0, 1.0].
    """
    try:
        from vaderSentiment.vaderSentiment import SentimentIntensityAnalyzer
    except ImportError:
        logger.warning("vaderSentiment not available — returning 0.0")
        return 0.0, {"neg": 0.0, "neu": 1.0, "pos": 0.0, "compound": 0.0}

    analyzer = SentimentIntensityAnalyzer()
    scores = analyzer.polarity_scores(text)
    return scores["compound"], scores


def aggregate_daily(
    headlines: list[dict[str, Any]],
    target_date: date,
) -> tuple[float, int]:
    """Aggregate headline sentiment for a single date.

    Returns:
        (mean_compound_score, headline_count).
    """
    scores = []
    for h in headlines:
        if h["date"] == target_date:
            compound, _ = score_headline(h["text"])
            scores.append(compound)

    if not scores:
        return 0.0, 0

    return sum(scores) / len(scores), len(scores)


# ---------------------------------------------------------------------------
# FeatureCalculator
# ---------------------------------------------------------------------------


class NewsSentimentFeature(FeatureCalculator):
    """Daily news sentiment from RSS feeds as feature vectors.

    Fetches headlines once on the first ``calculate()`` call, caches the
    result, then maps sentiment scores to candle timestamps by date.
    """

    def __init__(
        self,
        feed_urls: list[str] | None = None,
        max_age_hours: int = 48,
    ) -> None:
        self._feed_urls = feed_urls
        self._max_age_hours = max_age_hours
        self._headlines: list[dict[str, Any]] | None = None
        self._cache_date: date | None = None
        self._cache_score: float | None = None
        self._cache_count: int | None = None

    def calculate(self, candles: list[Candle]) -> list[FeatureVector]:
        self._ensure_fetched()

        result: list[FeatureVector] = []
        for c in candles:
            dt = c.timestamp
            if isinstance(dt, datetime):
                d = dt.date()
            else:
                d = date.today()

            if self._cache_date == d:
                score, count = self._cache_score, self._cache_count
            else:
                score, count = aggregate_daily(self._headlines or [], d)
                self._cache_date = d
                self._cache_score = score
                self._cache_count = count

            vec = FeatureVector(timestamp=c.timestamp)
            vec.features[SENTIMENT_SCORE_FIELD] = score
            vec.features[HEADLINE_COUNT_FIELD] = float(count)
            result.append(vec)

        return result

    def _ensure_fetched(self) -> None:
        if self._headlines is not None:
            return
        t0 = time.time()
        self._headlines = fetch_headlines(
            feed_urls=self._feed_urls,
            max_age_hours=self._max_age_hours,
        )
        elapsed = time.time() - t0
        logger.info(
            "Fetched %d relevant headlines in %.2fs",
            len(self._headlines), elapsed,
        )

    @property
    def required_lookback(self) -> int:
        return 0

    @property
    def supported_timeframes(self) -> list[TimeFrame] | None:
        return None

    @property
    def feature_names(self) -> list[str]:
        return [SENTIMENT_SCORE_FIELD, HEADLINE_COUNT_FIELD]

    @property
    def schemas(self) -> list[FeatureSchema]:
        return [
            FeatureSchema(
                name=SENTIMENT_SCORE_FIELD,
                group=FeatureGroup.NEWS,
                description="Mean VADER compound sentiment score of market headlines [-1, 1]",
                min_value=-1.0,
                max_value=1.0,
                requires_lookback=1,
            ),
            FeatureSchema(
                name=HEADLINE_COUNT_FIELD,
                group=FeatureGroup.NEWS,
                description="Number of market-relevant headlines found for this date",
                min_value=0.0,
                requires_lookback=1,
            ),
        ]
