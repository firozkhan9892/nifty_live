from __future__ import annotations

import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from alpha.common.utils import generate_uuid, utc_now
from alpha.portfolio.exceptions import PositionError


class TradeSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class PositionStatus(str, Enum):
    OPEN = "OPEN"
    CLOSED = "CLOSED"


class Trade(BaseModel):
    trade_id: str = Field(default_factory=generate_uuid, description="Unique trade identifier")
    instrument: str = Field(..., description="Instrument symbol (e.g. 'NIFTY')")
    side: TradeSide = Field(..., description="BUY or SELL")
    quantity: int = Field(..., gt=0, description="Number of shares/contracts")
    price: float = Field(..., ge=0.0, description="Execution price")
    timestamp: datetime.datetime = Field(default_factory=utc_now, description="Trade timestamp (UTC)")
    strategy_id: str = Field(default="", description="Strategy that generated this trade")
    commission: float = Field(default=0.0, ge=0.0, description="Trading commission/fees")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Additional trade data")

    @property
    def turnover(self) -> float:
        return round(self.quantity * self.price, 2)


class Position(BaseModel):
    position_id: str = Field(default_factory=generate_uuid, description="Unique position identifier")
    instrument: str = Field(..., description="Instrument symbol")
    side: TradeSide = Field(..., description="LONG (BUY) or SHORT (SELL)")
    quantity: int = Field(default=0, ge=0, description="Current position quantity")
    avg_entry_price: float = Field(default=0.0, ge=0.0, description="Volume-weighted average entry price")
    current_price: float = Field(default=0.0, ge=0.0, description="Latest market price for MTM")
    realized_pnl: float = Field(default=0.0, description="Cumulative realized P&L in INR")
    status: PositionStatus = Field(default=PositionStatus.OPEN, description="OPEN or CLOSED")
    trades: list[Trade] = Field(default_factory=list, description="All trades contributing to this position")
    strategy_id: str = Field(default="", description="Strategy that owns this position")
    opened_at: datetime.datetime = Field(default_factory=utc_now, description="Position open timestamp (UTC)")
    closed_at: datetime.datetime | None = Field(default=None, description="Position close timestamp (UTC)")

    @property
    def unrealized_pnl(self) -> float:
        if self.quantity == 0 or self.avg_entry_price == 0.0:
            return 0.0
        if self.side == TradeSide.BUY:
            return round((self.current_price - self.avg_entry_price) * self.quantity, 2)
        return round((self.avg_entry_price - self.current_price) * self.quantity, 2)

    @property
    def total_pnl(self) -> float:
        return round(self.realized_pnl + self.unrealized_pnl, 2)

    @property
    def market_value(self) -> float:
        return round(self.current_price * self.quantity, 2)

    @property
    def cost_basis(self) -> float:
        return round(self.avg_entry_price * self.quantity, 2)

    @property
    def return_pct(self) -> float:
        if self.cost_basis == 0:
            return 0.0
        return round((self.unrealized_pnl / self.cost_basis) * 100, 2)

    def add_trade(self, trade: Trade) -> None:
        if self.status == PositionStatus.CLOSED:
            raise PositionError(f"Cannot add trade to closed position {self.position_id}")

        self.trades.append(trade)

        if self.side == TradeSide.BUY:
            if trade.side == TradeSide.BUY:
                total_cost = self.avg_entry_price * self.quantity + trade.price * trade.quantity
                self.quantity += trade.quantity
                self.avg_entry_price = round(total_cost / self.quantity, 2)
            else:
                if trade.quantity > self.quantity:
                    raise PositionError(
                        f"Cannot sell {trade.quantity} when only {self.quantity} long"
                    )
                realized = round((trade.price - self.avg_entry_price) * trade.quantity, 2)
                self.realized_pnl += realized
                self.quantity -= trade.quantity
                if self.quantity == 0:
                    self.status = PositionStatus.CLOSED
                    self.closed_at = utc_now()
        else:
            if trade.side == TradeSide.SELL:
                total_cost = self.avg_entry_price * self.quantity + trade.price * trade.quantity
                self.quantity += trade.quantity
                self.avg_entry_price = round(total_cost / self.quantity, 2)
            else:
                if trade.quantity > self.quantity:
                    raise PositionError(
                        f"Cannot buy back {trade.quantity} when only {self.quantity} short"
                    )
                realized = round((self.avg_entry_price - trade.price) * trade.quantity, 2)
                self.realized_pnl += realized
                self.quantity -= trade.quantity
                if self.quantity == 0:
                    self.status = PositionStatus.CLOSED
                    self.closed_at = utc_now()

    def mark_to_market(self, price: float) -> None:
        if price < 0:
            raise PositionError(f"Invalid MTM price {price} for {self.instrument}")
        self.current_price = price


class PnLBreakdown(BaseModel):
    realized_pnl: float = Field(default=0.0, description="Cumulative realized P&L")
    unrealized_pnl: float = Field(default=0.0, description="Cumulative unrealized P&L")
    total_pnl: float = Field(default=0.0, description="Total P&L (realized + unrealized)")
    total_commission: float = Field(default=0.0, description="Total commission/fees paid")
    gross_pnl: float = Field(default=0.0, description="P&L before commissions")
    return_pct: float = Field(default=0.0, description="Return as percentage of initial capital")


class Portfolio(BaseModel):
    initial_capital: float = Field(default=1_000_000.0, ge=0.0, description="Starting capital in INR")
    cash: float = Field(default=1_000_000.0, ge=0.0, description="Current cash balance in INR")
    positions: dict[str, Position] = Field(
        default_factory=dict, description="Active and closed positions keyed by position_id"
    )
    strategy_positions: dict[str, list[str]] = Field(
        default_factory=dict, description="Map of strategy_id to list of position_ids"
    )

    @property
    def total_exposure(self) -> float:
        return round(sum(p.market_value for p in self.active_positions), 2)

    @property
    def total_value(self) -> float:
        return round(self.cash + self.total_exposure, 2)

    @property
    def total_realized_pnl(self) -> float:
        return round(sum(p.realized_pnl for p in self.positions.values()), 2)

    @property
    def total_unrealized_pnl(self) -> float:
        return round(sum(p.unrealized_pnl for p in self.positions.values() if p.status == PositionStatus.OPEN), 2)

    @property
    def total_pnl(self) -> float:
        return round(self.total_realized_pnl + self.total_unrealized_pnl, 2)

    @property
    def active_positions(self) -> list[Position]:
        return [p for p in self.positions.values() if p.status == PositionStatus.OPEN]

    @property
    def closed_positions(self) -> list[Position]:
        return [p for p in self.positions.values() if p.status == PositionStatus.CLOSED]

    @property
    def exposure_pct(self) -> float:
        if self.initial_capital == 0:
            return 0.0
        return round((self.total_exposure / self.initial_capital) * 100, 2)

    @property
    def return_pct(self) -> float:
        if self.initial_capital == 0:
            return 0.0
        return round((self.total_pnl / self.initial_capital) * 100, 2)

    @property
    def pnl_breakdown(self) -> PnLBreakdown:
        total_comm = round(sum(
            t.commission for p in self.positions.values() for t in p.trades
        ), 2)
        gross = round(self.total_pnl + total_comm, 2)
        return PnLBreakdown(
            realized_pnl=self.total_realized_pnl,
            unrealized_pnl=self.total_unrealized_pnl,
            total_pnl=self.total_pnl,
            total_commission=total_comm,
            gross_pnl=gross,
            return_pct=self.return_pct,
        )

    def add_position(self, position: Position) -> None:
        self.positions[position.position_id] = position
        if position.strategy_id:
            self.strategy_positions.setdefault(position.strategy_id, []).append(position.position_id)

    def get_strategy_positions(self, strategy_id: str) -> list[Position]:
        pids = self.strategy_positions.get(strategy_id, [])
        return [self.positions[pid] for pid in pids if pid in self.positions]

    def get_instrument_position(self, instrument: str) -> Position | None:
        for p in self.active_positions:
            if p.instrument == instrument:
                return p
        return None

    def peak_value(self) -> float:
        return max(p.current_price * p.quantity for p in self.positions.values()) if self.positions else self.initial_capital


class PortfolioSnapshot(BaseModel):
    timestamp: datetime.datetime = Field(default_factory=utc_now, description="Snapshot timestamp (UTC)")
    total_value: float = Field(..., description="Total portfolio value in INR")
    cash: float = Field(..., description="Cash balance in INR")
    total_exposure: float = Field(..., description="Total position market value in INR")
    exposure_pct: float = Field(..., description="Exposure as % of initial capital")
    total_realized_pnl: float = Field(..., description="Cumulative realized P&L")
    total_unrealized_pnl: float = Field(..., description="Cumulative unrealized P&L")
    total_pnl: float = Field(..., description="Total P&L")
    return_pct: float = Field(..., description="Return as % of initial capital")
    open_position_count: int = Field(..., description="Number of open positions")
    pnl_breakdown: PnLBreakdown = Field(default_factory=PnLBreakdown, description="Detailed P&L breakdown")

    @classmethod
    def from_portfolio(cls, portfolio: Portfolio) -> PortfolioSnapshot:
        return cls(
            total_value=portfolio.total_value,
            cash=portfolio.cash,
            total_exposure=portfolio.total_exposure,
            exposure_pct=portfolio.exposure_pct,
            total_realized_pnl=portfolio.total_realized_pnl,
            total_unrealized_pnl=portfolio.total_unrealized_pnl,
            total_pnl=portfolio.total_pnl,
            return_pct=portfolio.return_pct,
            open_position_count=len(portfolio.active_positions),
            pnl_breakdown=portfolio.pnl_breakdown,
        )
