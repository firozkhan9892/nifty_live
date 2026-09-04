"""Shared fixtures for all Project Alpha tests."""

from __future__ import annotations

from pathlib import Path

import pytest

from alpha.common.events import (
    ExecutionEvent,
    KillSeverity,
    KillSwitchEvent,
    OrderStatus,
    PositionEvent,
    PositionSide,
    PositionStatus,
    RiskDecision,
    RiskDecisionEvent,
    SignalAction,
    SignalEvent,
)
from alpha.common.utils import generate_uuid


@pytest.fixture
def sample_signal_event() -> SignalEvent:
    """A standard SignalEvent for testing."""
    return SignalEvent(
        strategy_id="test_strategy_v1",
        instrument="NIFTY",
        action=SignalAction.BUY,
        confidence=0.65,
        quantity=50,
        reason="Test signal",
    )


@pytest.fixture
def sample_risk_decision_approved(sample_signal_event: SignalEvent) -> RiskDecisionEvent:
    """An approved RiskDecisionEvent."""
    return RiskDecisionEvent(
        signal_id=sample_signal_event.event_id,
        decision=RiskDecision.APPROVED,
        approved_quantity=50,
        reason="all_limits_ok",
        risk_snapshot={"daily_pnl_pct": 0.5, "drawdown_pct": 5.0},
    )


@pytest.fixture
def sample_risk_decision_rejected(sample_signal_event: SignalEvent) -> RiskDecisionEvent:
    """A rejected RiskDecisionEvent."""
    return RiskDecisionEvent(
        signal_id=sample_signal_event.event_id,
        decision=RiskDecision.REJECTED,
        approved_quantity=0,
        reason="max_daily_loss_exceeded",
        risk_snapshot={"daily_pnl_pct": -3.5, "drawdown_pct": 12.0},
    )


@pytest.fixture
def sample_execution_event() -> ExecutionEvent:
    """A filled ExecutionEvent."""
    return ExecutionEvent(
        order_id="ORD-" + generate_uuid()[:12],
        signal_id=generate_uuid(),
        instrument="NIFTY",
        side=SignalAction.BUY,
        requested_quantity=50,
        filled_quantity=50,
        avg_price=24050.0,
        status=OrderStatus.FILLED,
        slippage=2.5,
        broker_order_id="BROKER-001",
    )


@pytest.fixture
def sample_position_event() -> PositionEvent:
    """An open PositionEvent."""
    return PositionEvent(
        instrument="NIFTY",
        side=PositionSide.LONG,
        quantity=50,
        entry_price=24000.0,
        current_price=24100.0,
        realized_pnl=0.0,
        unrealized_pnl=5000.0,
        status=PositionStatus.OPEN,
        strategy_id="test_strategy_v1",
    )


@pytest.fixture
def sample_kill_switch_event() -> KillSwitchEvent:
    """A critical KillSwitchEvent."""
    return KillSwitchEvent(
        trigger_source="risk_engine",
        reason="max_drawdown_exceeded",
        severity=KillSeverity.CRITICAL,
        affected_components=["execution", "strategy"],
        action_taken="closed_all_positions",
        metadata={"drawdown_pct": 22.5},
    )


@pytest.fixture
def tmp_audit_dir(tmp_path: Path) -> Path:
    """Temporary directory for audit log testing."""
    audit_dir = tmp_path / "audit"
    audit_dir.mkdir()
    return audit_dir


@pytest.fixture
def tmp_config_dir(tmp_path: Path) -> Path:
    """Temporary config directory for config loader testing."""
    cfg_dir = tmp_path / "config"
    cfg_dir.mkdir()
    return cfg_dir
