"""Tests for the real-time market data feed orchestration.

Safety guarantees under test:
    - Only *completed* candles are ever published as ``candle`` events.
    - Evidence bundles (source, timestamps, latency, completion, quality) are
      attached to candle events and forwarded to the EvidenceJournal.
    - Fallback providers that do not support streaming leave the feed marked
      ``unsupported`` and stale (never fabricating data).
    - Feed stop unsubscribes and closes the provider gracefully.
"""

from __future__ import annotations

import asyncio
import datetime
from collections.abc import AsyncIterator

import pytest

from alpha.common.events import SystemHealthEvent
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.intelligence.market_data.models import Tick
from alpha.intelligence.market_data.provider import HistoricalCandleRequest
from alpha.intelligence.market_data.quality import DataQualityStatus
from alpha.intelligence.market_data.realtime_feed import MarketFeedState, RealtimeFeed
from alpha.intelligence.market_data.service import MarketDataEvent
from alpha.intelligence.market_data.session import MarketSession


def _utc_now() -> datetime.datetime:
    return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)


def _minute_ticks() -> list[Tick]:
    """Two ticks in adjacent 1-minute buckets, close to now."""
    base = _utc_now().replace(second=0, microsecond=0)
    return [
        Tick(
            instrument="NIFTY",
            price=24000.0,
            quantity=10,
            timestamp=base + datetime.timedelta(seconds=5),
        ),
        Tick(
            instrument="NIFTY",
            price=24050.0,
            quantity=15,
            timestamp=base + datetime.timedelta(seconds=61),
        ),
    ]


class _FakeProvider:
    def __init__(self, ticks: list[Tick] | None = None, unsupported: bool = False) -> None:
        self._ticks = ticks or []
        self._unsupported = unsupported
        self.unsubscribed: list = []
        self.closed = False
        self._connected = True
        self._reconnects = 0
        self._last_error = ""

    async def subscribe_ticks(
        self, instruments: list[str], exchange: str = "NSE"
    ) -> AsyncIterator[Tick]:
        if self._unsupported:
            raise NotImplementedError("streaming not supported by fallback provider")

        async def _gen() -> AsyncIterator[Tick]:
            for tick in self._ticks:
                yield tick

        return _gen()

    async def unsubscribe_ticks(self, instruments: list[str], exchange: str = "NSE") -> None:
        self.unsubscribed.append(list(instruments))

    async def close(self) -> None:
        self.closed = True

    async def health_check(self) -> bool:
        return True

    async def get_historical_candles(self, request: HistoricalCandleRequest) -> list:
        return []

    async def get_latest_quote(self, instrument: str, exchange: str = "NSE") -> None:
        return None

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def reconnect_count(self) -> int:
        return self._reconnects

    @property
    def last_ws_error(self) -> str:
        return self._last_error


class _QueueProvider(_FakeProvider):
    """Provider whose tick stream can be fed incrementally (for staleness tests)."""

    def __init__(self) -> None:
        super().__init__(ticks=[])
        self._queue: asyncio.Queue = asyncio.Queue()

    async def subscribe_ticks(
        self, instruments: list[str], exchange: str = "NSE"
    ) -> AsyncIterator[Tick]:
        async def _gen() -> AsyncIterator[Tick]:
            while True:
                tick = await self._queue.get()
                if tick is None:
                    break
                yield tick

        return _gen()

    def push(self, tick: Tick) -> None:
        self._queue.put_nowait(tick)

    def end(self) -> None:
        self._queue.put_nowait(None)


def _make_feed(
    provider: _FakeProvider,
    bus: EventBus,
    *,
    journal=None,
    audit=None,
) -> RealtimeFeed:
    return RealtimeFeed(
        provider=provider,
        event_bus=bus,
        config=None,
        audit_logger=audit,
        evidence_journal=journal,
        stale_after_seconds=120.0,
        max_price_jump_pct=50.0,
    )


def _collect_candles(bus: EventBus) -> list[MarketDataEvent]:
    seen: list[MarketDataEvent] = []

    def _on(event: MarketDataEvent) -> None:
        if event.data_type == "candle":
            seen.append(event)

    bus.subscribe(MarketDataEvent, _on)
    return seen


class TestFeedLifecycle:
    @pytest.mark.asyncio
    async def test_stream_publishes_tick_and_completed_candle(self) -> None:
        bus = EventBus()
        provider = _FakeProvider(ticks=_minute_ticks())
        feed = _make_feed(provider, bus)
        candles = _collect_candles(bus)

        await feed.start(["NIFTY"])
        await asyncio.sleep(0.05)
        assert feed.state.connected is True
        assert feed.state.stale is False
        await feed.stop()

        assert feed.state.running is False
        assert candles, "expected at least one completed candle event"
        candle = candles[0].payload
        assert candle["is_complete"] is True
        assert candle["instrument"] == "NIFTY"
        assert candle["interval"] == "1m"
        # Evidence bundle is attached to the candle payload.
        evidence = candle.get("evidence")
        assert evidence is not None
        assert evidence["candle_completion"] is True
        assert evidence["market_source"] == "_FakeProvider"
        assert evidence["timeframe"] == "1m"
        assert "data_quality" in evidence

    @pytest.mark.asyncio
    async def test_incomplete_candle_never_published(self) -> None:
        bus = EventBus()
        base = _utc_now().replace(second=0, microsecond=0)
        provider = _FakeProvider(
            ticks=[Tick(instrument="NIFTY", price=24000.0, quantity=10, timestamp=base)]
        )
        feed = _make_feed(provider, bus)
        candles = _collect_candles(bus)

        await feed.start(["NIFTY"])
        await asyncio.sleep(0.05)
        await feed.stop()

        assert candles == []
        current = feed.candle_engine.current_candle("NIFTY")
        assert current is not None
        assert current.is_complete is False

    @pytest.mark.asyncio
    async def test_stop_unsubscribes_and_closes_provider(self) -> None:
        bus = EventBus()
        provider = _FakeProvider(ticks=_minute_ticks())
        feed = _make_feed(provider, bus)
        await feed.start(["NIFTY", "BANKNIFTY"])
        await asyncio.sleep(0.05)
        await feed.stop()
        assert provider.closed is True
        assert provider.unsubscribed == [["NIFTY", "BANKNIFTY"]]

    @pytest.mark.asyncio
    async def test_double_stop_is_safe(self) -> None:
        bus = EventBus()
        provider = _FakeProvider(ticks=_minute_ticks())
        feed = _make_feed(provider, bus)
        await feed.start(["NIFTY"])
        await asyncio.sleep(0.05)
        await feed.stop()
        await feed.stop()
        assert provider.closed is True


class TestFeedStateAndEvidence:
    def test_initial_state_serialisable(self) -> None:
        bus = EventBus()
        feed = _make_feed(_FakeProvider(), bus)
        state = feed.state
        assert isinstance(state, MarketFeedState)
        assert state.running is False
        assert state.stale is True
        assert state.provider_name == "_FakeProvider"
        assert isinstance(state.quality, DataQualityStatus)

    @pytest.mark.asyncio
    async def test_evidence_payload_shape(self) -> None:
        bus = EventBus()
        provider = _FakeProvider(ticks=_minute_ticks())
        feed = _make_feed(provider, bus)
        await feed.start(["NIFTY"])
        await asyncio.sleep(0.05)
        await feed.stop()

        completed = feed.candle_engine.last_completed("NIFTY")
        assert completed is not None
        evidence = feed.evidence_payload(completed)
        assert set(evidence) == {
            "market_source",
            "market_timestamp",
            "received_timestamp",
            "decision_timestamp",
            "latency_ms",
            "processing_latency_ms",
            "timeframe",
            "candle_completion",
            "data_quality",
        }

    @pytest.mark.asyncio
    async def test_journal_receives_market_data_evidence(self) -> None:
        bus = EventBus()
        provider = _FakeProvider(ticks=_minute_ticks())

        class _Journal:
            def __init__(self) -> None:
                self.records: list = []

            def record_market_data(self, instrument: str, evidence: dict) -> None:
                self.records.append((instrument, evidence))

        journal = _Journal()
        feed = _make_feed(provider, bus, journal=journal)
        await feed.start(["NIFTY"])
        await asyncio.sleep(0.05)
        await feed.stop()

        assert len(journal.records) >= 1
        instrument, evidence = journal.records[0]
        assert instrument == "NIFTY"
        assert evidence["timeframe"] == "1m"
        assert evidence["candle_completion"] is True

    @pytest.mark.asyncio
    async def test_journal_settable_after_construction(self) -> None:
        bus = EventBus()
        provider = _FakeProvider(ticks=_minute_ticks())
        feed = _make_feed(provider, bus)

        class _Journal:
            def __init__(self) -> None:
                self.records: list = []

            def record_market_data(self, instrument: str, evidence: dict) -> None:
                self.records.append((instrument, evidence))

        journal = _Journal()
        feed.evidence_journal = journal
        assert feed.evidence_journal is journal


class TestFeedDegradation:
    @pytest.mark.asyncio
    async def test_unsupported_provider_marks_feed_inactive(self) -> None:
        bus = EventBus()
        provider = _FakeProvider(unsupported=True)
        feed = _make_feed(provider, bus)
        health_events: list[SystemHealthEvent] = []

        def _on(event: SystemHealthEvent) -> None:
            health_events.append(event)

        bus.subscribe(SystemHealthEvent, _on)

        await feed.start(["NIFTY"])
        await asyncio.sleep(0.05)
        await feed.stop()

        state = feed.state
        assert state.provider_health == "unsupported"
        assert state.stale is True
        assert state.connected is False
        assert health_events, "expected a health status event for the degraded feed"

    @pytest.mark.asyncio
    async def test_is_stale_true_when_disconnected(self) -> None:
        bus = EventBus()
        feed = _make_feed(_FakeProvider(unsupported=True), bus)
        await feed.start(["NIFTY"])
        await asyncio.sleep(0.05)
        await feed.stop()
        assert feed.is_stale() is True


def _short_window_feed(
    provider: _FakeProvider, bus: EventBus, *, session: MarketSession | None = None
) -> RealtimeFeed:
    """Feed with a small stale window (0.5s) for heartbeat/staleness tests."""
    return RealtimeFeed(
        provider=provider,
        event_bus=bus,
        config=None,
        session=session,
        stale_after_seconds=0.5,
        max_price_jump_pct=50.0,
    )


class TestFeedHeartbeat:
    """P0-#11: no-heartbeat handling.

    The feed's staleness must be driven by *valid* tick arrival time, not by
    the raw byte stream: a connected provider that delivers only rejected
    (invalid) ticks must still leave the feed stale. Recovery happens
    automatically on the next valid tick. During closed sessions the feed
    never fabricates health — it stays fail-closed stale.
    """

    @pytest.mark.asyncio
    async def test_connected_feed_stale_when_no_valid_tick_in_window(self) -> None:
        bus = EventBus()
        provider = _QueueProvider()
        feed = _short_window_feed(provider, bus)
        await feed.start(["NIFTY"])
        provider.push(
            Tick(instrument="NIFTY", price=24000.0, quantity=10, timestamp=_utc_now())
        )
        await asyncio.sleep(0.1)
        assert feed.state.connected is True
        assert feed.state.stale is False
        await asyncio.sleep(0.7)  # heartbeat ages past the 0.5s window
        assert feed.state.stale is True
        provider.end()
        await asyncio.sleep(0.05)
        await feed.stop()

    @pytest.mark.asyncio
    async def test_rejected_ticks_do_not_advance_heartbeat(self) -> None:
        bus = EventBus()
        provider = _QueueProvider()
        feed = _short_window_feed(provider, bus)
        await feed.start(["NIFTY"])
        invalid = Tick.model_construct(
            instrument="NIFTY", price=-1.0, quantity=1, timestamp=_utc_now()
        )
        provider.push(invalid)
        await asyncio.sleep(0.1)
        assert feed.state.connected is True
        assert feed.state.quality.ticks_received == 1
        assert feed.state.quality.ticks_accepted == 0
        assert feed.state.stale is True
        provider.end()
        await asyncio.sleep(0.05)
        await feed.stop()

    @pytest.mark.asyncio
    async def test_rejected_flood_does_not_keep_stale_feed_fresh(self) -> None:
        bus = EventBus()
        provider = _QueueProvider()
        feed = _short_window_feed(provider, bus)
        await feed.start(["NIFTY"])
        provider.push(
            Tick(instrument="NIFTY", price=24000.0, quantity=10, timestamp=_utc_now())
        )
        await asyncio.sleep(0.1)
        assert feed.state.stale is False
        await asyncio.sleep(0.7)
        assert feed.state.stale is True
        # A flood of invalid ticks must NOT refresh the heartbeat.
        for _ in range(5):
            provider.push(
                Tick.model_construct(
                    instrument="NIFTY", price=-1.0, quantity=1, timestamp=_utc_now()
                )
            )
        await asyncio.sleep(0.1)
        assert feed.state.stale is True
        provider.end()
        await asyncio.sleep(0.05)
        await feed.stop()

    @pytest.mark.asyncio
    async def test_valid_tick_recovers_feed_from_stale(self) -> None:
        bus = EventBus()
        provider = _QueueProvider()
        feed = _short_window_feed(provider, bus)
        await feed.start(["NIFTY"])
        provider.push(
            Tick(instrument="NIFTY", price=24000.0, quantity=10, timestamp=_utc_now())
        )
        await asyncio.sleep(0.1)
        assert feed.state.stale is False
        await asyncio.sleep(0.7)
        assert feed.state.stale is True
        provider.push(
            Tick(instrument="NIFTY", price=24050.0, quantity=10, timestamp=_utc_now())
        )
        await asyncio.sleep(0.1)
        assert feed.state.stale is False
        provider.end()
        await asyncio.sleep(0.05)
        await feed.stop()

    @pytest.mark.asyncio
    async def test_closed_session_stays_fail_closed_stale(self) -> None:
        bus = EventBus()
        provider = _QueueProvider()
        holiday_session = MarketSession(holidays={datetime.date.today()})
        feed = _short_window_feed(provider, bus, session=holiday_session)
        await feed.start(["NIFTY"])
        await asyncio.sleep(0.1)
        assert feed.state.session_state == "closed"
        # No valid data during a closed session: fail closed, never fabricate health.
        assert feed.state.stale is True
        provider.end()
        await asyncio.sleep(0.05)
        await feed.stop()
