"""Message formatters for Telegram notifications.

All formatters return plain text strings optimised for Indian market
traders. No HTML/Markdown formatting — Telegram plain text is the
most reliable delivery format.
"""

from __future__ import annotations

import datetime
from typing import Any

from alpha.common.events import (
    ExecutionEvent,
    KillSwitchEvent,
    RiskDecision,
    RiskDecisionEvent,
    SignalAction,
    SignalEvent,
)
from alpha.common.utils import format_timestamp


def redact_token(token: str, visible_chars: int = 4) -> str:
    """Redact a bot token for safe logging.

    Args:
        token: The full bot token.
        visible_chars: Number of characters to keep visible at the end.

    Returns:
        Redacted string like '...8765' or the original if too short.
    """
    if len(token) <= visible_chars:
        return token
    return "..." + token[-visible_chars:]


def format_signal_alert(event: SignalEvent) -> str:
    """Format a SignalEvent as a Telegram message.

    Args:
        event: The signal event to format.

    Returns:
        Multi-line message string.
    """
    action_emoji = _signal_emoji(event.action)
    lines = [
        "\U0001f4e1 Signal Alert",
        "",
        f"{action_emoji} {event.action.value} {event.instrument}",
        f"   Strategy: {event.strategy_id}",
        f"   Confidence: {event.confidence:.0%}",
        f"   Quantity: {event.quantity:,}",
    ]
    if event.reason:
        lines.append(f"   Reason: {event.reason}")
    lines.append(f"   Time: {format_timestamp(event.timestamp)}")
    return "\n".join(lines)


def format_risk_decision_alert(event: RiskDecisionEvent) -> str:
    """Format a RiskDecisionEvent as a Telegram message.

    Args:
        event: The risk decision event to format.

    Returns:
        Multi-line message string.
    """
    if event.decision == RiskDecision.APPROVED:
        header = "\u2705 Risk Approved"
    elif event.decision == RiskDecision.REJECTED:
        header = "\u274c Risk Rejected"
    else:
        header = "\u26a1 Risk Modified"

    lines = [
        header,
        "",
        f"   Decision: {event.decision.value}",
        f"   Qty Approved: {event.approved_quantity:,}",
        f"   Reason: {event.reason}",
    ]
    if event.risk_snapshot:
        snap = event.risk_snapshot
        daily = snap.get("daily_pnl_pct", 0.0)
        dd = snap.get("drawdown_pct", 0.0)
        lines.append(f"   Daily P&L: {daily:+.2f}%  |  Drawdown: {dd:.2f}%")
    lines.append(f"   Time: {format_timestamp(event.timestamp)}")
    return "\n".join(lines)


def format_execution_alert(event: ExecutionEvent) -> str:
    """Format an ExecutionEvent as a Telegram message.

    Args:
        event: The execution event to format.

    Returns:
        Multi-line message string.
    """
    status_emoji = _status_emoji(event.status)
    side_emoji = _side_emoji(event.side)
    lines = [
        "\U0001f4b0 Execution Update",
        "",
        f"{status_emoji} {side_emoji} {event.instrument}",
        f"   Status: {event.status.value}",
        f"   Filled: {event.filled_quantity:,} / {event.requested_quantity:,}",
    ]
    if event.avg_price > 0:
        lines.append(f"   Avg Price: \u20b9{event.avg_price:,.2f}")
    if event.slippage != 0.0:
        lines.append(f"   Slippage: {event.slippage:+.2f}")
    if event.reason:
        lines.append(f"   Note: {event.reason}")
    lines.append(f"   Time: {format_timestamp(event.timestamp)}")
    return "\n".join(lines)


def format_kill_switch_alert(event: KillSwitchEvent) -> str:
    """Format a KillSwitchEvent as a Telegram message.

    Args:
        event: The kill switch event to format.

    Returns:
        Multi-line plain-text message string.
    """
    severity = getattr(event.severity, "value", str(event.severity))
    components = ", ".join(event.affected_components) or "all"
    lines = [
        "\U0001f6a8 KILL SWITCH ACTIVATED",
        "",
        f"   Severity: {severity}",
        f"   Source: {event.trigger_source}",
        f"   Components: {components}",
        f"   Action: {event.action_taken}",
        f"   Reason: {event.reason}",
        f"   Time: {format_timestamp(event.timestamp)}",
    ]
    return "\n".join(lines)


def format_portfolio_summary(
    instrument: str,
    side: str,
    quantity: int,
    entry_price: float,
    current_price: float,
    unrealized_pnl: float,
    realized_pnl: float,
    total_pnl: float,
    timestamp: datetime.datetime | None = None,
) -> str:
    """Format a position/portfolio summary message.

    Args:
        instrument: Instrument identifier.
        side: Position side (LONG/SHORT).
        quantity: Current position quantity.
        entry_price: Average entry price.
        current_price: Latest market price.
        unrealized_pnl: Unrealized profit/loss.
        realized_pnl: Realized profit/loss.
        total_pnl: Total profit/loss.
        timestamp: Message timestamp (defaults to now).

    Returns:
        Multi-line message string.
    """
    pnl_emoji = "\U0001f4c8" if total_pnl >= 0 else "\U0001f4c9"
    ts = format_timestamp(timestamp) if timestamp else format_timestamp()
    lines = [
        f"{pnl_emoji} Portfolio Summary — {instrument}",
        "",
        f"   Side: {side}",
        f"   Qty: {quantity:,}",
        f"   Entry: \u20b9{entry_price:,.2f}",
        f"   LTP: \u20b9{current_price:,.2f}",
        f"   Unrealized P&L: \u20b9{unrealized_pnl:+,.2f}",
        f"   Realized P&L: \u20b9{realized_pnl:+,.2f}",
        f"   Total P&L: \u20b9{total_pnl:+,.2f}",
        f"   Time: {ts}",
    ]
    return "\n".join(lines)


def format_error_alert(
    component: str,
    error_message: str,
    severity: str = "ERROR",
    timestamp: datetime.datetime | None = None,
    context: dict[str, Any] | None = None,
) -> str:
    """Format a system error alert for Telegram.

    Args:
        component: Component that raised the error.
        error_message: The error message.
        severity: Severity level (ERROR, CRITICAL).
        timestamp: When the error occurred.
        context: Optional additional context key-value pairs.

    Returns:
        Multi-line message string.
    """
    ts = format_timestamp(timestamp) if timestamp else format_timestamp()
    level_emoji = "\U0001f525" if severity.upper() == "CRITICAL" else "\u26a0\ufe0f"
    lines = [
        f"{level_emoji} [{severity.upper()}] {component}",
        "",
        f"   {error_message}",
    ]
    if context:
        for key, value in context.items():
            lines.append(f"   {key}: {value}")
    lines.append(f"   Time: {ts}")
    return "\n".join(lines)


def format_backtest_summary(
    instrument: str,
    total_trades: int,
    win_rate: float,
    total_return_pct: float,
    sharpe: float,
    max_drawdown_pct: float,
    start_date: str,
    end_date: str,
    timeframe: str = "1d",
) -> str:
    """Format a backtest result summary for Telegram.

    Args:
        instrument: Instrument backtested.
        total_trades: Number of completed trades.
        win_rate: Win rate as a decimal (0-1).
        total_return_pct: Total return percentage.
        sharpe: Sharpe ratio.
        max_drawdown_pct: Maximum drawdown percentage.
        start_date: Backtest start date (YYYY-MM-DD).
        end_date: Backtest end date (YYYY-MM-DD).
        timeframe: Candle timeframe.

    Returns:
        Multi-line message string.
    """
    ret_emoji = "\U0001f4c8" if total_return_pct >= 0 else "\U0001f4c9"
    lines = [
        f"{ret_emoji} Backtest Complete — {instrument}",
        "",
        f"   Period: {start_date} to {end_date} ({timeframe})",
        f"   Trades: {total_trades}",
        f"   Win Rate: {win_rate:.1%}",
        f"   Return: {total_return_pct:+.2f}%",
        f"   Sharpe: {sharpe:.2f}",
        f"   Max DD: {max_drawdown_pct:.2f}%",
    ]
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------


def _signal_emoji(action: SignalAction) -> str:
    mapping = {
        SignalAction.BUY: "\U0001f7e2",
        SignalAction.SELL: "\U0001f534",
        SignalAction.HOLD: "\u26aa",
        SignalAction.EXIT: "\U0001f504",
    }
    return mapping.get(action, "\u2753")


def _status_emoji(status: Any) -> str:
    from alpha.common.events import OrderStatus

    mapping = {
        OrderStatus.FILLED: "\u2705",
        OrderStatus.REJECTED: "\u274c",
        OrderStatus.CANCELLED: "\U0001f6ab",
        OrderStatus.PARTIALLY_FILLED: "\U0001f504",
        OrderStatus.PENDING: "\u23f3",
        OrderStatus.SUBMITTED: "\U0001f4e8",
        OrderStatus.TIMEOUT: "\u23f3",
        OrderStatus.UNKNOWN: "\u2753",
        OrderStatus.EXPIRED: "\u23f0",
    }
    return mapping.get(status, "\u2753")


def _side_emoji(side: Any) -> str:
    if isinstance(side, SignalAction):
        if side == SignalAction.BUY:
            return "\U0001f7e2"
        elif side == SignalAction.SELL:
            return "\U0001f534"
    return "\u2796"
