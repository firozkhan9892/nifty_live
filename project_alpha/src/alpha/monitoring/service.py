"""Monitoring Service — collects health reports, publishes events,
and triggers Telegram alerts on WARNING/CRITICAL thresholds.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from alpha.common.utils import utc_now
from alpha.infrastructure.config.models import NotificationConfig
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.monitoring.health import (
    audit_logger_health,
    broker_health,
    config_health,
    event_bus_health,
    market_data_health,
    market_feed_health,
    ml_pipeline_health,
)
from alpha.monitoring.models import (
    AlertSeverity,
    ComponentHealth,
    HealthStatus,
    MonitoringEvent,
    SystemHealthReport,
)
from alpha.notifications.formatting import format_error_alert
from alpha.notifications.telegram import TelegramNotifier

logger = logging.getLogger(__name__)


class MonitoringService:
    """Central monitoring service.

    Collects health snapshots from all registered components, publishes
    MonitoringEvents on WARNING/CRITICAL state, and sends Telegram alerts
    for high-severity issues.

    Usage:
        service = MonitoringService(event_bus, notifier, config)
        report = service.collect_health_report()
        service.publish_event("broker", AlertSeverity.CRITICAL, "Broker unreachable")
    """

    def __init__(
        self,
        event_bus: EventBus,
        notifier: TelegramNotifier,
        config: NotificationConfig | None = None,
        broker: Any = None,
        market_data_provider: Any = None,
        market_feed: Any = None,
        audit_logger: Any = None,
        app_config: Any = None,
        ml_pipeline: Any = None,
    ) -> None:
        self._event_bus = event_bus
        self._notifier = notifier
        self._config = config or NotificationConfig()
        self._broker = broker
        self._market_data_provider = market_data_provider
        self._market_feed = market_feed
        self._audit_logger = audit_logger
        self._app_config = app_config
        self._ml_pipeline = ml_pipeline

    async def collect_health_report(self) -> SystemHealthReport:
        """Run all health checks and return an aggregate report (async).

        This is the primary entry-point used when an event loop is already
        running (FastAPI, async runner cycle, etc.).
        """
        return await self._collect_report()

    def collect_health_report_sync(self) -> SystemHealthReport:
        """Run all health checks and return an aggregate report (sync).

        Used from CLI or other synchronous contexts where no event loop is
        running.  Internally creates a temporary loop to run the async
        helpers.
        """
        loop: asyncio.AbstractEventLoop | None = None
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            pass

        if loop is not None and loop.is_running():
            raise RuntimeError(
                "collect_health_report_sync() cannot be called from within "
                "a running event loop — use collect_health_report() instead"
            )

        return asyncio.run(self._collect_report())

    # Keep collect_and_alert pointing at the async version for backward compat
    async def collect_and_alert(self) -> SystemHealthReport:
        """Convenience: collect health, publish events, send alerts.

        Equivalent to calling collect_health_report() directly.

        Returns:
            SystemHealthReport with current system health.
        """
        return await self.collect_health_report()

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    async def _collect_report(self) -> SystemHealthReport:
        """Core implementation shared by sync and async entry-points."""
        checks = [
            ("event_bus", lambda: event_bus_health(self._event_bus)),
            ("broker", lambda: broker_health(self._broker)),
            ("market_data", lambda: market_data_health(self._market_data_provider)),
            ("audit_logger", lambda: audit_logger_health(self._audit_logger)),
            ("config", lambda: config_health(self._app_config)),
            ("ml_pipeline", lambda: ml_pipeline_health(self._ml_pipeline)),
        ]
        if self._market_feed is not None:
            checks.append(("market_feed", lambda: market_feed_health(self._market_feed)))

        components: list[ComponentHealth] = []
        # Sort by component name for deterministic output
        for _name, check_fn in sorted(checks, key=lambda x: x[0]):
            result = check_fn()
            if asyncio.iscoroutine(result):
                result = await result
            components.append(result)
            self._log_health_result(result)
            if result.status in (HealthStatus.WARNING, HealthStatus.CRITICAL, HealthStatus.DOWN):
                severity = (
                    AlertSeverity.CRITICAL
                    if result.status in (HealthStatus.CRITICAL, HealthStatus.DOWN)
                    else AlertSeverity.WARNING
                )
                self.publish_event(result.component_name, severity, result.message)

        overall = self._aggregate_status(components)
        warning_count = sum(1 for c in components if c.status == HealthStatus.WARNING)
        critical_count = sum(
            1 for c in components if c.status in (HealthStatus.CRITICAL, HealthStatus.DOWN)
        )

        report = SystemHealthReport(
            overall_status=overall,
            components=components,
            warning_count=warning_count,
            critical_count=critical_count,
            total_components=len(components),
            generated_at=utc_now(),
        )

        # Send Telegram alert for non-OK overall status
        if overall != HealthStatus.OK and self._notifier.enabled:
            text = format_error_alert(
                component="MonitoringService",
                error_message=(
                    f"System health degraded: {warning_count} WARNING, "
                    f"{critical_count} CRITICAL"
                ),
                severity=overall.value,
                context={
                    "total_components": str(len(components)),
                    "warning": str(warning_count),
                    "critical": str(critical_count),
                },
            )
            self._notifier.send_error_alert(text)

        return report

    def publish_event(
        self,
        component_name: str,
        severity: AlertSeverity,
        message: str,
        details: dict[str, Any] | None = None,
    ) -> MonitoringEvent:
        """Publish a MonitoringEvent to the event bus.

        Args:
            component_name: Source component.
            severity: Event severity.
            message: Human-readable description.
            details: Optional context.

        Returns:
            The published MonitoringEvent.
        """
        event = MonitoringEvent(
            component_name=component_name,
            severity=severity,
            message=message,
            details=details or {},
        )
        self._event_bus.publish(event)

        if severity in (AlertSeverity.WARNING, AlertSeverity.CRITICAL):
            logger.warning(
                "Monitoring event: %s [%s] %s",
                component_name,
                severity.value,
                message,
                extra={"severity": severity.value, "component": component_name},
            )

        return event

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _aggregate_status(components: list[ComponentHealth]) -> HealthStatus:
        """Aggregate component statuses to an overall status.

        The worst status wins: DOWN > CRITICAL > WARNING > OK.
        """
        if not components:
            return HealthStatus.OK
        priority = {
            HealthStatus.DOWN: 4,
            HealthStatus.CRITICAL: 3,
            HealthStatus.WARNING: 2,
            HealthStatus.OK: 1,
        }
        worst = max(components, key=lambda c: priority.get(c.status, 0))
        return worst.status

    @staticmethod
    def _log_health_result(result: ComponentHealth) -> None:
        """Log a health check result at the appropriate level."""
        level_map = {
            HealthStatus.OK: logging.DEBUG,
            HealthStatus.WARNING: logging.WARNING,
            HealthStatus.CRITICAL: logging.ERROR,
            HealthStatus.DOWN: logging.ERROR,
        }
        log_level = level_map.get(result.status, logging.INFO)
        logger.log(
            log_level,
            "Health [%s] %s — %s (%.1fms)",
            result.component_name,
            result.status.value,
            result.message,
            result.response_time_ms,
        )
