"""Tests for the operational-health monitor (Phase 4 Task 2).

Covers heartbeat/liveness, execution-health counters, deduplicated/cooldown
alerting with recovery, degraded-condition detection, gate integration, the
execution-service health-monitor observer, and safety invariants.
"""

from __future__ import annotations

from typing import Any

import pytest

from alpha.infrastructure.config.models import OperationalConfig
from alpha.operations.alerts import AlertCoordinator
from alpha.operations.monitor import OperationalHealthMonitor
from alpha.operations.state import OperationalHealthState


def _config(**overrides: Any) -> OperationalConfig:
    defaults: dict[str, Any] = {
        "enabled": True,
        "broker_failure_threshold": 3,
        "broker_failure_window_seconds": 300.0,
        "unresolved_orders_threshold": 5,
        "reconcile_failure_threshold": 3,
        "alert_cooldown_seconds": 300.0,
        "alert_dedup_seconds": 600.0,
        "recovery_alert_enabled": True,
        "heartbeat_enabled": True,
    }
    defaults.update(overrides)
    return OperationalConfig(**defaults)


class _FakeNotifier:
    enabled: bool = True
    sent: list[str] = []

    def __init__(self, enabled: bool = True) -> None:
        self.enabled = enabled
        self.sent = []

    def send_message(self, text: str) -> bool:
        self.sent.append(text)
        return True


class _FakeEngine:
    def __init__(self) -> None:
        self.kill_switch_active = False
        self.kill_switch_reason: str | None = None


class TestHeartbeat:
    def test_start_sets_running_and_started_at(self) -> None:
        cfg = _config()
        mon = OperationalHealthMonitor(cfg, _FakeNotifier())
        mon.start()
        assert mon.state.is_running is True
        assert mon.state.started_at is not None

    def test_start_respects_heartbeat_disabled(self) -> None:
        cfg = _config(heartbeat_enabled=False)
        mon = OperationalHealthMonitor(cfg, _FakeNotifier())
        mon.start()
        assert mon.state.is_running is False

    def test_stop_clears_running(self) -> None:
        mon = OperationalHealthMonitor(_config(), _FakeNotifier())
        mon.start()
        mon.stop()
        assert mon.state.is_running is False

    def test_cycle_records_timestamp_and_ok_flag(self) -> None:
        mon = OperationalHealthMonitor(_config(), _FakeNotifier())
        mon.record_cycle(ok=True)
        assert mon.state.cycles == 1
        assert mon.state.last_cycle_ok is True
        assert mon.state.last_cycle_at is not None

    def test_market_data_update_records_source(self) -> None:
        mon = OperationalHealthMonitor(_config(), _FakeNotifier())
        mon.record_market_data_update(source="cycle", stale=False)
        assert mon.state.last_market_data_update is not None
        assert mon.state.last_market_data_source == "cycle"


class TestBrokerHealth:
    def test_healthy_resets_failure_counter(self) -> None:
        cfg = _config(broker_failure_threshold=3)
        mon = OperationalHealthMonitor(cfg, _FakeNotifier())
        for _ in range(3):
            mon.record_broker_health(healthy=False)
        assert mon.state.broker_failures == 3
        mon.record_broker_health(healthy=True)
        assert mon.state.broker_failures == 0

    def test_unhealthy_increments_failure_counter(self) -> None:
        mon = OperationalHealthMonitor(_config(), _FakeNotifier())
        mon.record_broker_health(healthy=False)
        assert mon.state.broker_failures == 1

    def test_isolated_broker_failure_not_degraded(self) -> None:
        cfg = _config(broker_failure_threshold=3)
        mon = OperationalHealthMonitor(cfg, _FakeNotifier())
        mon.record_broker_health(healthy=False)
        assert mon.degraded is False

    def test_repeated_broker_failure_detected(self) -> None:
        cfg = _config(broker_failure_threshold=3)
        mon = OperationalHealthMonitor(cfg, _FakeNotifier())
        for _ in range(3):
            mon.record_broker_health(healthy=False)
        assert mon.state.broker_failures == 3
        assert mon.degraded is True
        assert "broker failures" in " ".join(mon.degradation_reasons)


class TestReconciliation:
    def test_reconcile_failure_counts(self) -> None:
        cfg = _config(reconcile_failure_threshold=3)
        mon = OperationalHealthMonitor(cfg, _FakeNotifier())
        for _ in range(3):
            mon.record_reconcile(ok=False, status="mismatch")
        assert mon.state.reconcile_failures == 3
        assert mon.degraded is True

    def test_reconcile_success_resets(self) -> None:
        mon = OperationalHealthMonitor(_config(), _FakeNotifier())
        mon.record_reconcile(ok=False, status="mismatch")
        mon.record_reconcile(ok=True, status="ok")
        assert mon.state.reconcile_failures == 0
        assert mon.state.last_successful_reconcile is not None

    def test_isolated_reconcile_failure_not_degraded(self) -> None:
        cfg = _config(reconcile_failure_threshold=3)
        mon = OperationalHealthMonitor(cfg, _FakeNotifier())
        mon.record_reconcile(ok=False, status="mismatch")
        assert mon.degraded is False


class TestKillSwitch:
    def test_kill_switch_activation_degrades(self) -> None:
        engine = _FakeEngine()
        mon = OperationalHealthMonitor(_config(), _FakeNotifier(), risk_engine=engine)
        engine.kill_switch_active = True
        engine.kill_switch_reason = "daily loss limit breached"
        mon.update_safety_state()
        assert mon.state.kill_switch_active is True
        assert mon.degraded is True
        snap = mon.snapshot()
        assert snap["kill_switch_active"] is True

    def test_kill_switch_clear_recovers(self) -> None:
        engine = _FakeEngine()
        mon = OperationalHealthMonitor(_config(), _FakeNotifier(), risk_engine=engine)
        engine.kill_switch_active = True
        mon.update_safety_state()
        engine.kill_switch_active = False
        mon.update_safety_state()
        assert mon.state.kill_switch_active is False
        assert mon.degraded is False

    def test_kill_switch_alert_fired(self) -> None:
        engine = _FakeEngine()
        notifier = _FakeNotifier()
        mon = OperationalHealthMonitor(_config(), notifier, risk_engine=engine)
        engine.kill_switch_active = True
        engine.kill_switch_reason = "margin call"
        mon.update_safety_state()
        assert any("kill switch" in m.lower() for m in notifier.sent)


class TestUnresolvedOrders:
    def test_unresolved_orders_above_threshold_degrades(self) -> None:
        cfg = _config(unresolved_orders_threshold=5)
        mon = OperationalHealthMonitor(cfg, _FakeNotifier())
        mon.set_unresolved_orders(5)
        assert mon.degraded is True
        assert "unresolved orders" in " ".join(mon.degradation_reasons)

    def test_unresolved_orders_below_threshold_ok(self) -> None:
        cfg = _config(unresolved_orders_threshold=5)
        mon = OperationalHealthMonitor(cfg, _FakeNotifier())
        mon.set_unresolved_orders(2)
        assert mon.degraded is False


class TestAlerting:
    def test_stale_market_data_alerts(self) -> None:
        notifier = _FakeNotifier()
        mon = OperationalHealthMonitor(_config(), notifier)
        mon.record_market_data_update(source=None, stale=True)
        assert any("stale" in m.lower() for m in notifier.sent)

    def test_dedup_suppresses_duplicate(self) -> None:
        cfg = _config(alert_dedup_seconds=600.0)
        notifier = _FakeNotifier()
        mon = OperationalHealthMonitor(cfg, notifier)
        mon.record_market_data_update(source=None, stale=True)
        count_after_first = len(notifier.sent)
        mon.record_market_data_update(source=None, stale=True)
        assert len(notifier.sent) == count_after_first

    def test_stale_clear_sends_recovery(self) -> None:
        cfg = _config(recovery_alert_enabled=True)
        notifier = _FakeNotifier()
        mon = OperationalHealthMonitor(cfg, notifier)
        mon.record_market_data_update(source=None, stale=True)
        mon.record_market_data_update(source="cycle", stale=False)
        assert any("recovered" in m.lower() for m in notifier.sent)

    def test_cooldown_suppresses_repeat_within_cooldown(self) -> None:
        cfg = _config(alert_dedup_seconds=0.0, alert_cooldown_seconds=300.0)
        notifier = _FakeNotifier()
        mon = OperationalHealthMonitor(cfg, notifier)
        mon.record_market_data_update(source=None, stale=True)
        count_first = len(notifier.sent)
        mon.record_market_data_update(source=None, stale=True)
        assert len(notifier.sent) == count_first

    def test_disabled_notifier_sends_nothing(self) -> None:
        notifier = _FakeNotifier(enabled=False)
        mon = OperationalHealthMonitor(_config(), notifier)
        mon.record_market_data_update(source=None, stale=True)
        assert notifier.sent == []

    def test_dedup_allows_repeated_after_cooldown_window(self, monkeypatch) -> None:  # noqa: ANN001
        cfg = _config(alert_dedup_seconds=0.0, alert_cooldown_seconds=10.0)
        notifier = _FakeNotifier()
        mon = OperationalHealthMonitor(cfg, notifier)
        coord: AlertCoordinator = mon._alerts

        t = [100.0]

        def _fake_monotonic() -> float:
            return t[0]

        monkeypatch.setattr("alpha.operations.alerts.time.monotonic", _fake_monotonic)
        coord.report("k", unhealthy=True, message="m", component="c")
        assert len(notifier.sent) == 1
        coord.report("k", unhealthy=True, message="m", component="c")
        assert len(notifier.sent) == 1
        t[0] += 20.0
        coord.report("k", unhealthy=True, message="m", component="c")
        assert len(notifier.sent) == 2


class TestExecutionHealthObserver:
    def test_timeout_records_timeout_and_broker_failure(self) -> None:
        state = OperationalHealthState()
        mon = OperationalHealthMonitor(_config(), _FakeNotifier(), state=state)
        mon.record_timeout()
        mon.record_broker_failure()
        assert state.timeout_events == 1
        assert state.broker_failures == 1

    def test_rejected_order_records_rejected(self) -> None:
        mon = OperationalHealthMonitor(_config(), _FakeNotifier())
        mon.record_rejected_order()
        assert mon.state.rejected_orders == 1

    def test_latency_recorded(self) -> None:
        mon = OperationalHealthMonitor(_config(), _FakeNotifier())
        mon.record_execution_latency_ms(12.345)
        assert mon.state.execution_latency_ms == 12.35

    def test_invalid_latency_ignored(self) -> None:
        mon = OperationalHealthMonitor(_config(), _FakeNotifier())
        mon.record_execution_latency_ms(-1.0)
        assert mon.state.execution_latency_ms is None


class TestGateIntegration:
    @pytest.mark.asyncio
    async def test_degraded_system_blocks_decision(self) -> None:
        from alpha.execution.gate import PreTradeExecutionGate

        gate = PreTradeExecutionGate(
            broker=_StubBroker(),
            config=object(),
            operations=MonPlaceholder(degraded=True, reasons=["repeated broker failure"]),
        )
        reasons: list[str] = []
        gate._check_operational_health(reasons)
        assert any("operational health degraded" in r for r in reasons)

    @pytest.mark.asyncio
    async def test_healthy_system_does_not_block(self) -> None:
        from alpha.execution.gate import PreTradeExecutionGate

        gate = PreTradeExecutionGate(
            broker=_StubBroker(),
            config=object(),
            operations=MonPlaceholder(degraded=False, reasons=[]),
        )
        reasons: list[str] = []
        gate._check_operational_health(reasons)
        assert reasons == []

    @pytest.mark.asyncio
    async def test_no_monitor_does_not_block(self) -> None:
        from alpha.execution.gate import PreTradeExecutionGate

        gate = PreTradeExecutionGate(broker=_StubBroker(), config=object())
        reasons: list[str] = []
        gate._check_operational_health(reasons)
        assert reasons == []


class _StubBroker:
    async def health_check(self) -> bool:
        return True


class MonPlaceholder:
    def __init__(self, *, degraded: bool, reasons: list[str]) -> None:
        self.degraded = degraded
        self.degradation_reasons = reasons


class TestSafetyInvariants:
    def test_snapshot_contains_expected_keys(self) -> None:
        mon = OperationalHealthMonitor(_config(), _FakeNotifier())
        snap = mon.snapshot()
        for key in (
            "is_running",
            "last_cycle_at",
            "broker_failures",
            "timeout_events",
            "rejected_orders",
            "unresolved_orders",
            "reconcile_failures",
            "execution_latency_ms",
            "kill_switch_active",
            "degraded",
            "degradation_reasons",
        ):
            assert key in snap

    def test_monitor_disabled_skips_recording(self) -> None:
        mon = OperationalHealthMonitor(_config(enabled=False), _FakeNotifier())
        mon.record_cycle(ok=True)
        assert mon.state.cycles == 1

    def test_state_snapshot_isoformat_serialisable(self) -> None:
        mon = OperationalHealthMonitor(_config(), _FakeNotifier())
        mon.start()
        mon.record_cycle(ok=True)
        snap = mon.snapshot()
        assert isinstance(snap["started_at"], str)
