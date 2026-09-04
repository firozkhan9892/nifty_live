"""Tests for monitoring models."""

from __future__ import annotations

import datetime

import pytest
from pydantic import ValidationError

from alpha.monitoring.models import (
    AlertSeverity,
    ComponentHealth,
    HealthStatus,
    MonitoringEvent,
    SystemHealthReport,
)


class TestHealthStatus:
    def test_ok_value(self) -> None:
        assert HealthStatus.OK.value == "OK"

    def test_warning_value(self) -> None:
        assert HealthStatus.WARNING.value == "WARNING"

    def test_critical_value(self) -> None:
        assert HealthStatus.CRITICAL.value == "CRITICAL"

    def test_down_value(self) -> None:
        assert HealthStatus.DOWN.value == "DOWN"


class TestAlertSeverity:
    def test_info(self) -> None:
        assert AlertSeverity.INFO.value == "INFO"

    def test_warning(self) -> None:
        assert AlertSeverity.WARNING.value == "WARNING"

    def test_critical(self) -> None:
        assert AlertSeverity.CRITICAL.value == "CRITICAL"


class TestComponentHealth:
    def test_minimal(self) -> None:
        h = ComponentHealth(component_name="broker", status=HealthStatus.OK)
        assert h.component_name == "broker"
        assert h.status == HealthStatus.OK
        assert h.message == ""
        assert isinstance(h.last_check, datetime.datetime)
        assert h.response_time_ms == 0.0
        assert h.metadata == {}

    def test_full(self) -> None:
        ts = datetime.datetime(2024, 1, 1, tzinfo=datetime.timezone.utc)
        h = ComponentHealth(
            component_name="data_pipeline",
            status=HealthStatus.WARNING,
            message="High latency",
            last_check=ts,
            response_time_ms=150.5,
            metadata={"latency_ms": 1200},
        )
        assert h.message == "High latency"
        assert h.response_time_ms == 150.5
        assert h.metadata["latency_ms"] == 1200

    def test_invalid_response_time_negative(self) -> None:
        with pytest.raises(ValidationError):
            ComponentHealth(component_name="t", status=HealthStatus.OK, response_time_ms=-1.0)


class TestSystemHealthReport:
    def test_minimal(self) -> None:
        report = SystemHealthReport(overall_status=HealthStatus.OK)
        assert report.overall_status == HealthStatus.OK
        assert report.components == []
        assert report.warning_count == 0
        assert report.critical_count == 0
        assert report.total_components == 0

    def test_with_components(self) -> None:
        c1 = ComponentHealth(component_name="a", status=HealthStatus.OK)
        c2 = ComponentHealth(component_name="b", status=HealthStatus.WARNING)
        c3 = ComponentHealth(component_name="c", status=HealthStatus.CRITICAL)
        report = SystemHealthReport(
            overall_status=HealthStatus.CRITICAL,
            components=[c1, c2, c3],
            warning_count=1,
            critical_count=1,
            total_components=3,
        )
        assert len(report.components) == 3
        assert report.warning_count == 1
        assert report.critical_count == 1
        assert report.total_components == 3

    def test_generated_at_is_datetime(self) -> None:
        report = SystemHealthReport(overall_status=HealthStatus.OK)
        assert isinstance(report.generated_at, datetime.datetime)


class TestMonitoringEvent:
    def test_minimal(self) -> None:
        event = MonitoringEvent(
            component_name="broker",
            severity=AlertSeverity.CRITICAL,
            message="Broker unreachable",
        )
        assert event.component_name == "broker"
        assert event.severity == AlertSeverity.CRITICAL
        assert event.message == "Broker unreachable"
        assert event.event_id
        assert event.timestamp
        assert event.details == {}

    def test_with_details(self) -> None:
        event = MonitoringEvent(
            component_name="data_pipeline",
            severity=AlertSeverity.WARNING,
            message="High latency",
            details={"latency_ms": 2500, "provider": "nse"},
        )
        assert event.details["latency_ms"] == 2500

    def test_inherits_base_event_fields(self) -> None:
        event = MonitoringEvent(
            component_name="test",
            severity=AlertSeverity.INFO,
            message="info",
            run_id="run_001",
            request_id="req_001",
        )
        assert event.run_id == "run_001"
        assert event.request_id == "req_001"
