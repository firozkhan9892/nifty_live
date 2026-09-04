"""Operational-health state models (Phase 4 Task 2).

Tracks heartbeat/liveness timestamps, execution-health counters, and a
computed ``degraded`` flag used for safe-degradation gating and alerting.

This is a lightweight, in-memory snapshot of operational conditions. It is
NOT a duplicate of the safety-state snapshot (StateStore) or the monitoring
health report (MonitoringService) — it complements them by capturing the
execution/reconciliation cycle outcomes those systems do not track.
"""

from __future__ import annotations

import datetime
import math
from dataclasses import dataclass, field

from alpha.common.utils import utc_now
from alpha.infrastructure.config.models import OperationalConfig


@dataclass
class OperationalHealthState:
    """Heartbeat/liveness + execution-health counters for the runtime.

    Timestamps are UTC-naive/aware datetimes as produced by ``utc_now``.
    ``degraded`` is computed from the persistent failure counters/conditions;
    it is separate from the transient market-data gate that runs per cycle.
    """

    # Liveness / heartbeat
    is_running: bool = False
    started_at: datetime.datetime | None = None
    last_cycle_at: datetime.datetime | None = None
    last_cycle_ok: bool | None = None
    last_market_data_update: datetime.datetime | None = None
    last_market_data_source: str | None = None
    last_broker_health_check: datetime.datetime | None = None
    last_broker_healthy: bool | None = None
    last_broker_failure_at: datetime.datetime | None = None
    last_successful_reconcile: datetime.datetime | None = None
    last_reconcile_status: str | None = None

    # Execution-health counters
    cycles: int = 0
    broker_failures: int = 0
    broker_failures_window: list[float] = field(default_factory=list)
    timeout_events: int = 0
    rejected_orders: int = 0
    unresolved_orders: int = 0
    reconcile_failures: int = 0
    execution_latency_ms: float | None = None

    # Safety state reflected for heartbeat visibility
    kill_switch_active: bool = False
    kill_switch_reason: str | None = None

    def start(self) -> None:
        self.is_running = True
        if self.started_at is None:
            self.started_at = utc_now()

    def stop(self) -> None:
        self.is_running = False

    # ------------------------------------------------------------------
    # Recording helpers
    # ------------------------------------------------------------------

    def record_cycle(self, ok: bool, *, config: OperationalConfig) -> None:
        self.cycles += 1
        self.last_cycle_at = utc_now()
        self.last_cycle_ok = ok

    def record_market_data_update(
        self, *, source: str | None = None, timestamp: datetime.datetime | None = None
    ) -> None:
        self.last_market_data_update = timestamp or utc_now()
        if source is not None:
            self.last_market_data_source = source

    def record_broker_health(self, healthy: bool, *, config: OperationalConfig) -> None:
        self.last_broker_health_check = utc_now()
        self.last_broker_healthy = healthy
        now = utc_now().timestamp()
        if healthy:
            self.broker_failures = 0
            self.broker_failures_window = []
            self.last_broker_failure_at = None
            return
        self.broker_failures += 1
        self.last_broker_failure_at = utc_now()
        cutoff = now - config.broker_failure_window_seconds
        window = [t for t in self.broker_failures_window if t > cutoff]
        window.append(now)
        self.broker_failures_window = window
        self.broker_failures = len(window)

    def record_broker_failure(
        self, *, config: OperationalConfig, timestamp: float | None = None
    ) -> None:
        self.broker_failures += 1
        self.last_broker_failure_at = utc_now()
        now = timestamp if timestamp is not None else utc_now().timestamp()
        cutoff = now - config.broker_failure_window_seconds
        window = [t for t in self.broker_failures_window if t > cutoff]
        window.append(now)
        self.broker_failures_window = window
        self.broker_failures = len(window)

    def record_timeout(self) -> None:
        self.timeout_events += 1

    def record_rejected_order(self) -> None:
        self.rejected_orders += 1

    def set_unresolved_orders(self, count: int) -> None:
        self.unresolved_orders = count

    def record_execution_latency_ms(self, latency_ms: float | None) -> None:
        if latency_ms is not None and math.isfinite(latency_ms) and latency_ms >= 0:
            self.execution_latency_ms = round(latency_ms, 2)

    def record_reconcile(self, *, ok: bool, status: str | None = None) -> None:
        self.last_reconcile_status = status
        if ok:
            self.last_successful_reconcile = utc_now()
            self.reconcile_failures = 0
        else:
            self.reconcile_failures += 1

    # ------------------------------------------------------------------
    # Derived properties
    # ------------------------------------------------------------------

    def degraded(self, *, config: OperationalConfig, min_unresolved: int | None = None) -> bool:
        """True when a persistent operational condition warrants fail-closed.

        Persistence is key: a single transient broker blip or one timeout does
        not degrade the system; repeated failures within the window do. The
        per-cycle market-data gate separately blocks on transient staleness;
        this flags sustained conditions.
        """
        if self.kill_switch_active:
            return True
        if self.reconcile_failures >= config.reconcile_failure_threshold:
            return True
        if self.broker_failures >= config.broker_failure_threshold:
            return True
        unresolved_threshold = min_unresolved or config.unresolved_orders_threshold
        if self.unresolved_orders >= unresolved_threshold:
            return True
        return False

    def degradation_reasons(
        self, *, config: OperationalConfig, min_unresolved: int | None = None
    ) -> list[str]:
        reasons: list[str] = []
        if self.kill_switch_active:
            reasons.append("kill switch active")
        if self.reconcile_failures >= config.reconcile_failure_threshold:
            reasons.append(f"{self.reconcile_failures} consecutive reconciliation failures")
        if self.broker_failures >= config.broker_failure_threshold:
            reasons.append(
                f"{self.broker_failures} broker failures in "
                f"{int(config.broker_failure_window_seconds)}s window"
            )
        unresolved_threshold = min_unresolved or config.unresolved_orders_threshold
        if self.unresolved_orders >= unresolved_threshold:
            reasons.append(f"{self.unresolved_orders} unresolved orders")
        return reasons

    def snapshot(self) -> dict:
        """Return a serialisable heartbeat/liveness snapshot."""
        return {
            "is_running": self.is_running,
            "started_at": self.started_at.isoformat() if self.started_at else None,
            "last_cycle_at": self.last_cycle_at.isoformat() if self.last_cycle_at else None,
            "last_cycle_ok": self.last_cycle_ok,
            "last_market_data_update": (
                self.last_market_data_update.isoformat()
                if self.last_market_data_update
                else None
            ),
            "last_market_data_source": self.last_market_data_source,
            "last_broker_health_check": (
                self.last_broker_health_check.isoformat()
                if self.last_broker_health_check
                else None
            ),
            "last_broker_healthy": self.last_broker_healthy,
            "last_successful_reconcile": (
                self.last_successful_reconcile.isoformat()
                if self.last_successful_reconcile
                else None
            ),
            "last_reconcile_status": self.last_reconcile_status,
            "cycles": self.cycles,
            "broker_failures": self.broker_failures,
            "timeout_events": self.timeout_events,
            "rejected_orders": self.rejected_orders,
            "unresolved_orders": self.unresolved_orders,
            "reconcile_failures": self.reconcile_failures,
            "execution_latency_ms": self.execution_latency_ms,
            "kill_switch_active": self.kill_switch_active,
            "kill_switch_reason": self.kill_switch_reason,
        }
