"""Alert coordination with dedup, cooldown, and recovery (Phase 4 Task 2).

Wraps the existing Telegram notifier so operational alerts are not spammed:
identical alerts are suppressed within a dedup window, re-alerts respect a
per-key cooldown, and a recovery notification is emitted when a condition
clears (when enabled).
"""

from __future__ import annotations

import time
from typing import Any

from alpha.infrastructure.config.models import OperationalConfig
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.monitoring.models import AlertSeverity, MonitoringEvent
from alpha.notifications.formatting import format_error_alert
from alpha.notifications.telegram import TelegramNotifier


class AlertCoordinator:
    """Debounced, deduplicated alerting over the existing notifier.

    Keys identify a condition (e.g. ``"stale_market_data"``). For each key we
    track the last alert timestamp and the last "seen healthy" state so we can
    (a) suppress duplicate firing within ``dedup_seconds``, (b) hold a
    cooldown before re-alerting a still-active condition, and (c) emit a
    recovery message when the condition clears.
    """

    def __init__(
        self,
        notifier: TelegramNotifier,
        config: OperationalConfig,
        event_bus: EventBus | None = None,
    ) -> None:
        self._notifier = notifier
        self._config = config
        self._event_bus = event_bus
        self._last_alert_at: dict[str, float] = {}
        self._active: dict[str, bool] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    def report(
        self,
        key: str,
        *,
        unhealthy: bool,
        message: str,
        component: str = "operations",
        severity: str = "CRITICAL",
        details: dict[str, Any] | None = None,
    ) -> bool:
        """Report a health condition and decide whether/how to alert.

        Args:
            key: Stable condition key (dedup identity).
            unhealthy: Whether the condition is currently present.
            message: Human-readable alert/recovery message.
            component: Source component label.
            severity: Alert severity string.
            details: Optional context for the message/event.

        Returns:
            True if an alert (or recovery) message was sent.
        """
        now = time.monotonic()
        was_active = self._active.get(key, False)

        if not unhealthy:
            self._active[key] = False
            if was_active and self._config.recovery_alert_enabled:
                return self._send(
                    key,
                    now,
                    component=component,
                    severity="RECOVERED",
                    message=f"[recovered] {message}",
                    details=details,
                    force=True,
                )
            return False

        self._active[key] = True
        if self._should_suppress(key, now):
            return False
        self._last_alert_at[key] = now
        return self._send(
            key,
            now,
            component=component,
            severity=severity,
            message=message,
            details=details,
        )

    def force(self, key: str, message: str, **kwargs: Any) -> bool:
        """Send an alert immediately, bypassing dedup/cooldown."""
        return self._send(
            key,
            time.monotonic(),
            message=message,
            force=True,
            **kwargs,
        )

    @property
    def enabled(self) -> bool:
        return self._config.enabled and getattr(self._notifier, "enabled", False)

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _should_suppress(self, key: str, now: float) -> bool:
        last = self._last_alert_at.get(key)
        if last is None:
            return False
        elapsed = now - last
        if elapsed < self._config.alert_dedup_seconds:
            return True
        if elapsed < self._config.alert_cooldown_seconds:
            return True
        return False

    def _send(
        self,
        key: str,
        now: float,
        *,
        component: str,
        severity: str,
        message: str,
        details: dict[str, Any] | None,
        force: bool = False,
    ) -> bool:
        sent = False
        if self.enabled:
            text = format_error_alert(
                component=component,
                error_message=message,
                severity=severity,
                context=details,
            )
            try:
                sent = bool(self._notifier.send_message(text))
            except Exception:
                logger_exc = __import__("logging").getLogger(__name__)
                logger_exc.exception("Operational alert send failed")
                sent = False
        if force:
            self._last_alert_at[key] = now
        if self._event_bus is not None:
            try:
                self._event_bus.publish(
                    MonitoringEvent(
                        component_name=component,
                        severity=self._severity_from_str(severity),
                        message=message,
                        details=details or {},
                    )
                )
            except Exception:
                pass
        return sent

    @staticmethod
    def _severity_from_str(value: str) -> AlertSeverity:
        if value.upper() == "CRITICAL":
            return AlertSeverity.CRITICAL
        if value.upper() == "WARNING":
            return AlertSeverity.WARNING
        if value.upper() == "RECOVERED":
            return AlertSeverity.INFO
        return AlertSeverity.INFO
