"""Notification layer for Project Alpha.

Provides Telegram-based alerts for signals, risk decisions, executions,
errors, and portfolio summaries. All notifications are optional and
disabled by default.
"""

from alpha.notifications.formatting import (
    format_backtest_summary,
    format_error_alert,
    format_execution_alert,
    format_portfolio_summary,
    format_risk_decision_alert,
    format_signal_alert,
    redact_token,
)
from alpha.notifications.telegram import TelegramNotifier

__all__ = [
    "TelegramNotifier",
    "format_signal_alert",
    "format_risk_decision_alert",
    "format_execution_alert",
    "format_portfolio_summary",
    "format_error_alert",
    "format_backtest_summary",
    "redact_token",
]
