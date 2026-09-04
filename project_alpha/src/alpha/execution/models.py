from __future__ import annotations

import datetime
from enum import Enum

from pydantic import BaseModel, Field

from alpha.common.utils import generate_uuid, utc_now
from alpha.execution.exceptions import OrderValidationError


class OrderSide(str, Enum):
    BUY = "BUY"
    SELL = "SELL"


class OrderType(str, Enum):
    MARKET = "MARKET"
    LIMIT = "LIMIT"
    SL_MARKET = "SL_MARKET"
    SL_LIMIT = "SL_LIMIT"


class TimeInForce(str, Enum):
    DAY = "DAY"
    IOC = "IOC"
    GTC = "GTC"


class OrderStatus(str, Enum):
    # Lifecycle (P0-3).  Ordered roughly by progression.
    #
    # CREATED    — order exists locally, not yet policy/gate validated.
    # VALIDATED  — passed the pre-trade gate / risk / policy checks.
    # SUBMITTING — a submit call is in flight to the broker.
    # SUBMITTED  — the broker accepted the submission.
    # OPEN       — the broker holds the order live in the market.
    # PARTIALLY_FILLED / FILLED — execution progress.
    # REJECTED / CANCELLED / EXPIRED / FAILED — terminal.
    # UNKNOWN / TIMEOUT — *unresolved*: the broker outcome could not be
    #   determined.  They are never treated as REJECTED, never blindly
    #   resubmitted, and can only move to a definitive state after
    #   broker/local reconciliation confirms the outcome.
    CREATED = "CREATED"
    VALIDATED = "VALIDATED"
    SUBMITTING = "SUBMITTING"
    SUBMITTED = "SUBMITTED"
    OPEN = "OPEN"
    PARTIALLY_FILLED = "PARTIALLY_FILLED"
    FILLED = "FILLED"
    REJECTED = "REJECTED"
    CANCELLED = "CANCELLED"
    EXPIRED = "EXPIRED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    TIMEOUT = "TIMEOUT"


# Order lifecycle state machine (P0-3).
#
# - CREATED is the pre-submission state: the order exists locally but nothing
#   has been sent to the broker.
# - VALIDATED means the pre-trade gate / risk / policy checks passed.
# - SUBMITTING means a submit call is in flight to the broker.
# - SUBMITTED means a submit call was made and the broker acknowledged receipt.
# - OPEN means the broker accepted the order and it is live in the market.
# - TIMEOUT and UNKNOWN are *unresolved* states: the broker outcome could not
#   be determined (timeout, ambiguous response, connection failure). They are
#   never treated as REJECTED, never blindly resubmitted, and can only move to
#   a definitive state after broker/local reconciliation confirms the outcome.
# - FILLED, REJECTED, CANCELLED, EXPIRED, FAILED are terminal.
_VALID_TRANSITIONS: dict[OrderStatus, set[OrderStatus]] = {
    OrderStatus.CREATED: {
        OrderStatus.VALIDATED,
        OrderStatus.SUBMITTING,
        OrderStatus.SUBMITTED,
        OrderStatus.REJECTED,
        OrderStatus.CANCELLED,
        OrderStatus.FAILED,
        OrderStatus.UNKNOWN,
        OrderStatus.TIMEOUT,
    },
    OrderStatus.VALIDATED: {
        OrderStatus.SUBMITTING,
        OrderStatus.REJECTED,
        OrderStatus.CANCELLED,
        OrderStatus.FAILED,
        OrderStatus.UNKNOWN,
        OrderStatus.TIMEOUT,
    },
    OrderStatus.SUBMITTING: {
        OrderStatus.SUBMITTED,
        OrderStatus.OPEN,
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
        OrderStatus.REJECTED,
        OrderStatus.CANCELLED,
        OrderStatus.FAILED,
        OrderStatus.UNKNOWN,
        OrderStatus.TIMEOUT,
        OrderStatus.EXPIRED,
    },
    OrderStatus.SUBMITTED: {
        OrderStatus.OPEN,
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
        OrderStatus.REJECTED,
        OrderStatus.CANCELLED,
        OrderStatus.UNKNOWN,
        OrderStatus.TIMEOUT,
        OrderStatus.EXPIRED,
        OrderStatus.FAILED,
    },
    OrderStatus.OPEN: {
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
        OrderStatus.REJECTED,
        OrderStatus.CANCELLED,
        OrderStatus.UNKNOWN,
        OrderStatus.TIMEOUT,
        OrderStatus.EXPIRED,
    },
    OrderStatus.PARTIALLY_FILLED: {
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
        OrderStatus.REJECTED,
        OrderStatus.CANCELLED,
        OrderStatus.UNKNOWN,
        OrderStatus.TIMEOUT,
        OrderStatus.EXPIRED,
    },
    OrderStatus.FILLED: set(),
    OrderStatus.REJECTED: set(),
    OrderStatus.CANCELLED: set(),
    OrderStatus.EXPIRED: set(),
    OrderStatus.FAILED: set(),
    # Unresolved orders may only move to a definitive state via reconciliation.
    OrderStatus.TIMEOUT: {
        OrderStatus.OPEN,
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
        OrderStatus.REJECTED,
        OrderStatus.CANCELLED,
        OrderStatus.UNKNOWN,
        OrderStatus.EXPIRED,
    },
    OrderStatus.UNKNOWN: {
        OrderStatus.OPEN,
        OrderStatus.PARTIALLY_FILLED,
        OrderStatus.FILLED,
        OrderStatus.REJECTED,
        OrderStatus.CANCELLED,
        OrderStatus.EXPIRED,
    },
}


class Fill(BaseModel):
    fill_id: str = Field(default_factory=generate_uuid, description="Unique fill identifier")
    order_id: str = Field(..., description="Order identifier this fill belongs to")
    quantity: int = Field(..., gt=0, description="Quantity filled in this execution")
    price: float = Field(..., ge=0.0, description="Fill price")
    timestamp: datetime.datetime = Field(
        default_factory=utc_now,
        description="Fill timestamp (UTC)",
    )


class Order(BaseModel):
    order_id: str = Field(
        default_factory=generate_uuid,
        description="System-assigned order identifier",
    )
    signal_id: str = Field(default="", description="event_id of the originating SignalEvent")
    instrument: str = Field(..., description="Instrument symbol")
    side: OrderSide = Field(..., description="BUY or SELL")
    order_type: OrderType = Field(..., description="MARKET, LIMIT, SL_MARKET, or SL_LIMIT")
    quantity: int = Field(..., gt=0, description="Requested quantity")
    price: float = Field(default=0.0, ge=0.0, description="Price for LIMIT/SL_LIMIT orders")
    stop_price: float = Field(default=0.0, ge=0.0, description="Trigger price for SL orders")
    time_in_force: TimeInForce = Field(
        default=TimeInForce.DAY,
        description="Time-in-force instruction",
    )
    status: OrderStatus = Field(default=OrderStatus.CREATED, description="Current order status")
    filled_quantity: int = Field(default=0, ge=0, description="Cumulative filled quantity")
    avg_fill_price: float = Field(
        default=0.0,
        ge=0.0,
        description="Volume-weighted average fill price",
    )
    fills: list[Fill] = Field(default_factory=list, description="All fills for this order")
    broker_order_id: str = Field(default="", description="Broker-assigned order identifier")
    reject_reason: str = Field(default="", description="Rejection reason if applicable")
    unknown_reason: str = Field(
        default="",
        description="Why the order outcome is undetermined (TIMEOUT/UNKNOWN)",
    )
    strategy_id: str = Field(default="", description="Strategy that generated the signal")
    intent_key: str = Field(
        default="",
        description=(
            "Deterministic idempotency key derived from the trading intent "
            "(strategy|instrument|side|order_type), independent of the "
            "per-execution order UUID"
        ),
    )
    created_at: datetime.datetime = Field(
        default_factory=utc_now,
        description="Order creation timestamp (UTC)",
    )
    updated_at: datetime.datetime = Field(
        default_factory=utc_now,
        description="Last update timestamp (UTC)",
    )

    @property
    def remaining_quantity(self) -> int:
        return max(0, self.quantity - self.filled_quantity)

    @property
    def is_complete(self) -> bool:
        return self.status in (
            OrderStatus.FILLED,
            OrderStatus.REJECTED,
            OrderStatus.CANCELLED,
            OrderStatus.EXPIRED,
            OrderStatus.FAILED,
        )

    @property
    def is_unresolved(self) -> bool:
        """True when the broker outcome cannot be determined yet."""
        return self.status in (OrderStatus.TIMEOUT, OrderStatus.UNKNOWN)

    @property
    def is_active(self) -> bool:
        """True when the order is in flight or its outcome is not final.

        CREATED/VALIDATED are intentionally excluded: a pre-submission order
        must not block conflicting orders (it has not yet reached the broker).
        """
        return self.status in (
            OrderStatus.SUBMITTING,
            OrderStatus.SUBMITTED,
            OrderStatus.OPEN,
            OrderStatus.PARTIALLY_FILLED,
            OrderStatus.TIMEOUT,
            OrderStatus.UNKNOWN,
        )

    def transition(self, new_status: OrderStatus) -> None:
        if new_status == self.status:
            return
        allowed = _VALID_TRANSITIONS.get(self.status, set())
        if new_status not in allowed:
            raise OrderValidationError(
                f"Cannot transition order {self.order_id} from "
                f"{self.status.value} to {new_status.value}"
            )
        self.status = new_status
        self.updated_at = utc_now()

    def add_fill(self, fill: Fill) -> None:
        if self.status not in (OrderStatus.OPEN, OrderStatus.PARTIALLY_FILLED):
            raise OrderValidationError(
                f"Cannot add fill to order {self.order_id} in status {self.status.value}"
            )
        self.fills.append(fill)
        self.filled_quantity += fill.quantity
        total_cost = (
            self.avg_fill_price * (self.filled_quantity - fill.quantity)
            + fill.price * fill.quantity
        )
        self.avg_fill_price = round(total_cost / self.filled_quantity, 2)
        if self.filled_quantity >= self.quantity:
            self.transition(OrderStatus.FILLED)
        elif self.status == OrderStatus.OPEN:
            self.transition(OrderStatus.PARTIALLY_FILLED)

    def reject(self, reason: str) -> None:
        self.transition(OrderStatus.REJECTED)
        self.reject_reason = reason
        self.updated_at = utc_now()

    def cancel(self) -> None:
        self.transition(OrderStatus.CANCELLED)
        self.updated_at = utc_now()

    def mark_timeout(self, reason: str) -> None:
        """Mark the order TIMEOUT (broker outcome undetermined)."""
        self.transition(OrderStatus.TIMEOUT)
        self.unknown_reason = reason
        self.updated_at = utc_now()

    def mark_unknown(self, reason: str) -> None:
        """Mark the order UNKNOWN (broker outcome cannot be determined)."""
        self.transition(OrderStatus.UNKNOWN)
        self.unknown_reason = reason
        self.updated_at = utc_now()


class OrderRequest(BaseModel):
    client_order_id: str = Field(..., description="Client-assigned order identifier (our order_id)")
    instrument: str = Field(..., description="Instrument symbol")
    side: OrderSide = Field(..., description="BUY or SELL")
    order_type: OrderType = Field(..., description="Order type")
    quantity: int = Field(..., gt=0, description="Quantity to trade")
    price: float = Field(default=0.0, ge=0.0, description="Limit price (0 for MARKET)")
    stop_price: float = Field(default=0.0, ge=0.0, description="Stop trigger price")
    time_in_force: TimeInForce = Field(default=TimeInForce.DAY, description="Time-in-force")

    def validate_request(self) -> None:
        errors: list[str] = []
        if not self.instrument:
            errors.append("Instrument is required")
        if self.quantity <= 0:
            errors.append("Quantity must be positive")
        if self.order_type in (OrderType.LIMIT, OrderType.SL_LIMIT) and self.price <= 0:
            errors.append(f"Price required for {self.order_type.value} order")
        if self.order_type in (OrderType.SL_MARKET, OrderType.SL_LIMIT) and self.stop_price <= 0:
            errors.append(f"Stop price required for {self.order_type.value} order")
        if errors:
            raise OrderValidationError("; ".join(errors))


class OrderResult(BaseModel):
    client_order_id: str = Field(..., description="Our internal order ID")
    broker_order_id: str = Field(default="", description="Broker-assigned order ID")
    status: OrderStatus = Field(..., description="Order status from broker")
    filled_quantity: int = Field(default=0, ge=0, description="Quantity filled")
    avg_fill_price: float = Field(default=0.0, ge=0.0, description="Average fill price")
    fills: list[Fill] = Field(default_factory=list, description="Fills from this submission")
    reject_reason: str = Field(default="", description="Rejection reason")


class ExecutionReport(BaseModel):
    order: Order = Field(..., description="Internal order state")
    result: OrderResult = Field(..., description="Broker result")
    slippage: float = Field(default=0.0, description="Slippage in points")
