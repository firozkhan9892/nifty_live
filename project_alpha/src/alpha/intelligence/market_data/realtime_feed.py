"""Real-time market data feed.

Wires a :class:`MarketDataProvider` streaming feed through the data-quality
gates and :class:`CandleEngine`, publishes normalized ticks and completed
candles on the event bus, tracks latency, and exposes a serialisable
:class:`MarketFeedState` for monitoring and evidence.

Safety contract:
    - Only *completed* candles are ever published as ``candle`` events.
      Incomplete (forming) candles are exposed via state but never emitted,
      so strategies cannot act on unfinished bars.
    - The feed never silently consumes stale data: staleness is tracked and
      surfaced through ``state.stale``, ``SystemHealthEvent``, and evidence.
    - Fallback providers (yfinance / CSV) are tolerated: the feed reports the
      active provider name and marks streaming as unsupported rather than
      fabricating data.
"""

from __future__ import annotations

import asyncio
import datetime
from collections.abc import AsyncIterator
from typing import Any

from pydantic import BaseModel, Field

from alpha.common.events import SystemHealthEvent
from alpha.common.utils import utc_now
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.intelligence.market_data.candle_engine import CandleEngine
from alpha.intelligence.market_data.models import Candle, Tick, TimeFrame
from alpha.intelligence.market_data.provider import MarketDataProvider
from alpha.intelligence.market_data.quality import (
    DataQualityStatus,
    FeedLatency,
    LatencyTracker,
    TickQualityGate,
)
from alpha.intelligence.market_data.service import MarketDataEvent, candle_to_dict
from alpha.intelligence.market_data.session import MarketSession

logger = get_logger(__name__)

_WATCH_INTERVAL_SECONDS = 0.5


def _utc_naive_now() -> datetime.datetime:
    return utc_now().replace(tzinfo=None)


class MarketFeedState(BaseModel):
    """Serialisable snapshot of the real-time feed for monitoring/evidence."""

    provider_name: str = Field(default="", description="Provider class name")
    current_provider: str = Field(default="", description="Active provider identifier")
    provider_health: str = Field(
        default="unknown", description="ok | degraded | down | unsupported"
    )
    connected: bool = Field(default=False, description="Streaming connection active")
    running: bool = Field(default=False, description="Feed task running")
    session_state: str = Field(
        default="unknown", description="pre_market | open | post_market | closed"
    )
    stale: bool = Field(default=True, description="No fresh tick within the stale window")
    reconnect_count: int = Field(default=0, description="WebSocket reconnects observed")
    last_ws_error: str = Field(default="", description="Most recent websocket error text")
    last_tick: dict[str, Any] | None = Field(
        default=None, description="Most recent normalized tick"
    )
    last_candle: dict[str, Any] | None = Field(
        default=None, description="Most recent completed candle"
    )
    quality: DataQualityStatus = Field(default_factory=DataQualityStatus)
    latency: FeedLatency = Field(default_factory=FeedLatency)
    updated_at: datetime.datetime | None = Field(default=None)


class RealtimeFeed:
    """Orchestrates a provider tick stream into normalized events and state.

    Args:
        provider: Any :class:`MarketDataProvider` (Angel One, yfinance, CSV).
        event_bus: Shared event bus for ``MarketDataEvent`` / ``SystemHealthEvent``.
        config: Application config (feed settings read from ``data.feed``).
        session: Market session calendar (reuses the existing MarketSession).
        audit_logger: Optional audit logger for market-data evidence records.
        run_id: Correlation run identifier.
        request_id: Correlation request identifier.
        stale_after_seconds: Overrides ``config.data.feed.stale_after_seconds``.
        max_price_jump_pct: Overrides ``config.data.feed.max_price_jump_pct``.
        max_clock_skew_seconds: Overrides ``config.data.feed.max_clock_skew_seconds``.
        clock_stale_seconds: Overrides ``config.data.feed.clock_stale_seconds``.
    """

    def __init__(
        self,
        provider: MarketDataProvider,
        event_bus: EventBus,
        config: AlphaConfig | None = None,
        session: MarketSession | None = None,
        audit_logger: Any = None,
        evidence_journal: Any = None,
        run_id: str = "",
        request_id: str = "",
        stale_after_seconds: float | None = None,
        max_price_jump_pct: float | None = None,
        max_clock_skew_seconds: float | None = None,
        clock_stale_seconds: float | None = None,
    ) -> None:
        self._provider = provider
        self._event_bus = event_bus
        self._config = config
        self._session = session or MarketSession()
        self._audit_logger = audit_logger
        self._evidence_journal = evidence_journal
        self._run_id = run_id
        self._request_id = request_id

        feed_cfg = config.data.feed if config is not None else None
        self._stale_after_seconds = (
            stale_after_seconds
            if stale_after_seconds is not None
            else (feed_cfg.stale_after_seconds if feed_cfg is not None else 5.0)
        )
        self._max_price_jump_pct = (
            max_price_jump_pct
            if max_price_jump_pct is not None
            else (feed_cfg.max_price_jump_pct if feed_cfg is not None else 1.5)
        )
        self._max_clock_skew_seconds = (
            max_clock_skew_seconds
            if max_clock_skew_seconds is not None
            else (feed_cfg.max_clock_skew_seconds if feed_cfg is not None else 5.0)
        )
        self._clock_stale_seconds = (
            clock_stale_seconds
            if clock_stale_seconds is not None
            else (feed_cfg.clock_stale_seconds if feed_cfg is not None else 30.0)
        )
        emit_timeframes = feed_cfg.emit_timeframes if feed_cfg is not None else ["1m", "5m", "15m"]
        intervals = [TimeFrame(tf) for tf in emit_timeframes if TimeFrame(tf) is not TimeFrame.TICK]

        self._gate = TickQualityGate(
            stale_after_seconds=self._stale_after_seconds,
            max_price_jump_pct=self._max_price_jump_pct,
            max_clock_skew_seconds=self._max_clock_skew_seconds,
            clock_stale_seconds=self._clock_stale_seconds,
        )
        self._latency = LatencyTracker()
        self._engine = CandleEngine(intervals=intervals, on_candle=self._on_candle)

        self._instruments: list[str] = []
        self._exchange: str = "NSE"
        self._running = False
        self._connected = False
        self._last_error = ""
        self._last_stale: bool | None = None
        self._last_gap_counts: dict[str, int] = {}

        self._task: asyncio.Task | None = None
        self._watcher_task: asyncio.Task | None = None

        self._state = MarketFeedState(provider_name=type(self._provider).__name__)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def start(self, instruments: list[str], exchange: str = "NSE") -> None:
        """Subscribe to the provider stream and begin processing ticks."""
        if self._running:
            return
        self._instruments = list(instruments)
        self._exchange = exchange.upper()
        self._running = True
        self._state.running = True
        self._state.provider_name = type(self._provider).__name__
        self._state.current_provider = self._state.provider_name
        self._state.session_state = self._session_state()
        self._state.updated_at = _utc_naive_now()

        logger.info(
            "Market data feed starting",
            provider=self._state.provider_name,
            instruments=self._instruments,
            exchange=self._exchange,
        )
        self._task = asyncio.create_task(self._consume())
        self._watcher_task = asyncio.create_task(self._watcher())

    async def stop(self) -> None:
        """Gracefully shut the feed down: cancel tasks, unsubscribe, close."""
        if not self._running and self._task is None and self._watcher_task is None:
            return
        self._running = False

        for task in (self._task, self._watcher_task):
            if task is not None and not task.done():
                task.cancel()
        for task in (self._task, self._watcher_task):
            if task is not None:
                try:
                    await task
                except (asyncio.CancelledError, Exception):
                    pass
        self._task = None
        self._watcher_task = None

        if self._instruments:
            try:
                await self._provider.unsubscribe_ticks(self._instruments, self._exchange)
            except Exception:
                logger.debug("Unsubscribe during feed shutdown ignored", exc_info=True)

        close = getattr(self._provider, "close", None)
        if close is not None:
            try:
                await close()
            except Exception:
                logger.exception("Failed to close market data provider")

        now = _utc_naive_now()
        self._connected = False
        self._state.running = False
        self._state.connected = False
        self._state.stale = True
        self._state.updated_at = now
        self._quality_state().mark_feed_disconnected(now)
        logger.info("Market data feed stopped")

    def is_stale(self) -> bool:
        """True when the feed has no fresh data and must not drive decisions."""
        return self._state.stale

    @property
    def state(self) -> MarketFeedState:
        """Current feed snapshot (serialisable)."""
        self._refresh_state()
        return self._state

    @property
    def candle_engine(self) -> CandleEngine:
        """Expose the candle engine (read access for tests/inspection)."""
        return self._engine

    @property
    def evidence_journal(self) -> Any:
        """Evidence journal wired to receive market-data evidence."""
        return self._evidence_journal

    @evidence_journal.setter
    def evidence_journal(self, journal: Any) -> None:
        self._evidence_journal = journal

    def evidence_payload(
        self,
        candle: Candle,
        *,
        market_ts: datetime.datetime | None = None,
        received_ts: datetime.datetime | None = None,
    ) -> dict[str, Any]:
        """Evidence bundle required by the EvidenceEngine for a candle."""
        now = _utc_naive_now()
        latency = self._latency.snapshot()
        return {
            "market_source": self._state.current_provider,
            "market_timestamp": (market_ts or candle.timestamp).isoformat(),
            "received_timestamp": (received_ts or now).isoformat(),
            "decision_timestamp": (latency.decision_timestamp or now).isoformat(),
            "latency_ms": latency.feed_latency_ms,
            "processing_latency_ms": latency.processing_latency_ms,
            "timeframe": candle.interval.value,
            "candle_completion": bool(candle.is_complete),
            "data_quality": self._quality_state().summary(),
        }

    # ------------------------------------------------------------------
    # Stream consumption
    # ------------------------------------------------------------------

    async def _consume(self) -> None:
        try:
            stream: AsyncIterator[Tick] = await self._provider.subscribe_ticks(
                self._instruments, self._exchange
            )
            async for tick in stream:
                self._handle_tick(tick)
        except asyncio.CancelledError:
            raise
        except NotImplementedError:
            self._provider_unsupported()
        except Exception as exc:
            self._last_error = str(exc)
            now = _utc_naive_now()
            self._connected = False
            self._state.provider_health = "down"
            self._state.last_ws_error = str(exc)
            self._quality_state().mark_feed_disconnected(now)
            self._state.stale = True
            self._publish_status_event()
            logger.error("Market data stream ended unexpectedly", error=str(exc))
        finally:
            self._running = False

    def _handle_tick(self, tick: Tick) -> None:
        now = _utc_naive_now()
        market_ts = tick.exchange_timestamp or tick.timestamp
        self._connected = True
        self._state.connected = True

        report = self._gate.evaluate(tick, now=now)
        self._quality_state().update_from_report(
            report,
            market_ts=market_ts,
            received_ts=now,
            processed_ts=now,
        )
        self._latency.record(market=market_ts, received=now, processed=now)
        self._state.latency = self._latency.snapshot()

        if not report.accepted:
            return

        completed = self._engine.on_tick(tick)

        # Surface missing-interval detections from the candle engine.
        gap_now = self._engine.gap_count(tick.instrument)
        gap_before = self._last_gap_counts.get(tick.instrument, 0)
        if gap_now > gap_before:
            self._quality_state().missing_intervals += gap_now - gap_before
        self._last_gap_counts[tick.instrument] = gap_now

        self._state.last_tick = tick.model_dump()
        self._state.updated_at = now

        tick_payload = tick.model_dump()
        tick_payload["received_at"] = now.isoformat()
        tick_payload["latency_ms"] = self._latency.feed_latency_ms()
        tick_payload["quality"] = self._quality_state().summary()
        self._publish_data_event("tick", tick_payload)

        if report.price_jump_pct is not None:
            logger.warning(
                "Abnormal price jump detected",
                instrument=tick.instrument,
                jump_pct=round(report.price_jump_pct, 3),
            )

        for candle in completed:
            self._emit_candle(candle, market_ts=market_ts, received_ts=now)

    def _emit_candle(
        self,
        candle: Candle,
        *,
        market_ts: datetime.datetime,
        received_ts: datetime.datetime,
    ) -> None:
        """Publish a completed candle with evidence and record it."""
        self._latency.stamp_decision(_utc_naive_now())
        self._state.last_candle = candle_to_dict(candle)
        self._state.latency = self._latency.snapshot()
        self._state.updated_at = _utc_naive_now()

        evidence = self.evidence_payload(
            candle, market_ts=market_ts, received_ts=received_ts
        )
        payload = candle_to_dict(candle)
        payload["evidence"] = evidence
        self._publish_data_event("candle", payload)
        self._audit_record(candle, evidence)
        self._journal_record(candle, evidence)

    def _journal_record(self, candle: Candle, evidence: dict[str, Any]) -> None:
        if self._evidence_journal is None:
            return
        try:
            self._evidence_journal.record_market_data(candle.instrument, evidence)
        except Exception:
            logger.exception("Failed to record market data evidence in journal")

    def _on_candle(self, candle: Candle) -> None:
        """CandleEngine completion callback (candles are re-emitted in _emit_candle)."""

    # ------------------------------------------------------------------
    # Watcher / staleness
    # ------------------------------------------------------------------

    async def _watcher(self) -> None:
        try:
            while True:
                await asyncio.sleep(_WATCH_INTERVAL_SECONDS)
                self._refresh_state()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.error("Market feed watcher error", error=str(exc))

    def _refresh_state(self) -> None:
        now = _utc_naive_now()

        # Sync connection state with providers that expose it (Angel One).
        is_connected = getattr(self._provider, "is_connected", None)
        if callable(is_connected):
            try:
                connected = bool(is_connected())
                if connected != self._connected:
                    self._connected = connected
            except Exception:
                pass
        reconnect_count = getattr(self._provider, "reconnect_count", None)
        if callable(reconnect_count):
            try:
                self._state.reconnect_count = int(reconnect_count())
            except Exception:
                pass
        last_ws_error = getattr(self._provider, "last_ws_error", None)
        if isinstance(last_ws_error, str):
            self._state.last_ws_error = last_ws_error

        stale = self._compute_stale(now)
        self._quality_state().mark_stale(stale, now)
        self._state.stale = stale
        self._state.session_state = self._session_state()
        self._state.updated_at = now
        if self._connected:
            self._state.provider_health = "ok"
        elif self._state.provider_health == "unknown":
            self._state.provider_health = "unknown"

        if stale != self._last_stale:
            self._last_stale = stale
            self._publish_status_event()

    def _compute_stale(self, now: datetime.datetime) -> bool:
        if not self._connected:
            return True
        # P0-#11 no-heartbeat: staleness is driven by the last *accepted*
        # (valid) tick — the feed heartbeat — not by raw bytes on the wire.
        # A connected provider delivering only rejected ticks stays stale.
        heartbeat = self._state.quality.last_valid_tick_timestamp
        if heartbeat is None:
            return True
        age = (now - heartbeat).total_seconds()
        return age > self._stale_after_seconds

    def _session_state(self) -> str:
        now = _utc_naive_now()
        if self._session.is_pre_market(now):
            return "pre_market"
        if self._session.is_market_open(now):
            return "open"
        if self._session.is_post_market(now):
            return "post_market"
        return "closed"

    # ------------------------------------------------------------------
    # Emit helpers
    # ------------------------------------------------------------------

    def _publish_data_event(self, data_type: str, payload: dict[str, Any]) -> None:
        event = MarketDataEvent(
            run_id=self._run_id,
            request_id=self._request_id,
            instrument=str(payload.get("instrument", "")),
            data_type=data_type,
            payload=payload,
        )
        try:
            self._event_bus.publish(event)
        except Exception:
            logger.exception("Failed to publish market data event")

    def _publish_status_event(self) -> None:
        status = "OK" if (self._connected and not self._state.stale) else "WARNING"
        try:
            self._event_bus.publish(
                SystemHealthEvent(
                    run_id=self._run_id,
                    request_id=self._request_id,
                    component_name="market_feed",
                    status=status,
                    message=(
                        "Market feed healthy" if status == "OK" else "Market feed degraded or stale"
                    ),
                    metadata={
                        "provider": self._state.provider_name,
                        "stale": self._state.stale,
                        "connected": self._connected,
                        "reconnect_count": self._state.reconnect_count,
                        **self._quality_state().summary(),
                    },
                )
            )
        except Exception:
            logger.exception("Failed to publish market feed status event")

    def _audit_record(self, candle: Candle, evidence: dict[str, Any]) -> None:
        if self._audit_logger is None:
            return
        try:
            self._audit_logger.record(
                "market_data_candle",
                request_id=self._request_id,
                instrument=candle.instrument,
                timeframe=candle.interval.value,
                **evidence,
            )
        except Exception:
            logger.exception("Failed to write market data evidence record")

    def _provider_unsupported(self) -> None:
        """The provider does not support streaming (fallback provider)."""
        self._connected = False
        self._state.connected = False
        self._state.provider_health = "unsupported"
        self._state.stale = True
        self._state.last_ws_error = "Streaming not supported by provider"
        now = _utc_naive_now()
        self._quality_state().mark_feed_disconnected(now)
        self._state.updated_at = now
        self._publish_status_event()
        logger.warning(
            "Market data provider does not support streaming — feed inactive",
            provider=self._state.provider_name,
        )

    def _quality_state(self) -> DataQualityStatus:
        return self._state.quality
