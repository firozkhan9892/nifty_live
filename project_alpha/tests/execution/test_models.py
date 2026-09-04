
import pytest
from pydantic import ValidationError

from alpha.execution.exceptions import OrderValidationError
from alpha.execution.models import (
    Fill,
    Order,
    OrderRequest,
    OrderResult,
    OrderSide,
    OrderStatus,
    OrderType,
    TimeInForce,
)


def _make_order(quantity: int = 10) -> Order:
    return Order(
        instrument="NIFTY",
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        quantity=quantity,
    )


class TestOrderSide:
    def test_values(self):
        assert OrderSide.BUY.value == "BUY"
        assert OrderSide.SELL.value == "SELL"


class TestOrderType:
    def test_values(self):
        assert OrderType.MARKET.value == "MARKET"
        assert OrderType.LIMIT.value == "LIMIT"
        assert OrderType.SL_MARKET.value == "SL_MARKET"
        assert OrderType.SL_LIMIT.value == "SL_LIMIT"


class TestTimeInForce:
    def test_values(self):
        assert TimeInForce.DAY.value == "DAY"
        assert TimeInForce.IOC.value == "IOC"
        assert TimeInForce.GTC.value == "GTC"


class TestOrderModel:
    def test_create_minimal_order(self):
        order = _make_order(quantity=50)
        assert order.status == OrderStatus.CREATED
        assert order.filled_quantity == 0
        assert order.remaining_quantity == 50
        assert order.avg_fill_price == 0.0
        assert len(order.order_id) == 32

    def test_create_limit_order(self):
        order = Order(
            instrument="NIFTY", side=OrderSide.BUY, order_type=OrderType.LIMIT,
            quantity=50, price=19500.0,
        )
        assert order.price == 19500.0

    def test_remaining_quantity(self):
        order = _make_order(quantity=100)
        assert order.remaining_quantity == 100
        order.filled_quantity = 30
        assert order.remaining_quantity == 70

    def test_is_complete(self):
        order = _make_order()
        assert not order.is_complete
        order.status = OrderStatus.FILLED
        assert order.is_complete
        order.status = OrderStatus.REJECTED
        assert order.is_complete
        order.status = OrderStatus.CANCELLED
        assert order.is_complete

    def test_instrument_required(self):
        with pytest.raises(ValidationError):
            Order(side=OrderSide.BUY, order_type=OrderType.MARKET, quantity=10)

    def test_quantity_must_be_positive(self):
        with pytest.raises(ValidationError):
            Order(instrument="NIFTY", side=OrderSide.BUY, order_type=OrderType.MARKET, quantity=0)


class TestOrderLifecycle:
    def test_valid_transition(self):
        order = _make_order()
        order.transition(OrderStatus.SUBMITTED)
        assert order.status == OrderStatus.SUBMITTED

    def test_invalid_transition_raises(self):
        order = _make_order()
        with pytest.raises(OrderValidationError, match="Cannot transition"):
            order.transition(OrderStatus.FILLED)  # INTENT -> FILLED is invalid

    def test_transition_to_same_status_is_noop(self):
        order = _make_order()
        order.transition(OrderStatus.CREATED)
        assert order.status == OrderStatus.CREATED

    def test_reject(self):
        order = _make_order()
        order.reject("Insufficient margin")
        assert order.status == OrderStatus.REJECTED
        assert order.reject_reason == "Insufficient margin"

    def test_cancel(self):
        order = _make_order()
        order.transition(OrderStatus.SUBMITTED)
        order.transition(OrderStatus.OPEN)
        order.cancel()
        assert order.status == OrderStatus.CANCELLED

    def test_expired_from_submitted_is_terminal(self):
        order = _make_order()
        order.transition(OrderStatus.SUBMITTED)
        order.transition(OrderStatus.EXPIRED)
        assert order.status == OrderStatus.EXPIRED
        assert order.is_complete
        assert not order.is_active
        assert not order.is_unresolved
        with pytest.raises(OrderValidationError):
            order.mark_unknown("cannot leave terminal EXPIRED")

    def test_expired_reachable_from_unresolved(self):
        order = _make_order()
        order.transition(OrderStatus.SUBMITTED)
        order.mark_timeout("undetermined")
        order.transition(OrderStatus.EXPIRED)
        assert order.is_complete

    def test_mark_unknown(self):
        order = _make_order()
        order.transition(OrderStatus.SUBMITTED)
        order.mark_unknown("Ambiguous broker response")
        assert order.status == OrderStatus.UNKNOWN
        assert order.is_unresolved
        assert order.unknown_reason == "Ambiguous broker response"

    def test_mark_timeout(self):
        order = _make_order()
        order.transition(OrderStatus.SUBMITTED)
        order.mark_timeout("Submission timed out")
        assert order.status == OrderStatus.TIMEOUT
        assert order.is_unresolved

    def test_unknown_is_not_complete(self):
        order = _make_order()
        order.transition(OrderStatus.SUBMITTED)
        order.mark_unknown("undetermined")
        assert not order.is_complete
        assert order.is_active

    def test_unknown_resolves_via_broker_status(self):
        order = _make_order()
        order.transition(OrderStatus.SUBMITTED)
        order.mark_unknown("undetermined")
        order.transition(OrderStatus.OPEN)
        fill = Fill(order_id=order.order_id, quantity=10, price=100.0)
        order.add_fill(fill)
        assert order.status == OrderStatus.FILLED

    def test_timeout_resolves_to_rejected(self):
        order = _make_order()
        order.transition(OrderStatus.SUBMITTED)
        order.mark_timeout("undetermined")
        order.reject("Broker confirmed rejection")
        assert order.status == OrderStatus.REJECTED

    def test_unresolved_cannot_go_to_unresolved_from_terminal(self):
        order = _make_order()
        order.transition(OrderStatus.SUBMITTED)
        order.reject("confirmed")
        with pytest.raises(OrderValidationError):
            order.mark_unknown("undetermined")  # REJECTED is terminal


class TestFillAndAveragePrice:
    def test_add_fill_calculates_avg_price(self):
        order = _make_order(quantity=100)
        order.transition(OrderStatus.SUBMITTED)
        order.transition(OrderStatus.OPEN)

        fill1 = Fill(order_id=order.order_id, quantity=40, price=100.0)
        order.add_fill(fill1)
        assert order.filled_quantity == 40
        assert order.avg_fill_price == 100.0
        assert order.status == OrderStatus.PARTIALLY_FILLED

    def test_multiple_fills_weighted_average(self):
        order = _make_order(quantity=100)
        order.transition(OrderStatus.SUBMITTED)
        order.transition(OrderStatus.OPEN)

        fill1 = Fill(order_id=order.order_id, quantity=40, price=100.0)
        order.add_fill(fill1)
        fill2 = Fill(order_id=order.order_id, quantity=60, price=110.0)
        order.add_fill(fill2)
        assert order.filled_quantity == 100
        assert order.avg_fill_price == 106.0  # (40*100 + 60*110) / 100
        assert order.status == OrderStatus.FILLED

    def test_fill_completes_order(self):
        order = _make_order(quantity=50)
        order.transition(OrderStatus.SUBMITTED)
        order.transition(OrderStatus.OPEN)

        fill = Fill(order_id=order.order_id, quantity=50, price=100.0)
        order.add_fill(fill)
        assert order.status == OrderStatus.FILLED
        assert order.remaining_quantity == 0

    def test_add_fill_to_non_active_order_raises(self):
        order = _make_order()
        fill = Fill(order_id=order.order_id, quantity=10, price=100.0)
        with pytest.raises(OrderValidationError, match="Cannot add fill"):
            order.add_fill(fill)  # INTENT, not ACKNOWLEDGED or PARTIALLY_FILLED


class TestOrderRequest:
    def test_valid_market_request(self):
        req = OrderRequest(
            client_order_id="ord-001",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=50,
        )
        req.validate_request()

    def test_valid_limit_request(self):
        req = OrderRequest(
            client_order_id="ord-001",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=50,
            price=19500.0,
        )
        req.validate_request()

    def test_limit_request_missing_price_raises(self):
        req = OrderRequest(
            client_order_id="ord-001",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=50,
            price=0.0,
        )
        with pytest.raises(OrderValidationError, match="Price"):
            req.validate_request()

    def test_sl_market_missing_stop_price_raises(self):
        req = OrderRequest(
            client_order_id="ord-001",
            instrument="NIFTY",
            side=OrderSide.SELL,
            order_type=OrderType.SL_MARKET,
            quantity=50,
            stop_price=0.0,
        )
        with pytest.raises(OrderValidationError, match="Stop price"):
            req.validate_request()

    def test_instrument_required(self):
        req = OrderRequest(
            client_order_id="ord-001",
            instrument="",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=50,
        )
        with pytest.raises(OrderValidationError, match="Instrument"):
            req.validate_request()

    def test_zero_quantity_raises(self):
        with pytest.raises(ValidationError):
            OrderRequest(
                client_order_id="ord-001",
                instrument="NIFTY",
                side=OrderSide.BUY,
                order_type=OrderType.MARKET,
                quantity=0,
            )


class TestOrderResult:
    def test_create_result(self):
        result = OrderResult(
            client_order_id="ord-001",
            broker_order_id="BRK-001",
            status=OrderStatus.FILLED,
            filled_quantity=50,
            avg_fill_price=19500.0,
        )
        assert result.status == OrderStatus.FILLED
        assert result.filled_quantity == 50
        assert result.avg_fill_price == 19500.0
        assert result.reject_reason == ""

    def test_rejected_result(self):
        result = OrderResult(
            client_order_id="ord-001",
            status=OrderStatus.REJECTED,
            reject_reason="Insufficient margin",
        )
        assert result.status == OrderStatus.REJECTED
        assert result.reject_reason == "Insufficient margin"
