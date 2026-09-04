"""Market data domain models.

All models use Pydantic for runtime validation and serialization.
"""

from __future__ import annotations

import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------


class InstrumentType(str, Enum):
    EQUITY = "EQUITY"
    INDEX = "INDEX"
    FUTURE = "FUTURE"
    OPTION = "OPTION"


class TimeFrame(str, Enum):
    TICK = "tick"
    M1 = "1m"
    M5 = "5m"
    M15 = "15m"
    M30 = "30m"
    H1 = "1h"
    H2 = "2h"
    D1 = "1d"
    W1 = "1w"


# Alias for user convenience
CandleInterval = TimeFrame


# ---------------------------------------------------------------------------
# Domain models
# ---------------------------------------------------------------------------


class Tick(BaseModel):
    """A single trade tick from the exchange."""

    instrument: str = Field(..., description="Instrument identifier (e.g. 'NIFTY')")
    price: float = Field(..., ge=0.0, description="Trade price")
    quantity: int = Field(..., ge=1, description="Number of shares/contracts traded")
    timestamp: datetime.datetime = Field(..., description="Exchange timestamp (UTC)")
    exchange_timestamp: datetime.datetime | None = Field(default=None, description="Exchange-provided timestamp")
    tick_id: str | None = Field(default=None, description="Unique tick identifier from exchange")
    buy_quantity: int | None = Field(default=None, ge=0, description="Buy-side quantity in this tick")
    sell_quantity: int | None = Field(default=None, ge=0, description="Sell-side quantity in this tick")


class Quote(BaseModel):
    """Best bid and ask for an instrument at a point in time."""

    instrument: str = Field(..., description="Instrument identifier")
    bid_price: float = Field(..., ge=0.0, description="Best bid price")
    ask_price: float = Field(..., ge=0.0, description="Best ask price")
    bid_quantity: int = Field(..., ge=0, description="Quantity available at best bid")
    ask_quantity: int = Field(..., ge=0, description="Quantity available at best ask")
    timestamp: datetime.datetime = Field(..., description="Quote timestamp (UTC)")

    @property
    def spread(self) -> float:
        """Bid-ask spread in points."""
        return round(self.ask_price - self.bid_price, 2)

    @property
    def mid_price(self) -> float:
        """Midpoint of bid and ask."""
        return round((self.bid_price + self.ask_price) / 2, 2)


class Candle(BaseModel):
    """OHLCV candlestick for a given interval."""

    instrument: str = Field(..., description="Instrument identifier")
    interval: TimeFrame = Field(..., description="Candle timeframe")
    open: float = Field(..., ge=0.0, description="Open price")
    high: float = Field(..., ge=0.0, description="High price")
    low: float = Field(..., ge=0.0, description="Low price")
    close: float = Field(..., ge=0.0, description="Close price")
    volume: int = Field(..., ge=0, description="Total traded volume")
    open_interest: int | None = Field(default=None, ge=0, description="Open interest (F&O only)")
    timestamp: datetime.datetime = Field(..., description="Candle open timestamp (UTC)")
    close_timestamp: datetime.datetime | None = Field(default=None, description="Candle close timestamp (UTC)")
    is_complete: bool = Field(default=False, description="True if this candle is closed and will not change")

    @property
    def body(self) -> float:
        """Absolute value of close - open."""
        return round(abs(self.close - self.open), 2)

    @property
    def range(self) -> float:
        """High - Low."""
        return round(self.high - self.low, 2)

    @property
    def is_bullish(self) -> bool:
        """True if close >= open."""
        return self.close >= self.open


class Instrument(BaseModel):
    """Tradable instrument definition."""

    symbol: str = Field(..., description="Trading symbol (e.g. 'NIFTY', 'RELIANCE')")
    name: str = Field(default="", description="Human-readable name")
    instrument_type: InstrumentType = Field(default=InstrumentType.INDEX, description="Instrument category")
    exchange: str = Field(default="NSE", description="Exchange code")
    lot_size: int = Field(default=1, ge=1, description="Minimum tradeable lot size")
    tick_size: float = Field(default=0.05, ge=0.0, description="Minimum price increment")
    expiry: datetime.date | None = Field(default=None, description="Expiry date for F&O instruments")
    strike: float | None = Field(default=None, ge=0.0, description="Strike price for options")
    option_type: str | None = Field(default=None, pattern=r"^(CE|PE)?$", description="Option type")
    is_active: bool = Field(default=True, description="Whether the instrument is currently tradeable")


class MarketDataSnapshot(BaseModel):
    """Point-in-time snapshot of all market data for one instrument."""

    instrument: str = Field(..., description="Instrument identifier")
    timestamp: datetime.datetime = Field(..., description="Snapshot timestamp (UTC)")
    last_tick: Tick | None = Field(default=None, description="Most recent trade")
    latest_quote: Quote | None = Field(default=None, description="Most recent quote")
    latest_candle: Candle | None = Field(default=None, description="Most recent completed candle")
    current_candle: Candle | None = Field(default=None, description="Currently forming candle (intraday)")
    daily_volume: int | None = Field(default=None, ge=0, description="Cumulative volume for the session")
    daily_high: float | None = Field(default=None, ge=0.0, description="Session high price")
    daily_low: float | None = Field(default=None, ge=0.0, description="Session low price")
    daily_open: float | None = Field(default=None, ge=0.0, description="Session open price")
    daily_close: float | None = Field(default=None, ge=0.0, description="Previous day close")
    change: float | None = Field(default=None, description="Price change from previous close")
    change_pct: float | None = Field(default=None, description="Percentage change from previous close")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Additional provider-specific data")
