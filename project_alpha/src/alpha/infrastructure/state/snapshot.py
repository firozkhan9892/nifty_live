"""Pydantic models for the safety state snapshot (P0-6)."""

from __future__ import annotations

import datetime

from pydantic import BaseModel, Field

from alpha.common.utils import utc_now
from alpha.portfolio.models import Portfolio, TradeSide


def utc_now_dt() -> datetime.datetime:
    return utc_now()


class RiskState(BaseModel):
    """Risk-engine state snapshot — kill switch, daily loss, cooldown, drawdown."""

    kill_switch_active: bool = Field(default=False, description="Kill switch active flag")
    kill_switch_reason: str = Field(
        default="", description="Human-readable reason if kill switch is active"
    )
    kill_switches: dict[str, str] = Field(
        default_factory=dict,
        description="Mapping of independently tripped kill-switch domain -> reason",
    )
    daily_realized_pnl: float = Field(
        default=0.0, description="Cumulative realized P&L for the current day"
    )
    daily_loss_date: datetime.date | None = Field(
        default=None,
        description="Date when the daily realized P&L was last reset (None = today or unset)",
    )
    cooldown_last_loss_time: datetime.datetime | None = Field(
        default=None,
        description="Timestamp of the most recent losing trade, for cooldown rule",
    )
    drawdown_peak_value: float = Field(
        default=0.0,
        description="Peak portfolio total_value observed, for max drawdown rule",
    )
    circuit_breaker_tripped: bool = Field(
        default=False,
        description="Circuit breaker detector is tripped for the current session",
    )
    circuit_breaker_reason: str = Field(
        default="",
        description="Reason recorded when the circuit breaker tripped",
    )
    circuit_breaker_session_date: datetime.date | None = Field(
        default=None,
        description="Session date on which the circuit breaker tripped (None = not tripped)",
    )


class BrokerPositionState(BaseModel):
    """A single broker-reported position, persisted for restart recovery."""

    instrument: str = Field(..., description="Instrument symbol (e.g. 'NIFTY')")
    side: TradeSide = Field(..., description="LONG (BUY) or SHORT (SELL)")
    quantity: int = Field(default=0, ge=0, description="Current position quantity")
    avg_entry_price: float = Field(
        default=0.0, ge=0.0, description="Volume-weighted average entry price"
    )


class ReconcileState(BaseModel):
    """Last position-reconciliation result, persisted for audit and gate checks."""

    last_status: str = Field(
        default="", description='Last reconciliation status: "", "ok", or "failed"'
    )
    status: str = Field(
        default="",
        description=(
            "Structured verdict from the reconciler: one of CONSISTENT, "
            "CORRECTED, MISMATCH, UNRESOLVED, BROKER_UNAVAILABLE. Empty when no "
            "reconciliation has run yet."
        ),
    )
    resolution_status: str = Field(
        default="pending",
        description='Resolution status: "ok", "unresolved", or "feed_unavailable"',
    )
    instruments_checked: list[str] = Field(
        default_factory=list, description="Instruments checked in the last pass"
    )
    discrepancies: list[str] = Field(
        default_factory=list, description="Discrepancies found in the last pass"
    )
    details: str = Field(default="", description="Human-readable reconciliation details")
    checked_at: datetime.datetime | None = Field(
        default=None,
        description="Timestamp of the last reconciliation pass (UTC ISO)",
    )
    corrected_count: int = Field(
        default=0,
        description="Number of positions corrected to broker truth in the last pass",
    )
    unexpected_count: int = Field(
        default=0,
        description="Number of broker-only positions found in the last pass",
    )
    missing_count: int = Field(
        default=0,
        description="Number of local-only (stale) positions found in the last pass",
    )
    order_mismatch_count: int = Field(
        default=0,
        description="Number of order/broker mismatches found in the last pass",
    )
    unresolved_order_count: int = Field(
        default=0,
        description="Number of orders left unresolved after the last pass",
    )


class SafetyStateSnapshot(BaseModel):
    """Full safety state snapshot — persisted atomically across process restarts."""

    version: int = Field(default=1, description="Schema version; only version==1 is accepted")
    saved_at: datetime.datetime = Field(
        default_factory=utc_now_dt, description="When this snapshot was saved (UTC)"
    )
    portfolio: Portfolio = Field(..., description="Current portfolio state")
    risk: RiskState = Field(
        default_factory=RiskState, description="Risk-engine state at snapshot time"
    )
    broker_positions: list[BrokerPositionState] = Field(
        default_factory=list,
        description="Broker-reported positions at snapshot time (paper only)",
    )
    reconciliation: ReconcileState = Field(
        default_factory=ReconcileState,
        description="Last position reconciliation result",
    )
