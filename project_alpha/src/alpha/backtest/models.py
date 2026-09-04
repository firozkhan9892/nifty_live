from __future__ import annotations

import dataclasses
import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class BacktestMode(str, Enum):
    PAPER = "paper"
    LIVE = "live"


class ExitReason(str, Enum):
    SIGNAL = "signal"
    STOP_LOSS = "stop_loss"
    TAKE_PROFIT = "take_profit"
    TIME_EXIT = "time_exit"
    END_OF_DATA = "end_of_data"
    MANUAL = "manual"
    UNKNOWN = "unknown"


class BacktestConfig(BaseModel):
    start_date: datetime.date = Field(..., description="Backtest start date (inclusive)")
    end_date: datetime.date = Field(..., description="Backtest end date (inclusive)")
    initial_capital: float = Field(default=1_000_000.0, ge=1_000.0, description="Starting capital in INR")
    symbols: list[str] = Field(default_factory=lambda: ["NIFTY"], description="Instruments to trade")
    timeframe: str = Field(default="1d", description="Candle interval (e.g. '1d', '1h', '15m')")
    commission_pct: float = Field(default=0.0, ge=0.0, le=1.0, description="Commission as fraction of turnover")
    commission_fixed: float = Field(default=0.0, ge=0.0, description="Fixed commission per trade in INR")
    slippage_points: float = Field(default=0.0, ge=0.0, description="Slippage in price points per fill")
    execution_mode: BacktestMode = Field(default=BacktestMode.PAPER, description="Execution mode")
    risk_free_rate: float = Field(default=0.05, ge=0.0, description="Risk-free rate for Sharpe/Sortino")
    lot_size: int = Field(default=75, ge=1, description="Lot size for Indian markets")


class EquityPoint(BaseModel):
    timestamp: datetime.datetime = Field(..., description="Bar timestamp")
    equity: float = Field(..., description="Total portfolio equity (cash + market value)")
    cash: float = Field(..., description="Cash balance")
    exposure: float = Field(..., description="Total position market value")
    unrealized_pnl: float = Field(..., description="Unrealized profit/loss")
    drawdown: float = Field(..., description="Peak-to-trough drawdown in INR")
    drawdown_pct: float = Field(..., description="Drawdown as % of peak")


class TradeRecord(BaseModel):
    entry_time: datetime.datetime = Field(..., description="Trade entry timestamp")
    exit_time: datetime.datetime = Field(..., description="Trade exit timestamp")
    instrument: str = Field(..., description="Instrument symbol")
    side: str = Field(..., description="LONG or SHORT")
    entry_price: float = Field(..., ge=0.0, description="Entry price")
    exit_price: float = Field(..., ge=0.0, description="Exit price")
    quantity: int = Field(..., ge=0, description="Quantity traded")
    pnl: float = Field(..., description="Realized P&L in INR")
    pnl_pct: float = Field(..., description="Return as % of capital at risk")
    mae: float = Field(..., ge=0.0, description="Maximum adverse excursion in price points")
    mfe: float = Field(..., ge=0.0, description="Maximum favorable excursion in price points")
    holding_bars: int = Field(..., ge=0, description="Number of bars held")
    exit_reason: str = Field(default="signal", description="Reason for exit")
    commission: float = Field(default=0.0, description="Commission paid for this trade")
    entry_bar: int = Field(default=0, ge=0, description="Bar index at entry")
    exit_bar: int = Field(default=0, ge=0, description="Bar index at exit")
    strategy_id: str = Field(default="", description="Strategy that generated the signal")


class BacktestStatistics(BaseModel):
    total_return: float = Field(..., description="Total return as decimal")
    total_return_pct: float = Field(..., description="Total return as percentage")
    cagr: float = Field(..., description="Compound annual growth rate as decimal")
    annualized_volatility: float = Field(..., description="Annualized volatility of returns as decimal")
    sharpe_ratio: float = Field(..., description="Risk-adjusted return (risk-free adjusted)")
    sortino_ratio: float = Field(..., description="Downside risk-adjusted return")
    calmar_ratio: float = Field(..., description="Return / max drawdown")
    max_drawdown: float = Field(..., description="Maximum peak-to-trough drawdown in INR")
    max_drawdown_pct: float = Field(..., description="Maximum drawdown as % of peak")
    total_trades: int = Field(..., ge=0, description="Total number of completed trades")
    winners: int = Field(..., ge=0, description="Number of winning trades")
    losers: int = Field(..., ge=0, description="Number of losing trades")
    win_rate: float = Field(..., ge=0.0, le=1.0, description="Win rate as decimal")
    profit_factor: float = Field(..., description="Gross profit / gross loss")
    expectancy: float = Field(..., description="Average P&L per trade in INR")
    avg_win: float = Field(..., description="Average winning trade P&L in INR")
    avg_loss: float = Field(..., description="Average losing trade P&L in INR")
    largest_win: float = Field(..., description="Largest winning trade P&L in INR")
    largest_loss: float = Field(..., description="Largest losing trade P&L in INR")
    consecutive_wins: int = Field(..., ge=0, description="Maximum consecutive wins")
    consecutive_losses: int = Field(..., ge=0, description="Maximum consecutive losses")
    avg_holding_bars: float = Field(..., ge=0.0, description="Average holding period in bars")
    exposure_pct: float = Field(..., ge=0.0, le=100.0, description="Time in market as % of total bars")
    avg_mae: float = Field(..., description="Average MAE in price points")
    avg_mfe: float = Field(..., description="Average MFE in price points")
    final_capital: float = Field(..., description="Final portfolio value")
    total_commission: float = Field(..., description="Total commission paid")


class BacktestResult(BaseModel):
    config: BacktestConfig = Field(..., description="Backtest configuration")
    statistics: BacktestStatistics = Field(..., description="Performance statistics")
    equity_curve: list[EquityPoint] = Field(default_factory=list, description="Equity curve over time")
    trades: list[TradeRecord] = Field(default_factory=list, description="All completed trades")
    total_bars: int = Field(default=0, ge=0, description="Total number of bars processed")
    run_id: str = Field(default="", description="Backtest run identifier")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Additional run metadata")


@dataclasses.dataclass
class _OpenTrade:
    instrument: str
    side: str
    entry_time: datetime.datetime
    entry_price: float
    quantity: int
    entry_bar: int
    strategy_id: str = ""
    low_water_mark: float = 0.0
    high_water_mark: float = 0.0
    mae: float = 0.0
    mfe: float = 0.0
