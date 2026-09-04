"""Tests for health check implementations."""

from __future__ import annotations

import pytest

from alpha.execution.broker import BrokerAdapter
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.intelligence.market_data.quality import DataQualityStatus
from alpha.intelligence.market_data.realtime_feed import MarketFeedState
from alpha.monitoring.health import (
    audit_logger_health,
    broker_health,
    config_health,
    event_bus_health,
    market_data_health,
    market_feed_health,
    ml_pipeline_health,
)
from alpha.monitoring.models import HealthStatus


class TestEventBusHealth:
    def test_ok_with_subscribers(self) -> None:
        bus = EventBus()
        bus.subscribe(type("E", (), {}), lambda e: None)
        result = event_bus_health(bus)
        assert result.status == HealthStatus.OK
        assert result.metadata.get("subscriber_count", 0) == 1

    def test_ok_empty_bus(self) -> None:
        bus = EventBus()
        result = event_bus_health(bus)
        assert result.status == HealthStatus.OK
        assert result.metadata.get("subscriber_count", 0) == 0


class TestBrokerHealth:
    @pytest.mark.asyncio
    async def test_no_broker_returns_warning(self) -> None:
        result = await broker_health(None)
        assert result.status == HealthStatus.WARNING
        assert "no broker" in result.message.lower()

    @pytest.mark.asyncio
    async def test_broker_returns_ok(self) -> None:
        broker = _make_mock_broker(healthy=True)
        result = await broker_health(broker)
        assert result.status == HealthStatus.OK

    @pytest.mark.asyncio
    async def test_broker_returns_unhealthy(self) -> None:
        broker = _make_mock_broker(healthy=False)
        result = await broker_health(broker)
        assert result.status == HealthStatus.CRITICAL

    @pytest.mark.asyncio
    async def test_broker_raises_exception(self) -> None:
        class FailingBroker:
            async def health_check(self) -> bool:
                raise RuntimeError("Connection refused")

        result = await broker_health(FailingBroker())
        assert result.status == HealthStatus.CRITICAL
        assert "Connection refused" in result.message


class TestMarketDataHealth:
    @pytest.mark.asyncio
    async def test_no_provider_returns_warning(self) -> None:
        result = await market_data_health(None)
        assert result.status == HealthStatus.WARNING

    @pytest.mark.asyncio
    async def test_provider_with_health_check_ok(self) -> None:
        provider = _make_mock_provider(healthy=True)
        result = await market_data_health(provider)
        assert result.status == HealthStatus.OK

    @pytest.mark.asyncio
    async def test_provider_with_health_check_unhealthy(self) -> None:
        provider = _make_mock_provider(healthy=False)
        result = await market_data_health(provider)
        assert result.status == HealthStatus.CRITICAL

    @pytest.mark.asyncio
    async def test_provider_without_health_check(self) -> None:
        provider = object()
        result = await market_data_health(provider)
        assert result.status == HealthStatus.OK


class TestNestedEventLoopRegression:
    """Regression: broker_health and market_data_health must NOT use asyncio.run().

    Previously these functions called ``asyncio.run(coroutine)`` which raised
    ``RuntimeError: cannot run the event loop while another loop is running``
    when invoked from an already-running event loop (e.g. FastAPI handler).
    Now they are native async functions — verify they work inside a running loop.
    """

    @pytest.mark.asyncio
    async def test_broker_health_inside_running_loop(self) -> None:
        broker = _make_mock_broker(healthy=True)
        result = await broker_health(broker)
        assert result.status == HealthStatus.OK

    @pytest.mark.asyncio
    async def test_market_data_health_inside_running_loop(self) -> None:
        provider = _make_mock_provider(healthy=True)
        result = await market_data_health(provider)
        assert result.status == HealthStatus.OK

    @pytest.mark.asyncio
    async def test_collect_health_report_inside_running_loop(self) -> None:
        from alpha.infrastructure.messaging.event_bus import EventBus
        from alpha.monitoring.service import MonitoringService
        from alpha.notifications.telegram import TelegramNotifier

        bus = EventBus()
        notifier = TelegramNotifier()

        class System:
            mode = "development"

        class Cfg:
            system = System()

        service = MonitoringService(
            event_bus=bus, notifier=notifier, app_config=Cfg(),
            broker=_make_mock_broker(healthy=True),
            market_data_provider=_make_mock_provider(healthy=True),
        )
        report = await service.collect_health_report()
        assert report.overall_status != HealthStatus.CRITICAL


class TestAuditLoggerHealth:
    def test_no_logger_returns_warning(self) -> None:
        result = audit_logger_health(None)
        assert result.status == HealthStatus.WARNING

    def test_logger_with_is_healthy(self) -> None:
        class HealthyLogger:
            @staticmethod
            def is_healthy() -> bool:
                return True

        result = audit_logger_health(HealthyLogger())
        assert result.status == HealthStatus.OK

    def test_logger_is_healthy_returns_false(self) -> None:
        class UnhealthyLogger:
            @staticmethod
            def is_healthy() -> bool:
                return False

        result = audit_logger_health(UnhealthyLogger())
        assert result.status == HealthStatus.CRITICAL

    def test_logger_without_is_healthy(self) -> None:
        result = audit_logger_health(object())
        assert result.status == HealthStatus.OK

    def test_is_healthy_raises(self) -> None:
        class BrokenLogger:
            @staticmethod
            def is_healthy() -> bool:
                raise RuntimeError("IO error")

        result = audit_logger_health(BrokenLogger())
        assert result.status == HealthStatus.CRITICAL


class TestMarketFeedHealth:
    def test_no_feed_returns_warning(self) -> None:
        result = market_feed_health(None)
        assert result.status == HealthStatus.WARNING
        assert "no real-time market feed configured" in result.message.lower()

    def test_healthy_feed_returns_ok(self) -> None:
        feed = _make_feed(stale=False, connected=True, provider_health="ok")
        result = market_feed_health(feed)
        assert result.status == HealthStatus.OK
        assert result.metadata["connected"] is True
        assert result.metadata["stale"] is False

    def test_stale_feed_returns_critical(self) -> None:
        feed = _make_feed(stale=True, connected=True, provider_health="ok")
        result = market_feed_health(feed)
        assert result.status == HealthStatus.CRITICAL
        assert "stale" in result.message.lower()

    def test_disconnected_feed_returns_critical(self) -> None:
        feed = _make_feed(stale=True, connected=False, provider_health="down")
        result = market_feed_health(feed)
        assert result.status == HealthStatus.CRITICAL

    def test_unsupported_provider_returns_warning(self) -> None:
        feed = _make_feed(stale=True, connected=False, provider_health="unsupported")
        result = market_feed_health(feed)
        assert result.status == HealthStatus.WARNING
        assert "does not support streaming" in result.message

    def test_state_accessor_raises_returns_critical(self) -> None:
        class BrokenFeed:
            @property
            def state(self) -> object:
                raise RuntimeError("state broken")

        result = market_feed_health(BrokenFeed())
        assert result.status == HealthStatus.CRITICAL
        assert "state broken" in result.message


class TestConfigHealth:
    def test_no_config_returns_critical(self) -> None:
        result = config_health(None)
        assert result.status == HealthStatus.CRITICAL

    def test_config_with_system_mode(self) -> None:
        config = _make_config(mode_val="production")
        result = config_health(config)
        assert result.status == HealthStatus.OK
        assert "production" in result.message

    def test_config_without_system(self) -> None:
        config = object()
        result = config_health(config)
        assert result.status == HealthStatus.OK


class TestMLPipelineHealth:
    def test_no_pipeline(self) -> None:
        result = ml_pipeline_health(None)
        assert result.status == HealthStatus.OK
        assert "not configured" in result.message

    def test_pipeline_with_config_enabled(self) -> None:
        pipeline = _make_ml_pipeline(enabled_val=True, model_type_val="majority_class")
        result = ml_pipeline_health(pipeline)
        assert result.status == HealthStatus.OK
        assert "enabled=True" in result.message

    def test_pipeline_with_config_disabled(self) -> None:
        pipeline = _make_ml_pipeline(enabled_val=False, model_type_val="mean_return")
        result = ml_pipeline_health(pipeline)
        assert result.status == HealthStatus.OK
        assert "enabled=False" in result.message

    def test_pipeline_without_config(self) -> None:
        pipeline = object()
        result = ml_pipeline_health(pipeline)
        assert result.status == HealthStatus.WARNING

    def test_pipeline_config_raises(self) -> None:
        class BrokenPipeline:
            @property
            def config(self) -> object:
                raise RuntimeError("Config load failed")

        result = ml_pipeline_health(BrokenPipeline())
        assert result.status == HealthStatus.CRITICAL


# ---------------------------------------------------------------------------
# Test helpers
# ---------------------------------------------------------------------------


def _make_mock_broker(healthy: bool):
    class MockBroker(BrokerAdapter):
        async def submit_order(self, request):
            raise NotImplementedError

        async def cancel_order(self, client_order_id):
            raise NotImplementedError

        async def get_order_status(self, client_order_id):
            raise NotImplementedError

        async def health_check(self) -> bool:
            return healthy

    return MockBroker()


def _make_mock_provider(healthy: bool):
    class MockProvider:
        async def health_check(self) -> bool:
            return healthy

    return MockProvider()


def _make_config(mode_val: str = "development"):
    class System:
        mode = mode_val

    class Config:
        system = System()

    return Config()


def _make_ml_pipeline(enabled_val: bool = True, model_type_val: str = "majority_class"):
    class Config:
        enabled = enabled_val
        model_type = model_type_val

    class Pipeline:
        config = Config()

    return Pipeline()


def _make_feed(*, stale: bool, connected: bool, provider_health: str) -> object:
    state = MarketFeedState(
        provider_name="FakeProvider",
        current_provider="FakeProvider",
        provider_health=provider_health,
        connected=connected,
        running=True,
        stale=stale,
        quality=DataQualityStatus(feed_connected=connected, stale=stale),
    )

    class Feed:
        pass

    Feed.state = state
    return Feed()
