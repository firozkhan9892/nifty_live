"""Analytics data models.

TradeRecord stores every completed trade with full context.
PerformanceReport aggregates all computed statistics.
"""

from __future__ import annotations

import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class TradeResult(str, Enum):
    """Outcome of a completed trade."""

    OPEN = "OPEN"
    WIN = "WIN"
    LOSS = "LOSS"
    TARGET1 = "TARGET1"
    TARGET2 = "TARGET2"
    STOPLOSS = "STOPLOSS"
    BREAKEVEN = "BREAKEVEN"
    CANCELLED = "CANCELLED"


class TradeRecord(BaseModel):
    """A single recorded trade with entry/exit data and market context."""

    trade_id: str = Field(..., description="Unique trade identifier")
    symbol: str = Field(..., description="Instrument symbol")
    strategy: str = Field(default="", description="Strategy that generated the trade")
    side: str = Field(..., description="BUY or SELL")

    # Entry
    entry_price: float = Field(default=0.0, description="Entry execution price")
    entry_time: datetime.datetime | None = Field(default=None, description="Entry timestamp (UTC)")

    # Exit
    exit_price: float | None = Field(default=None, description="Exit execution price")
    exit_time: datetime.datetime | None = Field(default=None, description="Exit timestamp (UTC)")
    duration_minutes: float | None = Field(default=None, description="Trade duration in minutes")

    # Targets
    stop_loss: float | None = Field(default=None, description="Stop loss price")
    target1: float | None = Field(default=None, description="Target 1 price")
    target2: float | None = Field(default=None, description="Target 2 price")
    target3: float | None = Field(default=None, description="Target 3 price")

    # Confidence
    confidence: float = Field(default=0.0, description="Signal confidence (0-100)")
    grade: str = Field(default="D", confidence="Confidence grade")

    # Indicators at entry
    rsi: float | None = Field(default=None, description="RSI at entry")
    adx: float | None = Field(default=None, description="ADX at entry")
    volume_status: str = Field(default="", description="Volume status: High/Normal/Low")
    htf_trend: str = Field(default="", description="Higher timeframe trend: Bullish/Bearish/Neutral")
    vwap_status: str = Field(default="", description="VWAP position: Above/Below/Near")

    # Risk/Reward
    risk_reward: float | None = Field(default=None, description="Risk/reward ratio")

    # Outcome
    result: TradeResult = Field(default=TradeResult.OPEN, description="Trade outcome")
    pnl: float = Field(default=0.0, description="Realized P&L")
    pnl_pct: float = Field(default=0.0, description="P&L as percentage")

    # Metadata
    quantity: int = Field(default=0, description="Trade quantity")
    commission: float = Field(default=0.0, description="Commission/fees")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Additional data")


class BucketStats(BaseModel):
    """Statistics for a single bucket (e.g., ADX 20-25, Grade A)."""

    label: str
    count: int = 0
    win_rate: float = 0.0
    avg_rr: float = 0.0
    avg_pnl: float = 0.0
    profit_factor: float = 0.0
    avg_confidence: float = 0.0


class TimeBucketStats(BaseModel):
    """Statistics for a time period."""

    label: str
    count: int = 0
    win_rate: float = 0.0
    avg_pnl: float = 0.0
    total_pnl: float = 0.0


class EquityPoint(BaseModel):
    """Single point on the equity curve."""

    timestamp: datetime.datetime
    equity: float
    pnl: float
    drawdown: float


class MonthlyStats(BaseModel):
    """Monthly performance summary."""

    month: str
    trades: int = 0
    wins: int = 0
    win_rate: float = 0.0
    total_pnl: float = 0.0
    avg_pnl: float = 0.0


class StrategyStats(BaseModel):
    """Performance statistics for a single strategy."""

    strategy_id: str
    trades: int = 0
    win_rate: float = 0.0
    profit_factor: float = 0.0
    avg_confidence: float = 0.0
    avg_rr: float = 0.0
    total_pnl: float = 0.0


class ConfidenceStats(BaseModel):
    """Confidence distribution analytics."""

    average: float = 0.0
    median: float = 0.0
    highest: float = 0.0
    lowest: float = 0.0
    distribution: list[BucketStats] = Field(default_factory=list)


class PerformanceReport(BaseModel):
    """Complete performance report with all analytics."""

    # Metadata
    generated_at: datetime.datetime = Field(default_factory=datetime.datetime.utcnow)
    period_start: datetime.datetime | None = None
    period_end: datetime.datetime | None = None
    total_records: int = 0

    # General
    total_signals: int = 0
    buy_count: int = 0
    sell_count: int = 0
    rejected_signals: int = 0
    executed_trades: int = 0
    cancelled_trades: int = 0

    # Performance
    win_rate: float = 0.0
    loss_rate: float = 0.0
    wins: int = 0
    losses: int = 0
    avg_profit: float = 0.0
    avg_loss: float = 0.0
    avg_trade_duration: float = 0.0
    expectancy: float = 0.0
    profit_factor: float = 0.0
    max_drawdown: float = 0.0
    max_drawdown_pct: float = 0.0
    recovery_factor: float = 0.0
    sharpe_ratio: float = 0.0
    avg_risk_reward: float = 0.0
    total_pnl: float = 0.0
    gross_profit: float = 0.0
    gross_loss: float = 0.0

    # Confidence
    confidence_stats: ConfidenceStats = Field(default_factory=ConfidenceStats)

    # Distributions
    grade_distribution: list[BucketStats] = Field(default_factory=list)
    strategy_performance: list[StrategyStats] = Field(default_factory=list)

    # Time analysis
    hourly_stats: list[TimeBucketStats] = Field(default_factory=list)
    daily_stats: list[TimeBucketStats] = Field(default_factory=list)
    monthly_stats: list[MonthlyStats] = Field(default_factory=list)

    # Indicator analytics
    adx_buckets: list[BucketStats] = Field(default_factory=list)
    rsi_buckets: list[BucketStats] = Field(default_factory=list)
    volume_buckets: list[BucketStats] = Field(default_factory=list)
    htf_buckets: list[BucketStats] = Field(default_factory=list)
    vwap_buckets: list[BucketStats] = Field(default_factory=list)

    # Equity curve
    equity_curve: list[EquityPoint] = Field(default_factory=list)

    # Trade records
    trades: list[TradeRecord] = Field(default_factory=list)
