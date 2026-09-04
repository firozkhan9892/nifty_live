"""Operational-health monitor (Phase 4 Task 2).

Tracks runtime heartbeat/liveness, execution-health conditions, and triggers
deduplicated/cooldown-bounded Telegram alerts with recovery notifications on
important operational failures:

    - stale market data
    - broker unavailable / repeated broker failures
    - reconciliation failure
    - safety kill-switch activation

It reuses the existing Telegram notifier, event bus, and alert formatters. It
complements (does not duplicate) the MonitoringService health sweep and the
per-cycle MarketDataGate / PreTradeExecutionGate safety enforcement.
"""

from __future__ import annotations

import datetime
from typing import Any

from alpha.common.utils import utc_now
from alpha.infrastructure.config.models import OperationalConfig
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.notifications.telegram import TelegramNotifier
from alpha.operations.alerts import AlertCoordinator
from alpha.operations.state import OperationalHealthState

# Stable alert condition keys
_STALE_DATA_KEY = "stale_market_data"
_BROKER_UNAVAILABLE_KEY = "broker_unavailable"
_REPEATED_BROKER_FAILURE_KEY = "repeated_broker_failure"
_RECONCILE_FAILURE_KEY = "reconciliation_failure"
_KILL_SWITCH_KEY = "kill_switch_activation"


class OperationalHealthMonitor:
    """Coordinator for heartbeat state and operational alerting."""

    def __init__(
        self,
        config: OperationalConfig,
        notifier: TelegramNotifier,
        event_bus: EventBus | None = None,
        risk_engine: Any | None = None,
        *,
        state: OperationalHealthState | None = None,
    ) -> None:
        self._config = config
        self._notifier = notifier
        self._event_bus = event_bus
        self._risk_engine = risk_engine
        self._state = state or OperationalHealthState()
        self._alerts = AlertCoordinator(notifier, config, event_bus)

    # ------------------------------------------------------------------
    # Properties
    # ------------------------------------------------------------------

    @property
    def state(self) -> OperationalHealthState:
        return self._state

    @property
    def enabled(self) -> bool:
        return self._config.enabled

    @property
    def degraded(self) -> bool:
        return self._state.degraded(config=self._config)

    @property
    def degradation_reasons(self) -> list[str]:
        return self._state.degradation_reasons(config=self._config)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    def start(self) -> None:
        if not self.enabled:
            return
        if self._config.heartbeat_enabled:
            self._state.start()

    def stop(self) -> None:
        self._state.stop()

    # ------------------------------------------------------------------
    # Recording (called by runner / execution service / reconciler)
    # ------------------------------------------------------------------

    def record_cycle(self, ok: bool) -> None:
        self._state.record_cycle(ok, config=self._config)

    def record_market_data_update(
        self, *, source: str | None = None, stale: bool = False
    ) -> None:
        self._state.record_market_data_update(source=source)
        self._alerts.report(
            _STALE_DATA_KEY,
            unhealthy=stale,
            message="market data is stale; trading cycle blocked",
            component="market_data",
            severity="CRITICAL",
        )

    def record_broker_health(self, healthy: bool) -> None:
        self._state.record_broker_health(healthy, config=self._config)
        if healthy:
            self._alerts.report(
                _BROKER_UNAVAILABLE_KEY,
                unhealthy=False,
                message="broker available",
                component="broker",
            )
        else:
            self._alerts.report(
                _BROKER_UNAVAILABLE_KEY,
                unhealthy=True,
                message="broker unavailable/unhealthy",
                component="broker",
                severity="CRITICAL",
            )
            self._maybe_alert_repeated_broker_failure()

    def record_broker_failure(self) -> None:
        self._state.record_broker_failure(config=self._config)
        self._maybe_alert_repeated_broker_failure()

    def record_timeout(self) -> None:
        self._state.record_timeout()

    def record_rejected_order(self) -> None:
        self._state.record_rejected_order()

    def record_execution_latency_ms(self, latency_ms: float | None) -> None:
        self._state.record_execution_latency_ms(latency_ms)

    def record_reconcile(self, *, ok: bool, status: str | None = None) -> None:
        self._state.record_reconcile(ok=ok, status=status)
        if not ok:
            self._alerts.report(
                _RECONCILE_FAILURE_KEY,
                unhealthy=True,
                message=f"position reconciliation failed (status={status}); fail closed",
                component="reconciliation",
                severity="CRITICAL",
                details={"status": status},
            )
        else:
            self._alerts.report(
                _RECONCILE_FAILURE_KEY,
                unhealthy=False,
                message="position reconciliation ok",
                component="reconciliation",
            )

    def set_unresolved_orders(self, count: int) -> None:
        self._state.set_unresolved_orders(count)

    def update_safety_state(self) -> None:
        """Reflect current kill-switch state for the heartbeat snapshot."""
        engine = self._risk_engine
        if engine is None:
            return
        try:
            active = bool(getattr(engine, "kill_switch_active", False))
        except Exception:
            return
        self._state.kill_switch_active = active
        try:
            self._state.kill_switch_reason = getattr(
                engine, "kill_switch_reason", None
            )
        except Exception:
            self._state.kill_switch_reason = None
        if active:
            self._alerts.report(
                _KILL_SWITCH_KEY,
                unhealthy=True,
                message=f"kill switch active: {self._state.kill_switch_reason}",
                component="risk",
                severity="CRITICAL",
            )
        else:
            self._alerts.report(
                _KILL_SWITCH_KEY,
                unhealthy=False,
                message="kill switch cleared",
                component="risk",
            )

    def check_stale_market_data(self, *, is_stale: bool) -> None:
        """Report current feed staleness (call each cycle)."""
        self._alerts.report(
            _STALE_DATA_KEY,
            unhealthy=is_stale,
            message="market data is stale; trading cycle blocked",
            component="market_data",
            severity="CRITICAL",
        )

    # ------------------------------------------------------------------
    # Snapshot
    # ------------------------------------------------------------------

    def snapshot(self) -> dict:
        self.update_safety_state()
        snap = self._state.snapshot()
        snap["degraded"] = self.degraded
        snap["degradation_reasons"] = self.degradation_reasons
        return snap

    # ------------------------------------------------------------------
    # Internals
    # ------------------------------------------------------------------

    def _maybe_alert_repeated_broker_failure(self) -> None:
        count = self._state.broker_failures
        if count >= self._config.broker_failure_threshold:
            self._alerts.report(
                _REPEATED_BROKER_FAILURE_KEY,
                unhealthy=True,
                message=(
                    f"repeated broker failure: {count}/"
                    f"{self._config.broker_failure_threshold} within "
                    f"{int(self._config.broker_failure_window_seconds)}s"
                ),
                component="broker",
                severity="CRITICAL",
                details={"count": str(count)},
            )
        else:
            self._alerts.report(
                _REPEATED_BROKER_FAILURE_KEY,
                unhealthy=False,
                message="broker failures below threshold",
                component="broker",
            )

    @staticmethod
    def _now() -> datetime.datetime:
        return utc_now()
