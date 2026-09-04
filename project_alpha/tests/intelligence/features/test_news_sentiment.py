"""Tests for news sentiment feature — RSS fetch, VADER scoring, graceful fallback."""

from unittest.mock import patch

import pytest

from alpha.intelligence.features.news_sentiment import (
    HEADLINE_COUNT_FIELD,
    SENTIMENT_SCORE_FIELD,
    NewsSentimentFeature,
    aggregate_daily,
    fetch_headlines,
    score_headline,
)
from alpha.intelligence.market_data.models import Candle, TimeFrame


class TestScoreHeadline:
    def test_positive_headline(self):
        compound, details = score_headline("Nifty 50 hits new record high amid strong rally")
        assert -1.0 <= compound <= 1.0
        assert details["compound"] == compound

    def test_negative_headline(self):
        compound, _ = score_headline("Nifty crashes badly as selling intensifies and market panic spreads")
        assert compound < -0.1

    def test_neutral_headline(self):
        compound, _ = score_headline("NSE announces trading holiday schedule for Diwali")
        assert -1.0 <= compound <= 1.0

    def test_empty_text(self):
        compound, _ = score_headline("")
        assert compound == 0.0

    def test_non_market_text_still_scored(self):
        compound, _ = score_headline("weather is sunny today")
        assert -1.0 <= compound <= 1.0


class TestFetchHeadlines:
    def test_empty_feed_returns_empty_list(self):
        with patch("feedparser.parse") as mock_parse:
            mock_parse.return_value.bozo = True
            mock_parse.return_value.entries = []
            result = fetch_headlines(feed_urls=["http://fake.feed/rss"])
            assert result == []

    def test_unreachable_feed_returns_empty_list(self):
        with patch("feedparser.parse", side_effect=ConnectionError("no network")):
            result = fetch_headlines(feed_urls=["http://fake.feed/rss"])
            assert result == []

    def test_filters_irrelevant_headlines(self):
        class MockEntry:
            title = "Weather forecast for tomorrow"
            published_parsed = (2026, 1, 15, 10, 0, 0, 0, 0, 0)

        with patch("feedparser.parse") as mock_parse:
            mock_parse.return_value.bozo = False
            mock_parse.return_value.entries = [MockEntry()]
            result = fetch_headlines(feed_urls=["http://fake.feed/rss"], max_age_hours=24 * 365)
            # "Weather" doesn't contain market keywords
            assert result == []

    def test_keeps_market_headlines(self):
        class MockEntry:
            title = "Nifty 50 surges on positive global cues"
            published_parsed = (2026, 1, 15, 10, 0, 0, 0, 0, 0)

        with patch("feedparser.parse") as mock_parse:
            mock_parse.return_value.bozo = False
            mock_parse.return_value.entries = [MockEntry()]
            result = fetch_headlines(feed_urls=["http://fake.feed/rss"], max_age_hours=24 * 365)
            assert len(result) == 1
            assert "Nifty" in result[0]["text"]


class TestAggregateDaily:
    def test_no_headlines_for_date(self):
        score, count = aggregate_daily([], __import__("datetime").date(2026, 1, 15))
        assert score == 0.0
        assert count == 0

    def test_multiple_headlines_averaged(self):
        headlines = [
            {"text": "Nifty hits all-time high", "date": __import__("datetime").date(2026, 1, 15)},
            {"text": "BSE Sensex crashes sharply", "date": __import__("datetime").date(2026, 1, 15)},
            {"text": "NSE volatility expected", "date": __import__("datetime").date(2026, 1, 15)},
        ]
        score, count = aggregate_daily(headlines, __import__("datetime").date(2026, 1, 15))
        assert count == 3
        assert -1.0 <= score <= 1.0


class TestNewsSentimentFeature:
    def test_graceful_fallback_when_feed_fails(self):
        import datetime

        candle_ts = datetime.datetime(2026, 1, 15, 9, 15, tzinfo=datetime.timezone.utc)
        candle = Candle(
            instrument="NIFTY",
            interval=TimeFrame.D1,
            timestamp=candle_ts,
            open=100.0,
            high=101.0,
            low=99.0,
            close=100.5,
            volume=1000,
        )

        with patch(
            "alpha.intelligence.features.news_sentiment.fetch_headlines",
            return_value=[],
        ):
            feature = NewsSentimentFeature(feed_urls=["http://fake.feed/rss"])
            vectors = feature.calculate([candle])

            assert len(vectors) == 1
            assert vectors[0].features[SENTIMENT_SCORE_FIELD] == 0.0
            assert vectors[0].features[HEADLINE_COUNT_FIELD] == 0.0

    def test_returns_one_vector_per_candle(self):
        import datetime

        candles = []
        for i in range(3):
            ts = datetime.datetime(2026, 1, 15 + i, 9, 15, tzinfo=datetime.timezone.utc)
            c = Candle(
                instrument="NIFTY",
                interval=TimeFrame.D1,
                timestamp=ts, open=100.0, high=101.0, low=99.0, close=100.5, volume=1000,
            )
            candles.append(c)

        with patch(
            "alpha.intelligence.features.news_sentiment.fetch_headlines",
            return_value=[],
        ):
            feature = NewsSentimentFeature(feed_urls=["http://fake.feed/rss"])
            vectors = feature.calculate(candles)
            assert len(vectors) == 3
            for v in vectors:
                assert SENTIMENT_SCORE_FIELD in v.features
                assert HEADLINE_COUNT_FIELD in v.features

    def test_feature_names_and_schemas(self):
        feature = NewsSentimentFeature()
        assert SENTIMENT_SCORE_FIELD in feature.feature_names
        assert HEADLINE_COUNT_FIELD in feature.feature_names
        names = {s.name for s in feature.schemas}
        assert SENTIMENT_SCORE_FIELD in names
        assert HEADLINE_COUNT_FIELD in names
        assert feature.required_lookback == 0
