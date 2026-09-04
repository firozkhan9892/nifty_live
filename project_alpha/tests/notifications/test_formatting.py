"""Tests for Telegram message formatters."""

from __future__ import annotations

import datetime

from alpha.common.events import (
    ExecutionEvent,
    KillSeverity,
    KillSwitchEvent,
    OrderStatus,
    RiskDecision,
    RiskDecisionEvent,
    SignalAction,
    SignalEvent,
)
from alpha.common.utils import generate_uuid
from alpha.notifications.formatting import (
    format_backtest_summary,
    format_error_alert,
    format_execution_alert,
    format_kill_switch_alert,
    format_portfolio_summary,
    format_risk_decision_alert,
    format_signal_alert,
    redact_token,
)


class TestFormatKillSwitchAlert:
    def test_full_event(self) -> None:
        event = KillSwitchEvent(
            trigger_source="risk_engine",
            reason="Broker outage",
            severity=KillSeverity.CRITICAL,
            affected_components=["broker", "market_data"],
            action_taken="All new entries paused",
        )
        text = format_kill_switch_alert(event)
        assert "KILL SWITCH ACTIVATED" in text
        assert "CRITICAL" in text
        assert "risk_engine" in text
        assert "broker, market_data" in text
        assert "Broker outage" in text
        assert "All new entries paused" in text
        assert "Time:" in text

    def test_plain_text_only(self) -> None:
        event = KillSwitchEvent(
            trigger_source="risk_engine",
            reason="Manual halt",
            severity=KillSeverity.HIGH,
            affected_components=["execution"],
            action_taken="All new entries paused",
        )
        text = format_kill_switch_alert(event)
        assert "<" not in text
        assert ">" not in text
        assert "*" not in text



class TestRedactToken:
    def test_redacts_all_but_last_four(self) -> None:
        token = "1234567890abcdef"
        redacted = redact_token(token)
        assert redacted == "...cdef"
        assert "1234" not in redacted

    def test_short_token_not_redacted(self) -> None:
        assert redact_token("abc", visible_chars=4) == "abc"

    def test_empty_token(self) -> None:
        assert redact_token("") == ""

    def test_visible_chars_parameter(self) -> None:
        assert redact_token("abcdefgh", visible_chars=2) == "...gh"


class TestFormatSignalAlert:
    def test_buy_signal(self, sample_signal_event: SignalEvent) -> None:
        text = format_signal_alert(sample_signal_event)
        assert "Signal Alert" in text
        assert "BUY" in text
        assert "NIFTY" in text
        assert sample_signal_event.strategy_id in text

    def test_sell_signal(self) -> None:
        event = SignalEvent(
            strategy_id="test_v1",
            instrument="BANKNIFTY",
            action=SignalAction.SELL,
            confidence=0.8,
            quantity=25,
            reason="Trend reversal",
        )
        text = format_signal_alert(event)
        assert "SELL" in text
        assert "BANKNIFTY" in text
        assert "80%" in text or "80.0%" in text

    def test_hold_signal(self) -> None:
        event = SignalEvent(
            strategy_id="test_v1",
            instrument="NIFTY",
            action=SignalAction.HOLD,
            confidence=0.5,
            quantity=0,
        )
        text = format_signal_alert(event)
        assert "HOLD" in text

    def test_exit_signal_includes_reason(self) -> None:
        event = SignalEvent(
            strategy_id="exit_strat",
            instrument="NIFTY",
            action=SignalAction.EXIT,
            confidence=0.9,
            quantity=50,
            reason="Stop loss hit",
        )
        text = format_signal_alert(event)
        assert "EXIT" in text
        assert "Stop loss hit" in text

    def test_includes_quantity(self) -> None:
        text = format_signal_alert(
            SignalEvent(
                strategy_id="s1",
                instrument="NIFTY",
                action=SignalAction.BUY,
                confidence=0.5,
                quantity=150,
            )
        )
        assert "150" in text

    def test_includes_timestamp(self) -> None:
        event = SignalEvent(
            strategy_id="s1",
            instrument="NIFTY",
            action=SignalAction.BUY,
            confidence=0.5,
            quantity=50,
        )
        text = format_signal_alert(event)
        assert "Time:" in text


class TestFormatRiskDecisionAlert:
    def test_approved(self, sample_risk_decision_approved: RiskDecisionEvent) -> None:
        text = format_risk_decision_alert(sample_risk_decision_approved)
        assert "Approved" in text or "APPROVED" in text
        assert "APPROVED" in text

    def test_rejected(self, sample_risk_decision_rejected: RiskDecisionEvent) -> None:
        text = format_risk_decision_alert(sample_risk_decision_rejected)
        assert "Rejected" in text or "REJECTED" in text
        assert "REJECTED" in text

    def test_approved_quantity(self) -> None:
        event = RiskDecisionEvent(
            signal_id=generate_uuid(),
            decision=RiskDecision.APPROVED,
            approved_quantity=75,
            reason="all_limits_ok",
        )
        text = format_risk_decision_alert(event)
        assert "75" in text

    def test_includes_risk_snapshot(self) -> None:
        event = RiskDecisionEvent(
            signal_id=generate_uuid(),
            decision=RiskDecision.REJECTED,
            approved_quantity=0,
            reason="max_daily_loss_exceeded",
            risk_snapshot={"daily_pnl_pct": -3.5, "drawdown_pct": 12.0},
        )
        text = format_risk_decision_alert(event)
        assert "-3.50%" in text or "-3.5%" in text
        assert "12.00%" in text or "12.0%" in text

    def test_no_snapshot_does_not_crash(self) -> None:
        event = RiskDecisionEvent(
            signal_id=generate_uuid(),
            decision=RiskDecision.APPROVED,
            approved_quantity=10,
            reason="ok",
            risk_snapshot={},
        )
        text = format_risk_decision_alert(event)
        assert text

    def test_modified_decision(self) -> None:
        event = RiskDecisionEvent(
            signal_id=generate_uuid(),
            decision=RiskDecision.MODIFIED,
            approved_quantity=25,
            reason="position_size_reduced",
        )
        text = format_risk_decision_alert(event)
        assert "MODIFIED" in text


class TestFormatExecutionAlert:
    def test_filled(self, sample_execution_event: ExecutionEvent) -> None:
        text = format_execution_alert(sample_execution_event)
        assert "Execution" in text or "Update" in text
        assert "FILLED" in text
        assert "NIFTY" in text
        assert "50" in text

    def test_rejected(self) -> None:
        event = ExecutionEvent(
            order_id="ORD-001",
            instrument="NIFTY",
            side=SignalAction.BUY,
            requested_quantity=50,
            filled_quantity=0,
            status=OrderStatus.REJECTED,
            reason="Insufficient margin",
        )
        text = format_execution_alert(event)
        assert "REJECTED" in text
        assert "Insufficient margin" in text

    def test_partially_filled(self) -> None:
        event = ExecutionEvent(
            order_id="ORD-002",
            instrument="NIFTY",
            side=SignalAction.BUY,
            requested_quantity=100,
            filled_quantity=40,
            avg_price=24100.0,
            status=OrderStatus.PARTIALLY_FILLED,
        )
        text = format_execution_alert(event)
        assert "40" in text
        assert "100" in text
        assert "24,100" in text or "24100" in text

    def test_includes_slippage(self) -> None:
        text = format_execution_alert(
            ExecutionEvent(
                order_id="ORD-003",
                instrument="NIFTY",
                side=SignalAction.SELL,
                requested_quantity=50,
                filled_quantity=50,
                avg_price=24200.0,
                slippage=3.0,
                status=OrderStatus.FILLED,
            )
        )
        assert "+3" in text or "3.0" in text

    def test_cancelled(self) -> None:
        event = ExecutionEvent(
            order_id="ORD-004",
            instrument="NIFTY",
            side=SignalAction.BUY,
            requested_quantity=50,
            filled_quantity=0,
            status=OrderStatus.CANCELLED,
        )
        text = format_execution_alert(event)
        assert "CANCELLED" in text or "Cancel" in text


class TestFormatPortfolioSummary:
    def test_profit_position(self) -> None:
        text = format_portfolio_summary(
            instrument="NIFTY",
            side="LONG",
            quantity=50,
            entry_price=24000.0,
            current_price=24500.0,
            unrealized_pnl=25000.0,
            realized_pnl=0.0,
            total_pnl=25000.0,
        )
        assert "NIFTY" in text
        assert "LONG" in text
        assert "25,000" in text or "25000" in text

    def test_loss_position(self) -> None:
        text = format_portfolio_summary(
            instrument="BANKNIFTY",
            side="SHORT",
            quantity=25,
            entry_price=50000.0,
            current_price=51000.0,
            unrealized_pnl=-25000.0,
            realized_pnl=0.0,
            total_pnl=-25000.0,
        )
        assert "BANKNIFTY" in text
        assert "SHORT" in text
        assert "-25,000" in text or "-25000" in text

    def test_all_fields_present(self) -> None:
        text = format_portfolio_summary(
            instrument="NIFTY",
            side="LONG",
            quantity=50,
            entry_price=24000.0,
            current_price=24100.0,
            unrealized_pnl=5000.0,
            realized_pnl=1000.0,
            total_pnl=6000.0,
        )
        assert "Portfolio Summary" in text
        assert "LTP" in text
        assert "Unrealized" in text
        assert "Realized" in text
        assert "Total" in text

    def test_with_custom_timestamp(self) -> None:
        ts = datetime.datetime(2024, 1, 15, 10, 30, tzinfo=datetime.timezone.utc)
        text = format_portfolio_summary(
            instrument="NIFTY",
            side="LONG",
            quantity=50,
            entry_price=24000.0,
            current_price=24100.0,
            unrealized_pnl=5000.0,
            realized_pnl=0.0,
            total_pnl=5000.0,
            timestamp=ts,
        )
        assert "2024" in text


class TestFormatErrorAlert:
    def test_error_level(self) -> None:
        text = format_error_alert(
            component="execution",
            error_message="Order rejected by broker",
            severity="ERROR",
        )
        assert "execution" in text
        assert "Order rejected by broker" in text
        assert "ERROR" in text

    def test_critical_level(self) -> None:
        text = format_error_alert(
            component="risk_engine",
            error_message="Maximum drawdown exceeded",
            severity="CRITICAL",
        )
        assert "CRITICAL" in text

    def test_with_context(self) -> None:
        text = format_error_alert(
            component="data_pipeline",
            error_message="Feed disconnected",
            severity="ERROR",
            context={"reconnect_attempts": "3", "last_success": "10:15:00"},
        )
        assert "reconnect_attempts" in text
        assert "3" in text

    def test_with_timestamp(self) -> None:
        ts = datetime.datetime(2024, 6, 1, 9, 0, tzinfo=datetime.timezone.utc)
        text = format_error_alert(
            component="test",
            error_message="test error",
            timestamp=ts,
        )
        assert "2024" in text

    def test_severity_case_insensitive(self) -> None:
        text = format_error_alert(
            component="test",
            error_message="test",
            severity="critical",
        )
        assert "CRITICAL" in text


class TestFormatBacktestSummary:
    def test_profitable(self) -> None:
        text = format_backtest_summary(
            instrument="NIFTY",
            total_trades=50,
            win_rate=0.65,
            total_return_pct=12.5,
            sharpe=1.8,
            max_drawdown_pct=8.2,
            start_date="2024-01-01",
            end_date="2024-06-01",
        )
        assert "Backtest Complete" in text
        assert "NIFTY" in text
        assert "65.0%" in text or "65%" in text
        assert "+12.50%" in text or "+12.5%" in text
        assert "1.80" in text or "1.8" in text
        assert "8.20%" in text or "8.2%" in text

    def test_loss_making(self) -> None:
        text = format_backtest_summary(
            instrument="BANKNIFTY",
            total_trades=20,
            win_rate=0.35,
            total_return_pct=-5.2,
            sharpe=-0.4,
            max_drawdown_pct=15.0,
            start_date="2024-03-01",
            end_date="2024-05-01",
            timeframe="5m",
        )
        assert "-5.20%" in text or "-5.2%" in text
        assert "5m" in text
