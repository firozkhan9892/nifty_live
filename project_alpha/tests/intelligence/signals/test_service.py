"""Tests for the signal service."""

import datetime

import pytest

from alpha.common.events import SignalEvent
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.intelligence.market_data.models import Candle, TimeFrame
from alpha.intelligence.signals.base import SignalStrategy, StrategyMeta
from alpha.intelligence.signals.exceptions import StrategyConfigError
from alpha.intelligence.signals.scoring import (
    ReasonCode,
    ScoredSignal,
    SignalDirection,
)
from alpha.intelligence.signals.service import SignalService

# ---------------------------------------------------------------------------
# Mock strategy
# ---------------------------------------------------------------------------


class MockBullishStrategy(SignalStrategy):
    """Always returns a bullish signal."""

    @property
    def meta(self) -> StrategyMeta:
        return StrategyMeta(
            strategy_id="mock_bullish_v1",
            name="Mock Bullish",
            description="Always bullish for testing",
            required_lookback=1,
        )

    async def generate_signal(
        self, candles: list[Candle], run_id: str = "", request_id: str = ""
    ) -> ScoredSignal | None:
        return ScoredSignal(
            strategy_id=self.meta.strategy_id,
            instrument=candles[-1].instrument if candles else "NIFTY",
            direction=SignalDirection.BULLISH,
            confidence=85.0,
            reason_code=ReasonCode.EMA_BULLISH_CROSS,
            reason="Mock bullish signal",
            quantity=10,
        )


class MockNoSignalStrategy(SignalStrategy):
    """Always returns None (no opinion)."""

    @property
    def meta(self) -> StrategyMeta:
        return StrategyMeta(
            strategy_id="mock_none_v1",
            name="Mock None",
            description="Never has an opinion",
            required_lookback=1,
        )

    async def generate_signal(
        self, candles: list[Candle], run_id: str = "", request_id: str = ""
    ) -> ScoredSignal | None:
        return None


class MockWeakSignalStrategy(SignalStrategy):
    """Returns a low-confidence signal that should be rejected."""

    @property
    def meta(self) -> StrategyMeta:
        return StrategyMeta(
            strategy_id="mock_weak_v1",
            name="Mock Weak",
            description="Returns weak signals",
            required_lookback=1,
        )

    async def generate_signal(
        self, candles: list[Candle], run_id: str = "", request_id: str = ""
    ) -> ScoredSignal | None:
        return ScoredSignal(
            strategy_id=self.meta.strategy_id,
            instrument=candles[-1].instrument if candles else "NIFTY",
            direction=SignalDirection.BULLISH,
            confidence=10.0,
            reason_code=ReasonCode.WEAK_SIGNAL,
            reason="Too weak",
            quantity=0,
        )


class MockErrorStrategy(SignalStrategy):
    """Raises an exception during signal generation."""

    @property
    def meta(self) -> StrategyMeta:
        return StrategyMeta(
            strategy_id="mock_error_v1",
            name="Mock Error",
            description="Always raises",
            required_lookback=1,
        )

    async def generate_signal(
        self, candles: list[Candle], run_id: str = "", request_id: str = ""
    ) -> ScoredSignal | None:
        raise ValueError("Simulated error")


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def event_bus():
    return EventBus()


@pytest.fixture
def audit_logger(tmp_path):
    return AuditLogger(audit_dir=str(tmp_path / "audit"))


@pytest.fixture
def candles():
    return [
        Candle(
            instrument="NIFTY",
            interval=TimeFrame.D1,
            open=100.0,
            high=101.0,
            low=99.0,
            close=100.5,
            volume=100000,
            timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
            is_complete=True,
        )
    ]


@pytest.fixture
def service(event_bus, audit_logger):
    return SignalService(
        strategies=[MockBullishStrategy(), MockNoSignalStrategy()],
        event_bus=event_bus,
        audit_logger=audit_logger,
        run_id="test-run",
    )


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestSignalServiceInit:
    def test_empty_strategies_raises(self, event_bus, audit_logger):
        with pytest.raises(StrategyConfigError, match="At least one strategy"):
            SignalService(strategies=[], event_bus=event_bus, audit_logger=audit_logger)


class TestSignalServiceEvaluate:
    async def test_generates_signal_from_bullish_strategy(self, service, candles, event_bus):
        published = []
        event_bus.subscribe(SignalEvent, lambda e: published.append(e))

        result = await service.evaluate(candles, "NIFTY", "1d", request_id="req-001")

        assert len(result) == 1
        assert result[0].strategy_id == "mock_bullish_v1"
        assert result[0].action.value == "BUY"
        assert result[0].confidence == 0.85
        assert len(published) == 1

    async def test_no_signal_strategy_does_not_publish(self, service, candles, event_bus):
        # Only the no-signal strategy
        svc = SignalService(
            strategies=[MockNoSignalStrategy()],
            event_bus=event_bus,
            audit_logger=service._audit,
            run_id="test-run",
        )
        published = []
        event_bus.subscribe(SignalEvent, lambda e: published.append(e))

        result = await svc.evaluate(candles, "NIFTY", "1d")

        assert len(result) == 0
        assert len(published) == 0

    async def test_weak_signal_is_rejected(self, candles, event_bus, audit_logger):
        svc = SignalService(
            strategies=[MockWeakSignalStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
        )
        published = []
        event_bus.subscribe(SignalEvent, lambda e: published.append(e))

        result = await svc.evaluate(candles, "NIFTY", "1d")

        assert len(result) == 1
        assert result[0].rejected is True
        assert result[0].rejection_reason == "confidence_below_threshold"
        assert len(published) == 1

    async def test_strategy_error_is_handled(self, candles, event_bus, audit_logger):
        svc = SignalService(
            strategies=[MockErrorStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
        )
        published = []
        event_bus.subscribe(SignalEvent, lambda e: published.append(e))

        result = await svc.evaluate(candles, "NIFTY", "1d")

        assert len(result) == 0  # Error should be caught and logged, not crash

    async def test_multiple_strategies(self, candles, event_bus, audit_logger):
        class MockBullishV2(MockBullishStrategy):
            @property
            def meta(self) -> StrategyMeta:
                return StrategyMeta(
                    strategy_id="mock_bullish_v2",
                    name="Mock Bullish 2",
                    description="Another bullish strategy",
                    required_lookback=1,
                )

        svc = SignalService(
            strategies=[MockBullishStrategy(), MockBullishV2()],
            event_bus=event_bus,
            audit_logger=audit_logger,
        )
        result = await svc.evaluate(candles, "NIFTY", "1d")
        assert len(result) == 2

    async def test_strategy_ids_filter_runs_only_selected(
        self, candles, event_bus, audit_logger
    ):
        svc = SignalService(
            strategies=[MockBullishStrategy(), MockNoSignalStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
        )
        result = await svc.evaluate(
            candles, "NIFTY", "1d", strategy_ids={"mock_bullish_v1"}
        )
        assert [s.strategy_id for s in result] == ["mock_bullish_v1"]

    async def test_strategy_ids_filter_empty_returns_no_signals(
        self, candles, event_bus, audit_logger
    ):
        svc = SignalService(
            strategies=[MockBullishStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
        )
        result = await svc.evaluate(candles, "NIFTY", "1d", strategy_ids={"nope_v1"})
        assert len(result) == 0


class TestSignalServiceAudit:
    async def test_audit_log_written_for_generated_signal(self, service, candles):
        await service.evaluate(candles, "NIFTY", "1d", request_id="req-audit")
        entries = service._audit.read_entries()
        signal_entries = [e for e in entries if e["event_type"] == "signal_generated"]
        assert len(signal_entries) >= 1
        assert signal_entries[0]["strategy_id"] == "mock_bullish_v1"

    async def test_audit_log_not_written_when_no_signal(self, event_bus, audit_logger, candles):
        svc = SignalService(
            strategies=[MockNoSignalStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
        )
        await svc.evaluate(candles, "NIFTY", "1d")
        entries = svc._audit.read_entries()
        signal_entries = [e for e in entries if e["event_type"] == "signal_generated"]
        assert len(signal_entries) == 0

    async def test_audit_log_written_for_rejected_signal(self, event_bus, audit_logger, candles):
        svc = SignalService(
            strategies=[MockWeakSignalStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
        )
        await svc.evaluate(candles, "NIFTY", "1d")
        entries = svc._audit.read_entries()
        signal_entries = [e for e in entries if e["event_type"] == "signal_generated"]
        assert len(signal_entries) == 1
        assert signal_entries[0]["strategy_id"] == "mock_weak_v1"


class TestSignalServiceDedup:
    async def test_duplicate_signal_suppressed_within_cooldown(
        self, event_bus, audit_logger, candles
    ):
        svc = SignalService(
            strategies=[MockBullishStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
            dedup_cooldown_minutes=60,
        )
        first = await svc.evaluate(candles, "NIFTY", "1d")
        second = await svc.evaluate(candles, "NIFTY", "1d")

        assert len(first) == 1
        assert first[0].rejected is False
        assert len(second) == 1
        assert second[0].rejected is True
        assert second[0].rejection_reason == "dedup_cooldown"

    async def test_dedup_does_not_suppress_different_instrument(
        self, event_bus, audit_logger, candles
    ):
        svc = SignalService(
            strategies=[MockBullishStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
            dedup_cooldown_minutes=60,
        )
        await svc.evaluate(candles, "NIFTY", "1d")
        other_candles = [c.model_copy(update={"instrument": "BANKNIFTY"}) for c in candles]
        result = await svc.evaluate(other_candles, "BANKNIFTY", "1d")
        assert len(result) == 1
        assert result[0].rejected is False

    async def test_dedup_disabled_when_cooldown_zero(
        self, event_bus, audit_logger, candles
    ):
        svc = SignalService(
            strategies=[MockBullishStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
            dedup_cooldown_minutes=0,
        )
        await svc.evaluate(candles, "NIFTY", "1d")
        second = await svc.evaluate(candles, "NIFTY", "1d")
        assert second[0].rejected is False

    async def test_dedup_reset_allows_new_signal(
        self, event_bus, audit_logger, candles
    ):
        svc = SignalService(
            strategies=[MockBullishStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
            dedup_cooldown_minutes=60,
        )
        await svc.evaluate(candles, "NIFTY", "1d")
        svc.reset_dedup()
        second = await svc.evaluate(candles, "NIFTY", "1d")
        assert len(second) == 1
        assert second[0].rejected is False


class TestSignalServiceManagement:
    def test_enabled_strategies(self, service):
        meta_map = service.enabled_strategies
        assert "mock_bullish_v1" in meta_map
        assert "mock_none_v1" in meta_map

    def test_disable_strategy(self, service):
        service.disable_strategy("mock_none_v1")
        assert "mock_none_v1" not in service.enabled_strategies

    def test_add_strategy(self, service):
        service.add_strategy(MockBullishStrategy())
        assert "mock_bullish_v1" in service.enabled_strategies


class TestSignalServiceEventProperties:
    async def test_signal_event_has_run_id(self, service, candles, event_bus):
        published = []
        event_bus.subscribe(SignalEvent, lambda e: published.append(e))
        await service.evaluate(candles, "NIFTY", "1d", request_id="req-prop")
        assert len(published) == 1
        assert published[0].run_id == "test-run"
        assert published[0].request_id == "req-prop"

    async def test_signal_event_metadata(self, service, candles, event_bus):
        published = []
        event_bus.subscribe(SignalEvent, lambda e: published.append(e))
        await service.evaluate(candles, "NIFTY", "1d", request_id="req-md")
        assert len(published) == 1
        meta = published[0].metadata
        assert meta.get("reason_code") == "ema_bullish_cross"
        assert meta.get("direction") == "BULLISH"
