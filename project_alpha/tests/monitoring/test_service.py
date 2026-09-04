"""Tests for MonitoringService."""

from __future__ import annotations

from unittest.mock import patch

import pytest

from alpha.infrastructure.config.models import NotificationConfig
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.monitoring.models import AlertSeverity, HealthStatus, MonitoringEvent
from alpha.monitoring.service import MonitoringService
from alpha.notifications.telegram import TelegramNotifier


class TestMonitoringServiceInit:
    def test_create_minimal(self) -> None:
        bus = EventBus()
        notifier = TelegramNotifier()
        service = MonitoringService(event_bus=bus, notifier=notifier)
        assert service._event_bus is bus
        assert service._notifier is notifier

    def test_create_with_config(self) -> None:
        bus = EventBus()
        notifier = TelegramNotifier()
        config = NotificationConfig()
        service = MonitoringService(event_bus=bus, notifier=notifier, config=config)
        assert service._config is config


class TestCollectHealthReport:
    @pytest.mark.asyncio
    async def test_all_ok(self) -> None:
        bus = EventBus()
        notifier = TelegramNotifier()
        app_config = _make_app_config()
        service = MonitoringService(
            event_bus=bus, notifier=notifier, app_config=app_config,
            broker=_healthy_broker(), market_data_provider=_healthy_provider(),
            audit_logger=_healthy_audit_logger(),
        )
        report = await service.collect_health_report()
        assert report.overall_status == HealthStatus.OK
        assert report.critical_count == 0
        assert report.warning_count == 0
        assert report.total_components == 6

    @pytest.mark.asyncio
    async def test_warning_when_ml_pipeline_missing(self) -> None:
        bus = EventBus()
        notifier = TelegramNotifier()
        app_config = _make_app_config()
        service = MonitoringService(
            event_bus=bus, notifier=notifier, app_config=app_config, ml_pipeline=object()
        )
        report = await service.collect_health_report()
        assert report.overall_status == HealthStatus.WARNING
        assert report.warning_count >= 1

    @pytest.mark.asyncio
    async def test_critical_when_no_config(self) -> None:
        bus = EventBus()
        notifier = TelegramNotifier()
        service = MonitoringService(event_bus=bus, notifier=notifier, app_config=None)
        report = await service.collect_health_report()
        assert report.overall_status == HealthStatus.CRITICAL
        assert report.critical_count >= 1

    @pytest.mark.asyncio
    async def test_collect_and_alert_convenience(self) -> None:
        bus = EventBus()
        notifier = TelegramNotifier()
        app_config = _make_app_config()
        service = MonitoringService(event_bus=bus, notifier=notifier, app_config=app_config)
        report = await service.collect_and_alert()
        assert isinstance(report.critical_count, int)

    @pytest.mark.asyncio
    async def test_sends_telegram_when_enabled_and_degraded(self) -> None:
        bus = EventBus()
        enabled_notifier = TelegramNotifier(
            type("TC", (), {"enabled": True, "bot_token": "x", "chat_id": "y", "alert_on_error": True,
                           "alert_on_signal": True, "alert_on_risk_rejection": True,
                           "alert_on_execution": True, "daily_summary_enabled": False})()
        )
        service = MonitoringService(event_bus=bus, notifier=enabled_notifier, app_config=None)
        with patch.object(enabled_notifier, "send_error_alert") as mock_send:
            report = await service.collect_health_report()
            assert report.overall_status != HealthStatus.OK
            mock_send.assert_called_once()


class TestPublishEvent:
    def test_publishes_to_event_bus(self) -> None:
        bus = EventBus()
        notifier = TelegramNotifier()
        service = MonitoringService(event_bus=bus, notifier=notifier)
        received: list[MonitoringEvent] = []

        def handler(event: MonitoringEvent) -> None:
            received.append(event)

        bus.subscribe(MonitoringEvent, handler)
        event = service.publish_event("broker", AlertSeverity.CRITICAL, "Broker down")
        assert len(received) == 1
        assert received[0].component_name == "broker"
        assert received[0].severity == AlertSeverity.CRITICAL
        assert event.event_id == received[0].event_id

    def test_with_details(self) -> None:
        bus = EventBus()
        notifier = TelegramNotifier()
        service = MonitoringService(event_bus=bus, notifier=notifier)
        event = service.publish_event(
            "data", AlertSeverity.WARNING, "High latency", details={"ms": 2000}
        )
        assert event.details == {"ms": 2000}

    def test_returns_event(self) -> None:
        bus = EventBus()
        notifier = TelegramNotifier()
        service = MonitoringService(event_bus=bus, notifier=notifier)
        event = service.publish_event("test", AlertSeverity.INFO, "info")
        assert isinstance(event, MonitoringEvent)


class TestHealthReportContent:
    @pytest.mark.asyncio
    async def test_report_has_all_components(self) -> None:
        bus = EventBus()
        notifier = TelegramNotifier()
        service = MonitoringService(event_bus=bus, notifier=notifier)
        report = await service.collect_health_report()
        names = [c.component_name for c in report.components]
        assert "event_bus" in names
        assert "broker" in names
        assert "market_data" in names
        assert "audit_logger" in names
        assert "config" in names
        assert "ml_pipeline" in names

    def test_aggregate_empty_ok(self) -> None:
        assert MonitoringService._aggregate_status([]) == HealthStatus.OK

    def test_aggregate_worst_wins(self) -> None:
        from alpha.monitoring.models import ComponentHealth

        checks = [
            ComponentHealth(component_name="a", status=HealthStatus.OK),
            ComponentHealth(component_name="b", status=HealthStatus.WARNING),
            ComponentHealth(component_name="c", status=HealthStatus.CRITICAL),
        ]
        assert MonitoringService._aggregate_status(checks) == HealthStatus.CRITICAL

    def test_aggregate_down_over_critical(self) -> None:
        from alpha.monitoring.models import ComponentHealth

        checks = [
            ComponentHealth(component_name="a", status=HealthStatus.CRITICAL),
            ComponentHealth(component_name="b", status=HealthStatus.DOWN),
        ]
        assert MonitoringService._aggregate_status(checks) == HealthStatus.DOWN


# ---------------------------------------------------------------------------
# Helper
# ---------------------------------------------------------------------------


def _make_app_config():
    class System:
        mode = "development"

    class Config:
        system = System()

    return Config()


def _healthy_broker():
    class HB:
        async def health_check(self):
            return True
    return HB()


def _healthy_provider():
    class HP:
        async def health_check(self):
            return True
    return HP()


def _healthy_audit_logger():
    class HAL:
        @staticmethod
        def is_healthy():
            return True
    return HAL()
