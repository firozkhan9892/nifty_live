"""Evidence & Trade Intelligence data models.

``SignalRecord`` is the single journal record for a signal's full
lifecycle: creation → confidence evaluation → accept/reject → risk
decision → entry → position open → mark-to-market → exit → realized
P&L → final outcome.  Rejected signals carry rejection metadata and
never reach the entry stages.  Statistics models describe the computed
report (calibration, rejection analytics, attribution, breakdowns).
"""

from __future__ import annotations

import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from alpha.common.events import SignalLifecycleStage
from alpha.common.utils import utc_now


class RejectionCategory(str, Enum):
    """Why a signal never reached execution."""

    VALIDATION_ERROR = "validation_error"
    CONFIDENCE_BELOW_THRESHOLD = "confidence_below_threshold"
    DEDUP_COOLDOWN = "dedup_cooldown"
    RISK_REJECTED = "risk_rejected"
    EXECUTION_REJECTED = "execution_rejected"
    ORDER_FAILED = "order_failed"
    SYSTEM_ERROR = "system_error"
    UNKNOWN = "unknown"


class MarketRegime(str, Enum):
    """Market regime captured at signal creation time."""

    TRENDING_UP = "trending_up"
    TRENDING_DOWN = "trending_down"
    RANGING = "ranging"
    VOLATILE = "volatile"
    UNKNOWN = "unknown"


class SignalOutcome(str, Enum):
    """Final outcome of a signal's lifecycle."""

    OPEN = "open"
    WIN = "win"
    LOSS = "loss"
    BREAKEVEN = "breakeven"
    CANCELLED = "cancelled"
    UNKNOWN = "unknown"


class LifecycleEvent(BaseModel):
    """A single recorded lifecycle stage transition."""

    stage: SignalLifecycleStage = Field(..., description="Stage reached")
    timestamp: datetime.datetime = Field(default_factory=utc_now, description="UTC transition time")
    details: dict[str, Any] = Field(default_factory=dict, description="Stage-specific context")


class SignalRecord(BaseModel):
    """A signal with its full measurable lifecycle.

    One record is persisted per generated signal.  Fields that do not
    apply to a rejected/never-entered signal keep their default values.
    """

    signal_id: str = Field(..., description="event_id of the originating SignalEvent")
    timestamp: datetime.datetime = Field(
        default_factory=utc_now, description="Signal creation time (UTC)"
    )
    symbol: str = Field(..., description="Instrument symbol")
    strategy_id: str = Field(default="", description="Strategy that produced the signal")
    action: str = Field(default="", description="BUY / SELL / HOLD / EXIT")
    direction: str = Field(default="", description="BULLISH / BEARISH / NEUTRAL")
    timeframe: str = Field(default="5m", description="Candle interval the signal ran on")

    # Entry context
    entry_price: float | None = Field(default=None, description="Entry execution price")
    entry_time: datetime.datetime | None = Field(default=None, description="Entry timestamp (UTC)")
    stop_loss: float | None = Field(default=None, description="Stop loss price")
    target1: float | None = Field(default=None, description="Target 1 price")
    target2: float | None = Field(default=None, description="Target 2 price")
    target3: float | None = Field(default=None, description="Target 3 price")

    # Confidence
    confidence: float = Field(default=0.0, description="Final signal confidence (0-100)")
    confidence_grade: str = Field(default="D", description="Confidence letter grade")
    ml_probability: float | None = Field(
        default=None, description="Raw ML model probability when the signal is ML-driven"
    )

    # Decision
    risk_decision: str = Field(default="", description="APPROVED / REJECTED / MODIFIED")
    risk_reason: str = Field(default="", description="Risk engine reason")
    rejection_reason: str = Field(default="", description="Why the signal was rejected")
    rejection_category: RejectionCategory = Field(
        default=RejectionCategory.UNKNOWN, description="Rejection classification"
    )

    # Regime
    market_regime: MarketRegime = Field(
        default=MarketRegime.UNKNOWN, description="Regime at signal creation"
    )

    # Exit
    exit_reason: str = Field(default="", description="Exit reason (ExitReason value)")
    exit_price: float | None = Field(default=None, description="Exit execution price")
    exit_time: datetime.datetime | None = Field(default=None, description="Exit timestamp (UTC)")
    holding_duration_minutes: float | None = Field(
        default=None, description="Entry-to-exit duration in minutes"
    )
    realized_pnl: float = Field(default=0.0, description="Realized P&L in INR")
    pnl_pct: float = Field(default=0.0, description="Realized P&L as % of entry value")

    # Excursion (worst / best case price movement while held)
    mae: float = Field(default=0.0, description="Maximum adverse excursion in price points")
    mfe: float = Field(default=0.0, description="Maximum favorable excursion in price points")
    mae_pct: float = Field(default=0.0, description="MAE as % of entry price")
    mfe_pct: float = Field(default=0.0, description="MFE as % of entry price")

    # Position
    quantity: int = Field(default=0, description="Filled quantity")
    commission: float = Field(default=0.0, description="Commission/fees")
    analytics_trade_id: str = Field(
        default="", description="trade_id of the linked analytics TradeRecord"
    )

    # Outcome
    outcome: SignalOutcome = Field(default=SignalOutcome.OPEN, description="Final outcome")
    calibration_bucket: str = Field(default="", description="Confidence calibration bucket label")

    lifecycle: list[LifecycleEvent] = Field(default_factory=list, description="Recorded stages")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Additional context")


# ---------------------------------------------------------------------------
# Statistics models
# ---------------------------------------------------------------------------


class BreakdownStats(BaseModel):
    """Statistics for a single dimension value (strategy/symbol/regime/...)."""

    key: str = Field(..., description="Dimension value")
    count: int = 0
    win_rate: float = 0.0
    profit_factor: float = 0.0
    total_pnl: float = 0.0
    avg_pnl: float = 0.0
    avg_confidence: float = 0.0
    avg_mae: float = 0.0
    avg_mfe: float = 0.0


class CalibrationBucketStats(BaseModel):
    """Observed win rate within a confidence bucket (calibration)."""

    label: str = Field(..., description="Bucket label, e.g. '90-94'")
    low: float = 0.0
    high: float = 100.0
    count: int = 0
    win_rate: float = 0.0
    avg_confidence: float = 0.0
    avg_pnl: float = 0.0
    calibration_error: float = Field(
        default=0.0, description="abs(avg_confidence - win_rate) — 0 = perfectly calibrated"
    )


class CategoryStats(BaseModel):
    """Counts for a single rejection category."""

    category: str = Field(..., description="RejectionCategory value")
    count: int = 0


class ReasonCount(BaseModel):
    """A rejection reason and how often it occurred."""

    reason: str = Field(..., description="Rejection reason string")
    count: int = 0


class RejectionAnalytics(BaseModel):
    """Rejected-signal analytics (record-only, never alters rejection behaviour)."""

    total_rejected: int = 0
    by_category: list[CategoryStats] = Field(default_factory=list)
    top_reasons: list[ReasonCount] = Field(default_factory=list)


class AttributionStats(BaseModel):
    """Strategy attribution: signal → decision → entry → exit → outcome."""

    strategy_id: str = Field(..., description="Strategy identifier")
    signals: int = 0
    accepted: int = 0
    rejected: int = 0
    executed: int = 0
    closed: int = 0
    win_rate: float = 0.0
    profit_factor: float = 0.0
    total_pnl: float = 0.0
    avg_confidence: float = 0.0
    avg_mae: float = 0.0
    avg_mfe: float = 0.0
    avg_holding_minutes: float = 0.0


class EvidenceReport(BaseModel):
    """Complete evidence / trade-intelligence report."""

    generated_at: datetime.datetime = Field(default_factory=utc_now)
    period_start: datetime.datetime | None = None
    period_end: datetime.datetime | None = None
    total_records: int = 0

    # Totals
    signals_created: int = 0
    signals_accepted: int = 0
    signals_rejected: int = 0
    executed_entries: int = 0
    closed_trades: int = 0
    incomplete_trades: int = 0

    # Performance
    win_rate: float = 0.0
    profit_factor: float = 0.0
    expectancy: float = 0.0
    total_pnl: float = 0.0
    gross_profit: float = 0.0
    gross_loss: float = 0.0
    avg_profit: float = 0.0
    avg_loss: float = 0.0
    payoff_ratio: float = 0.0
    max_drawdown: float = 0.0
    max_drawdown_pct: float = 0.0
    avg_holding_minutes: float = 0.0
    avg_mae: float = 0.0
    avg_mfe: float = 0.0
    avg_mae_pct: float = 0.0
    avg_mfe_pct: float = 0.0
    avg_risk_reward: float = 0.0

    # Breakdowns
    strategy_breakdown: list[BreakdownStats] = Field(default_factory=list)
    symbol_breakdown: list[BreakdownStats] = Field(default_factory=list)
    direction_breakdown: list[BreakdownStats] = Field(default_factory=list)
    timeframe_breakdown: list[BreakdownStats] = Field(default_factory=list)
    regime_breakdown: list[BreakdownStats] = Field(default_factory=list)

    # Calibration + rejections + attribution
    calibration: list[CalibrationBucketStats] = Field(default_factory=list)
    rejections: RejectionAnalytics = Field(default_factory=RejectionAnalytics)
    attribution: list[AttributionStats] = Field(default_factory=list)

    # Records
    records: list[SignalRecord] = Field(default_factory=list)
