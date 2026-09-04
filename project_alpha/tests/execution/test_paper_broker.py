import pytest

from alpha.execution.models import (
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
)
from alpha.execution.paper_broker import PaperBrokerAdapter


@pytest.fixture
def broker():
    return PaperBrokerAdapter(market_price=19500.0)


class TestPaperBrokerMarketOrder:
    async def test_market_order_fills_immediately(self, broker):
        req = OrderRequest(
            client_order_id="ord-001",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=50,
        )
        result = await broker.submit_order(req)
        assert result.status == OrderStatus.FILLED
        assert result.filled_quantity == 50
        assert result.broker_order_id != ""
        assert len(result.fills) == 1
        assert result.fills[0].quantity == 50

    async def test_market_order_uses_request_price(self, broker):
        req = OrderRequest(
            client_order_id="ord-002",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
            price=19600.0,
        )
        result = await broker.submit_order(req)
        assert result.avg_fill_price == 19600.0

    async def test_market_order_uses_market_price_fallback(self, broker):
        req = OrderRequest(
            client_order_id="ord-003",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
            price=0.0,
        )
        result = await broker.submit_order(req)
        assert result.avg_fill_price == 19500.0  # from market_price fixture

    async def test_sell_market_order(self, broker):
        req = OrderRequest(
            client_order_id="ord-004",
            instrument="NIFTY",
            side=OrderSide.SELL,
            order_type=OrderType.MARKET,
            quantity=25,
            price=19600.0,
        )
        result = await broker.submit_order(req)
        assert result.status == OrderStatus.FILLED
        assert result.filled_quantity == 25


class TestPaperBrokerLimitOrder:
    async def test_limit_order_fills_at_price(self, broker):
        req = OrderRequest(
            client_order_id="ord-010",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=50,
            price=19400.0,
        )
        result = await broker.submit_order(req)
        assert result.status == OrderStatus.FILLED
        assert result.avg_fill_price == 19400.0

    async def test_limit_order_default_price(self, broker):
        req = OrderRequest(
            client_order_id="ord-011",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=10,
            price=0.0,
        )
        result = await broker.submit_order(req)
        assert result.avg_fill_price == 19500.0  # market_price fallback


class TestPaperBrokerRejection:
    async def test_reject_on_submit(self):
        broker = PaperBrokerAdapter(reject_on_submit=True, reject_reason="Test rejection")
        req = OrderRequest(
            client_order_id="ord-020",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
        )
        result = await broker.submit_order(req)
        assert result.status == OrderStatus.REJECTED
        assert result.reject_reason == "Test rejection"

    async def test_unhealthy_broker_rejects(self, broker):
        broker.set_healthy(False)
        req = OrderRequest(
            client_order_id="ord-021",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
        )
        result = await broker.submit_order(req)
        assert result.status == OrderStatus.REJECTED
        assert "not healthy" in result.reject_reason


class TestPaperBrokerSlippage:
    async def test_buy_slippage_adds_points(self):
        broker = PaperBrokerAdapter(market_price=100.0, slippage_points=2.0)
        req = OrderRequest(
            client_order_id="ord-030",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
            price=0.0,
        )
        result = await broker.submit_order(req)
        assert result.avg_fill_price == 102.0  # 100 + 2

    async def test_sell_slippage_subtracts_points(self):
        broker = PaperBrokerAdapter(market_price=100.0, slippage_points=2.0)
        req = OrderRequest(
            client_order_id="ord-031",
            instrument="NIFTY",
            side=OrderSide.SELL,
            order_type=OrderType.MARKET,
            quantity=10,
            price=0.0,
        )
        result = await broker.submit_order(req)
        assert result.avg_fill_price == 98.0  # 100 - 2


class TestPaperBrokerLifecycle:
    async def test_cancel_order(self, broker):
        req = OrderRequest(
            client_order_id="ord-040",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
        )
        await broker.submit_order(req)
        assert await broker.cancel_order("ord-040") is True
        assert await broker.cancel_order("nonexistent") is False

    async def test_get_order_status(self, broker):
        req = OrderRequest(
            client_order_id="ord-041",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
        )
        await broker.submit_order(req)
        result = await broker.get_order_status("ord-041")
        assert result is not None
        assert result.client_order_id == "ord-041"

    async def test_get_order_status_nonexistent(self, broker):
        result = await broker.get_order_status("nonexistent")
        assert result is None

    async def test_health_check(self, broker):
        assert await broker.health_check() is True
        broker.set_healthy(False)
        assert await broker.health_check() is False

    async def test_dynamic_rejection(self, broker):
        req = OrderRequest(
            client_order_id="ord-042",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
        )
        broker.set_rejection(True, "Dynamic rejection")
        result = await broker.submit_order(req)
        assert result.status == OrderStatus.REJECTED
        assert result.reject_reason == "Dynamic rejection"

        broker.set_rejection(False)
        result = await broker.submit_order(req)
        assert result.status == OrderStatus.FILLED

    async def test_market_price_update(self, broker):
        broker.set_market_price(20000.0)
        req = OrderRequest(
            client_order_id="ord-043",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
            price=0.0,
        )
        result = await broker.submit_order(req)
        assert result.avg_fill_price == 20000.0


class TestPaperBrokerFunds:
    """P0-#10: paper broker exposes a verifiable, finite funds snapshot."""

    async def test_get_funds_returns_paper_cash(self):
        broker = PaperBrokerAdapter(market_price=19500.0, initial_capital=1_000_000.0)
        funds = await broker.get_funds()
        assert funds is not None
        assert funds.cash == 1_000_000.0
        assert funds.margin_available == 1_000_000.0

    async def test_get_funds_default_capital(self):
        broker = PaperBrokerAdapter(market_price=100.0)
        funds = await broker.get_funds()
        assert funds is not None
        assert funds.cash == 1_000_000.0

    async def test_cash_decreases_after_buy(self):
        broker = PaperBrokerAdapter(market_price=100.0, initial_capital=1_000_000.0)
        req = OrderRequest(
            client_order_id="ord-fund-1",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
            price=0.0,
        )
        await broker.submit_order(req)  # 10 * 100 = 1000
        funds = await broker.get_funds()
        assert funds.cash == 999_000.0

    async def test_cash_increases_after_sell(self):
        broker = PaperBrokerAdapter(market_price=100.0, initial_capital=1_000_000.0)
        req = OrderRequest(
            client_order_id="ord-fund-2",
            instrument="NIFTY",
            side=OrderSide.SELL,
            order_type=OrderType.MARKET,
            quantity=10,
            price=0.0,
        )
        await broker.submit_order(req)  # 10 * 100 = +1000
        funds = await broker.get_funds()
        assert funds.cash == 1_001_000.0
