"""Tests for core domain event schemas."""

from __future__ import annotations

import pydantic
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


class TestSignalEvent:
    """SignalEvent validation."""

    def test_valid_signal_creates_event(self) -> None:
        event = SignalEvent(
            strategy_id="trend_v1",
            instrument="NIFTY",
            action=SignalAction.BUY,
            confidence=0.75,
            quantity=50,
        )
        assert event.strategy_id == "trend_v1"
        assert event.action == SignalAction.BUY
        assert event.confidence == 0.75
        assert event.quantity == 50
        assert event.event_id is not None
        assert event.timestamp is not None

    def test_confidence_must_be_between_0_and_1(self) -> None:
        with pytest.raises(pydantic.ValidationError):
            SignalEvent(
                strategy_id="test",
                instrument="NIFTY",
                action=SignalAction.BUY,
                confidence=1.5,
                quantity=50,
            )

    def test_confidence_at_zero_is_valid(self) -> None:
        event = SignalEvent(
            strategy_id="test",
            instrument="NIFTY",
            action=SignalAction.HOLD,
            confidence=0.0,
            quantity=0,
        )
        assert event.confidence == 0.0

    def test_quantity_cannot_be_negative(self) -> None:
        with pytest.raises(pydantic.ValidationError):
            SignalEvent(
                strategy_id="test",
                instrument="NIFTY",
                action=SignalAction.BUY,
                confidence=0.5,
                quantity=-10,
            )

    def test_reason_and_metadata_defaults(self) -> None:
        event = SignalEvent(
            strategy_id="test",
            instrument="NIFTY",
            action=SignalAction.BUY,
            confidence=0.5,
            quantity=10,
        )
        assert event.reason == ""
        assert event.metadata == {}


class TestRiskDecisionEvent:
    """RiskDecisionEvent validation."""

    def test_approved_decision(self, sample_signal_event: SignalEvent) -> None:
        event = RiskDecisionEvent(
            signal_id=sample_signal_event.event_id,
            decision=RiskDecision.APPROVED,
            approved_quantity=50,
            reason="all_limits_ok",
        )
        assert event.decision == RiskDecision.APPROVED
        assert event.approved_quantity == 50

    def test_rejected_decision(self, sample_signal_event: SignalEvent) -> None:
        event = RiskDecisionEvent(
            signal_id=sample_signal_event.event_id,
            decision=RiskDecision.REJECTED,
            approved_quantity=0,
            reason="max_daily_loss_exceeded",
        )
        assert event.decision == RiskDecision.REJECTED
        assert event.approved_quantity == 0

    def test_modified_decision(self, sample_signal_event: SignalEvent) -> None:
        event = RiskDecisionEvent(
            signal_id=sample_signal_event.event_id,
            decision=RiskDecision.MODIFIED,
            approved_quantity=25,
            reason="position_size_reduced_by_risk",
        )
        assert event.decision == RiskDecision.MODIFIED
        assert event.approved_quantity == 25


class TestExecutionEvent:
    """ExecutionEvent validation."""

    def test_filled_execution(self) -> None:
        event = ExecutionEvent(
            order_id="ORD-001",
            instrument="NIFTY",
            side=SignalAction.BUY,
            requested_quantity=50,
            filled_quantity=50,
            avg_price=24100.0,
            status=OrderStatus.FILLED,
        )
        assert event.status == OrderStatus.FILLED
        assert event.filled_quantity == 50

    def test_rejected_execution(self) -> None:
        event = ExecutionEvent(
            order_id="ORD-002",
            instrument="BANKNIFTY",
            side=SignalAction.SELL,
            requested_quantity=25,
            filled_quantity=0,
            avg_price=0.0,
            status=OrderStatus.REJECTED,
            reason="insufficient_margin",
        )
        assert event.status == OrderStatus.REJECTED
        assert "insufficient_margin" in event.reason

    def test_zero_slippage_default(self) -> None:
        event = ExecutionEvent(
            order_id="ORD-003",
            instrument="NIFTY",
            side=SignalAction.BUY,
            requested_quantity=10,
            filled_quantity=10,
            avg_price=24000.0,
            status=OrderStatus.FILLED,
        )
        assert event.slippage == 0.0


class TestPositionEvent:
    """PositionEvent validation."""

    def test_open_position(self) -> None:
        event = PositionEvent(
            instrument="NIFTY",
            side=PositionSide.LONG,
            quantity=50,
            entry_price=24000.0,
            current_price=24200.0,
            unrealized_pnl=10000.0,
            status=PositionStatus.OPEN,
        )
        assert event.side == PositionSide.LONG
        assert event.unrealized_pnl == 10000.0

    def test_closed_position(self) -> None:
        event = PositionEvent(
            instrument="NIFTY",
            side=PositionSide.SHORT,
            quantity=25,
            entry_price=24500.0,
            current_price=24300.0,
            realized_pnl=5000.0,
            status=PositionStatus.CLOSED,
        )
        assert event.status == PositionStatus.CLOSED
        assert event.realized_pnl == 5000.0


class TestKillSwitchEvent:
    """KillSwitchEvent validation."""

    def test_critical_kill_switch(self) -> None:
        event = KillSwitchEvent(
            trigger_source="risk_engine",
            reason="max_drawdown_exceeded",
            severity=KillSeverity.CRITICAL,
            affected_components=["execution", "strategy"],
            action_taken="closed_all_positions",
        )
        assert event.severity == KillSeverity.CRITICAL
        assert "execution" in event.affected_components

    def test_low_severity_kill_switch(self) -> None:
        event = KillSwitchEvent(
            trigger_source="operator",
            reason="manual_pause",
            severity=KillSeverity.LOW,
            affected_components=["strategy"],
            action_taken="paused_new_entries",
        )
        assert event.severity == KillSeverity.LOW


def test_event_id_is_unique() -> None:
    """Different event instances should have different event_ids."""
    event1 = SignalEvent(strategy_id="a", instrument="NIFTY", action=SignalAction.BUY, confidence=0.5, quantity=10)
    event2 = SignalEvent(strategy_id="b", instrument="BANKNIFTY", action=SignalAction.SELL, confidence=0.6, quantity=20)
    assert event1.event_id != event2.event_id


def test_event_serialization_roundtrip() -> None:
    """Events should serialize and deserialize correctly via model_dump."""
    original = SignalEvent(
        strategy_id="test",
        instrument="NIFTY",
        action=SignalAction.BUY,
        confidence=0.8,
        quantity=50,
    )
    data = original.model_dump()
    restored = SignalEvent.model_validate(data)
    assert restored.strategy_id == original.strategy_id
    assert restored.action == original.action
    assert restored.confidence == original.confidence
    assert restored.event_id == original.event_id
