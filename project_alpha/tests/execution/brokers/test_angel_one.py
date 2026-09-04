import base64
import json
import math
import time

import pytest

from alpha.execution.brokers.angel_one import AngelOneBrokerAdapter
from alpha.execution.brokers.symbol_mapper import AngelOneSymbolMapper
from alpha.execution.broker import BrokerFundsSnapshot
from alpha.execution.exceptions import (
    BrokerApiError,
    BrokerAuthenticationError,
    LiveTradingDisabledError,
    OrderValidationError,
)
from alpha.execution.models import OrderRequest, OrderSide, OrderStatus, OrderType, TimeInForce
from alpha.execution.reconciliation import BrokerPositionSnapshot
from alpha.infrastructure.config.models import AlphaConfig
from alpha.portfolio.models import TradeSide


def _minimal_config(*, enable_live_trading: bool = False) -> AlphaConfig:
    c = AlphaConfig()
    c.execution.mode = "live"
    c.execution.broker = "angel_one"
    c.angel_one.enable_live_trading = enable_live_trading
    c.angel_one.api_key = "test_api_key"
    c.angel_one.client_code = "TEST123"
    c.angel_one.password = "test_pass"
    # Disable the API throttle for most tests; rate-limit behaviour is covered
    # explicitly in TestAngelOneRateLimit.
    c.angel_one.api_min_interval_seconds = 0.0
    return c


def _make_jwt(exp_epoch: float) -> str:
    """Build a decodable fake JWT whose payload carries the given ``exp``."""
    header = base64.urlsafe_b64encode(b'{"alg":"none"}').rstrip(b"=").decode()
    payload = base64.urlsafe_b64encode(
        json.dumps({"exp": exp_epoch}).encode()
    ).rstrip(b"=").decode()
    return f"{header}.{payload}.sig"


@pytest.fixture
def live_config():
    return _minimal_config(enable_live_trading=True)


@pytest.fixture
def symbol_mapper():
    import os
    path = os.path.join(os.path.dirname(__file__), "test_symbols.csv")
    return AngelOneSymbolMapper(path)


class TestAngelOneSafetyLayer:
    def test_live_trading_disabled_by_default(self):
        """Adapter is creatable with live trading disabled; it refuses orders at call time."""
        c = _minimal_config(enable_live_trading=False)
        adapter = AngelOneBrokerAdapter(
            config=c,
            symbol_mapper=AngelOneSymbolMapper(),
        )
        with pytest.raises(LiveTradingDisabledError, match="enable_live_trading"):
            adapter._assert_live_allowed()

    @pytest.mark.asyncio
    async def test_live_trading_disabled_on_submit_order(self, symbol_mapper):
        c = _minimal_config(enable_live_trading=False)
        adapter = AngelOneBrokerAdapter(config=c, symbol_mapper=symbol_mapper)
        req = OrderRequest(
            client_order_id="ord-x",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        with pytest.raises(LiveTradingDisabledError, match="enable_live_trading"):
            await adapter.submit_order(req)

    def test_wrong_mode_raises(self, symbol_mapper):
        c = _minimal_config(enable_live_trading=True)
        c.execution.mode = "paper"
        adapter = AngelOneBrokerAdapter(config=c, symbol_mapper=symbol_mapper)
        with pytest.raises(LiveTradingDisabledError, match="mode"):
            adapter._assert_live_allowed()

    def test_wrong_broker_raises(self, symbol_mapper):
        c = _minimal_config(enable_live_trading=True)
        c.execution.broker = "paper"
        adapter = AngelOneBrokerAdapter(config=c, symbol_mapper=symbol_mapper)
        with pytest.raises(LiveTradingDisabledError, match="broker"):
            adapter._assert_live_allowed()

    def test_missing_credentials_raises_at_init(self, symbol_mapper):
        c = AlphaConfig()
        c.execution.mode = "live"
        c.execution.broker = "angel_one"
        c.angel_one.enable_live_trading = True
        with pytest.raises(BrokerAuthenticationError, match="credentials"):
            AngelOneBrokerAdapter(config=c, symbol_mapper=symbol_mapper)


class TestAngelOneSubmitOrder:
    @pytest.mark.asyncio
    async def test_submit_needs_login(self, symbol_mapper):
        """Adapter raises BrokerAuthenticationError if not yet authenticated."""
        c = _minimal_config(enable_live_trading=True)
        adapter = AngelOneBrokerAdapter(
            config=c,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        req = OrderRequest(
            client_order_id="ord-001",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        with pytest.raises(BrokerAuthenticationError, match="authenticated"):
            await adapter.submit_order(req)

    @pytest.mark.asyncio
    async def test_unknown_symbol_after_auth(self, symbol_mapper):
        c = _minimal_config(enable_live_trading=True)
        adapter = AngelOneBrokerAdapter(
            config=c,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        adapter._authenticated = True

        req = OrderRequest(
            client_order_id="ord-002",
            instrument="UNKNOWN_SYMBOL",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        from alpha.execution.exceptions import SymbolMappingError
        with pytest.raises(SymbolMappingError, match="UNKNOWN"):
            await adapter.submit_order(req)


class TestAngelOneSubmitOrderWithMock:
    @pytest.mark.asyncio
    async def test_submit_market_order(self, live_config, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        adapter._authenticated = True
        req = OrderRequest(
            client_order_id="ord-010",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        result = await adapter.submit_order(req)
        assert result.status == OrderStatus.SUBMITTED
        assert result.broker_order_id

    @pytest.mark.asyncio
    async def test_submit_limit_order(self, live_config, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        adapter._authenticated = True

        req = OrderRequest(
            client_order_id="ord-011",
            instrument="RELIANCE",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=10,
            price=2500.0,
        )
        result = await adapter.submit_order(req)
        assert result.status != OrderStatus.REJECTED

    @pytest.mark.asyncio
    async def test_submit_sell_order(self, live_config, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        adapter._authenticated = True

        req = OrderRequest(
            client_order_id="ord-012",
            instrument="TCS",
            side=OrderSide.SELL,
            order_type=OrderType.MARKET,
            quantity=10,
        )
        result = await adapter.submit_order(req)
        assert result.status != OrderStatus.REJECTED

    @pytest.mark.asyncio
    async def test_submit_sl_order(self, live_config, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        adapter._authenticated = True

        req = OrderRequest(
            client_order_id="ord-013",
            instrument="NIFTY",
            side=OrderSide.SELL,
            order_type=OrderType.SL_MARKET,
            quantity=75,
            stop_price=19500.0,
        )
        result = await adapter.submit_order(req)
        assert result.broker_order_id


class TestAngelOneCancelOrder:
    @pytest.mark.asyncio
    async def test_cancel_success(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True
        mock._cancel_success = True

        result = await adapter.cancel_order("ord-001")
        assert result is True

    @pytest.mark.asyncio
    async def test_cancel_failure(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True
        mock._cancel_success = False

        result = await adapter.cancel_order("unknown")
        assert result is False


class TestAngelOneGetOrderStatus:
    @pytest.mark.asyncio
    async def test_get_status_existing(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        result = await adapter.get_order_status("ord-filled")
        assert result is not None
        assert result.broker_order_id == "BRK_FILLED_001"

    @pytest.mark.asyncio
    async def test_get_status_nonexistent(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        result = await adapter.get_order_status("unknown")
        assert result is None


class TestAngelOneHealthCheck:
    @pytest.mark.asyncio
    async def test_healthy(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        result = await adapter.health_check()
        assert result is True

    @pytest.mark.asyncio
    async def test_unhealthy_no_client(self, live_config, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
        )
        result = await adapter.health_check()
        assert result is False


class TestAngelOneRedact:
    def test_redact_long(self):
        assert AngelOneBrokerAdapter._redact("ABC12345") == "****2345"

    def test_redact_short(self):
        assert AngelOneBrokerAdapter._redact("ab") == "**"

    def test_redact_empty(self):
        assert AngelOneBrokerAdapter._redact("") == ""


class TestAngelOneBuildPayload:
    def test_market_payload(self, live_config, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        req = OrderRequest(
            client_order_id="ord-020",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        payload = adapter._build_payload(req)
        assert payload["tradingsymbol"] == "NIFTY"
        assert payload["symboltoken"] == "26000"
        assert payload["transactiontype"] == "BUY"
        assert payload["ordertype"] == "MARKET"
        assert payload["variety"] == "NORMAL"
        assert payload["quantity"] == 75
        assert payload["price"] == 0.0

    def test_limit_payload(self, live_config, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        req = OrderRequest(
            client_order_id="ord-021",
            instrument="RELIANCE",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=10,
            price=2500.0,
        )
        payload = adapter._build_payload(req)
        assert payload["ordertype"] == "LIMIT"
        assert payload["price"] == 2500.0
        assert payload["variety"] == "NORMAL"

    def test_sl_market_payload(self, live_config, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        req = OrderRequest(
            client_order_id="ord-022",
            instrument="NIFTY",
            side=OrderSide.SELL,
            order_type=OrderType.SL_MARKET,
            quantity=75,
            stop_price=19400.0,
        )
        payload = adapter._build_payload(req)
        assert payload["ordertype"] == "STOPLOSS_MARKET"
        assert payload["variety"] == "STOPLOSS"
        assert payload["triggerprice"] == 19400.0

    def test_ioc_duration(self, live_config, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        req = OrderRequest(
            client_order_id="ord-023",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
            time_in_force=TimeInForce.IOC,
        )
        payload = adapter._build_payload(req)
        assert payload["duration"] == "IOC"

    def test_product_type_from_config(self, live_config, symbol_mapper):
        live_config.angel_one.product_type = "NRML"
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        req = OrderRequest(
            client_order_id="ord-024",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        payload = adapter._build_payload(req)
        assert payload["producttype"] == "NRML"

    def test_unknown_symbol_in_payload(self, live_config, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        req = OrderRequest(
            client_order_id="ord-025",
            instrument="FAKE_STOCK",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
        )
        from alpha.execution.exceptions import SymbolMappingError
        with pytest.raises(SymbolMappingError):
            adapter._build_payload(req)


# ------------------------------------------------------------------
# Mock SmartAPI client for unit tests (per-instance state)
# ------------------------------------------------------------------


class _MockSmartApi:

    def __init__(self):
        self._order_counter = 0
        self._cancel_success = True
        self._login_count = 0
        self._auth_error_count = 0
        self._rate_limit_response = None
        self._positions_response = None
        self._rms_response = None
        self._modify_response = None
        self._last_modify = None
        self._orders: dict[str, dict] = {
            "ord-filled": {
                "orderid": "BRK_FILLED_001",
                "clientorderid": "ord-filled",
                "status": "FILLED",
                "filledqty": 75,
                "avgprice": 100.0,
                "quantity": 75,
            },
            "ord-rejected": {
                "orderid": "BRK_REJ_001",
                "clientorderid": "ord-rejected",
                "status": "REJECTED",
                "rejectionreason": "Insufficient margin",
            },
        }

    def generateSession(self, clientCode=None, password=None, totp=None):
        self._login_count += 1
        return {
            "data": {
                "jwtToken": "mock_jwt",
                "refreshToken": "mock_refresh",
            }
        }

    def setAccessToken(self, token):
        pass

    def setRefreshToken(self, token):
        pass

    def getProfile(self):
        return {"clientcode": "TEST123", "name": "Test User"}

    def _maybe_auth_error(self):
        if self._auth_error_count > 0:
            self._auth_error_count -= 1
            return {"errorCode": "AG8001", "message": "Invalid token", "success": False}
        return None

    def placeOrder(self, payload):
        auth_error = self._maybe_auth_error()
        if auth_error is not None:
            return auth_error
        if self._rate_limit_response is not None:
            return self._rate_limit_response
        self._order_counter += 1
        order_id = f"MOCK_ORDER_{self._order_counter:03d}"
        return {
            "status": "success",
            "data": {"orderid": order_id},
        }

    def cancelOrder(self, variety="NORMAL", order_id=""):
        self._last_cancel_variety = variety
        if self._cancel_success:
            return {"status": True, "message": "Order cancelled"}
        raise Exception("Order not found")

    def getOrderBook(self):
        auth_error = self._maybe_auth_error()
        if auth_error is not None:
            return auth_error
        if self._rate_limit_response is not None:
            return self._rate_limit_response
        return list(self._orders.values())

    def getPosition(self):
        auth_error = self._maybe_auth_error()
        if auth_error is not None:
            return auth_error
        if self._rate_limit_response is not None:
            return self._rate_limit_response
        if self._positions_response is not None:
            return self._positions_response
        return {"status": True, "data": []}

    def getRMS(self):
        auth_error = self._maybe_auth_error()
        if auth_error is not None:
            return auth_error
        if self._rate_limit_response is not None:
            return self._rate_limit_response
        if self._rms_response is not None:
            return self._rms_response
        return {"status": True, "data": []}

    def modifyOrder(
        self,
        variety,
        orderid,
        ordertype,
        producttype,
        duration,
        price,
        quantity,
        triggerprice,
    ):
        self._last_modify = {
            "variety": variety,
            "orderid": orderid,
            "ordertype": ordertype,
            "producttype": producttype,
            "duration": duration,
            "price": price,
            "quantity": quantity,
            "triggerprice": triggerprice,
        }
        if self._modify_response is not None:
            return self._modify_response
        self._order_counter += 1
        return {
            "status": "success",
            "data": {"orderid": f"MOCK_MOD_{self._order_counter:03d}"},
        }


class TestAngelOneGetPositions:
    """P0-#12: broker position retrieval (plan item #12, getPositions)."""

    def test_requires_live(self, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=_minimal_config(enable_live_trading=False),
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        with pytest.raises(LiveTradingDisabledError, match="enable_live_trading"):
            adapter._assert_live_allowed()

    @pytest.mark.asyncio
    async def test_requires_auth(self, live_config, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        with pytest.raises(BrokerAuthenticationError, match="authenticated"):
            await adapter.get_positions()

    @pytest.mark.asyncio
    async def test_returns_normalized_positions(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        mock._positions_response = {
            "status": True,
            "data": [
                {
                    "tradingsymbol": "NIFTY",
                    "exchangesegment": "NSE",
                    "netqty": "75",
                    "netavgprice": "19500.5",
                },
                {
                    "tradingsymbol": "RELIANCE",
                    "exchangesegment": "NSE",
                    "netqty": "10",
                    "netavgprice": "2500.0",
                },
            ],
        }
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        positions = await adapter.get_positions()
        assert positions is not None
        assert len(positions) == 2
        long_pos = next(p for p in positions if p.instrument == "NIFTY")
        assert long_pos.side == TradeSide.BUY
        assert long_pos.quantity == 75
        assert long_pos.avg_entry_price == 19500.5

    @pytest.mark.asyncio
    async def test_filters_zero_net_qty(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        mock._positions_response = {
            "status": True,
            "data": [
                {"tradingsymbol": "NIFTY", "netqty": "0", "netavgprice": "0.0"},
                {"tradingsymbol": "RELIANCE", "netqty": "10", "netavgprice": "2500.0"},
            ],
        }
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        positions = await adapter.get_positions()
        assert positions is not None
        assert [p.instrument for p in positions] == ["RELIANCE"]

    @pytest.mark.asyncio
    async def test_net_short_maps_to_sell(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        mock._positions_response = {
            "status": True,
            "data": [
                {"tradingsymbol": "NIFTY", "netqty": "-75", "netavgprice": "19600.0"},
            ],
        }
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        positions = await adapter.get_positions()
        assert positions is not None
        assert len(positions) == 1
        assert positions[0].side == TradeSide.SELL
        assert positions[0].quantity == 75
        assert positions[0].avg_entry_price == 19600.0

    @pytest.mark.asyncio
    async def test_fail_closed_on_api_error(self, live_config, symbol_mapper):
        class _ErroringApi(_MockSmartApi):
            def getPosition(self):
                raise Exception("network down")

        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_ErroringApi(),
        )
        adapter._authenticated = True

        assert await adapter.get_positions() is None

    @pytest.mark.asyncio
    async def test_fail_closed_on_malformed_entry(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        mock._positions_response = {
            "status": True,
            "data": [
                {"tradingsymbol": "NIFTY", "netqty": "not-a-number", "netavgprice": "19500.0"},
            ],
        }
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        assert await adapter.get_positions() is None

    @pytest.mark.asyncio
    async def test_reauths_on_expired_session(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        mock._auth_error_count = 1
        mock._positions_response = {
            "status": True,
            "data": [
                {"tradingsymbol": "NIFTY", "netqty": "75", "netavgprice": "19500.0"},
            ],
        }
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        positions = await adapter.get_positions()
        assert positions is not None
        assert len(positions) == 1
        assert mock._login_count == 1


class TestAngelOneGetFunds:
    """P0-#12: funds/margin retrieval (plan item #12, funds/margin)."""

    @pytest.mark.asyncio
    async def test_returns_snapshot(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        mock._rms_response = {
            "status": True,
            "data": [
                {
                    "seg": "ALL",
                    "net": "500000.0",
                    "availablecash": "425000.5",
                    "availableintradaycash": "425000.5",
                }
            ],
        }
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        funds = await adapter.get_funds()
        assert isinstance(funds, BrokerFundsSnapshot)
        assert funds.cash == 425000.5
        assert funds.margin_available == 500000.0
        assert funds.currency == "INR"

    @pytest.mark.asyncio
    async def test_fail_closed_on_api_error(self, live_config, symbol_mapper):
        class _ErroringApi(_MockSmartApi):
            def getRMS(self):
                raise Exception("network down")

        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_ErroringApi(),
        )
        adapter._authenticated = True

        assert await adapter.get_funds() is None

    @pytest.mark.asyncio
    async def test_fail_closed_on_malformed_data(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        mock._rms_response = {
            "status": True,
            "data": [{"seg": "ALL", "net": "NaN", "availablecash": None}],
        }
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        assert await adapter.get_funds() is None

    @pytest.mark.asyncio
    async def test_empty_rms_fails_closed(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        mock._rms_response = {"status": True, "data": []}
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        assert await adapter.get_funds() is None


class TestAngelOneConfigDrivenPayload:
    """P0-#12: exchange/product/variety from config (remove NSE/MIS/DEFAULT hardcodes)."""

    def test_exchange_from_config(self, live_config, symbol_mapper):
        live_config.angel_one.exchange = "BSE"
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        req = OrderRequest(
            client_order_id="ord-030",
            instrument="SENSEX",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=1,
        )
        payload = adapter._build_payload(req)
        assert payload["exchange"] == "BSE"
        assert payload["symboltoken"] == "1"

    def test_exchange_default_nse(self, live_config, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        req = OrderRequest(
            client_order_id="ord-031",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        payload = adapter._build_payload(req)
        assert payload["exchange"] == "NSE"
        assert payload["symboltoken"] == "26000"

    def test_product_type_from_config_is_required(self, live_config, symbol_mapper):
        live_config.angel_one.product_type = "NRML"
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        req = OrderRequest(
            client_order_id="ord-032",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        payload = adapter._build_payload(req)
        assert payload["producttype"] == "NRML"

    def test_variety_from_config_for_plain_orders(self, live_config, symbol_mapper):
        live_config.angel_one.variety = "AMO"
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        req = OrderRequest(
            client_order_id="ord-033",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        payload = adapter._build_payload(req)
        assert payload["variety"] == "AMO"

    def test_sl_order_forces_stoploss_variety(self, live_config, symbol_mapper):
        live_config.angel_one.variety = "AMO"
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        req = OrderRequest(
            client_order_id="ord-034",
            instrument="NIFTY",
            side=OrderSide.SELL,
            order_type=OrderType.SL_MARKET,
            quantity=75,
            stop_price=19400.0,
        )
        payload = adapter._build_payload(req)
        assert payload["variety"] == "STOPLOSS"

    def test_unknown_order_type_fails_closed(self, live_config, symbol_mapper):
        from alpha.execution.brokers.angel_one import _order_type_str

        class _BogusType:
            value = "BOGUS"

        with pytest.raises(OrderValidationError, match="Unsupported order type"):
            _order_type_str(_BogusType())

    def test_unknown_symbol_under_configured_exchange_fails_closed(self, live_config, symbol_mapper):
        live_config.angel_one.exchange = "BSE"
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        req = OrderRequest(
            client_order_id="ord-036",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        from alpha.execution.exceptions import SymbolMappingError
        with pytest.raises(SymbolMappingError, match="NIFTY"):
            adapter._build_payload(req)


class TestAngelOneCancelVariety:
    """P0-#12: cancel uses the order's variety, never a hardcoded DEFAULT."""

    @pytest.mark.asyncio
    async def test_cancel_uses_remembered_variety(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        req = OrderRequest(
            client_order_id="ord-040",
            instrument="NIFTY",
            side=OrderSide.SELL,
            order_type=OrderType.SL_MARKET,
            quantity=75,
            stop_price=19400.0,
        )
        await adapter.submit_order(req)

        await adapter.cancel_order("ord-040")
        assert mock._last_cancel_variety == "STOPLOSS"

    @pytest.mark.asyncio
    async def test_cancel_falls_back_to_config_variety(self, live_config, symbol_mapper):
        live_config.angel_one.variety = "AMO"
        mock = _MockSmartApi()
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        await adapter.cancel_order("ord-unknown")
        assert mock._last_cancel_variety == "AMO"


class TestAngelOneModifyOrder:
    """P0-#12: order-modify capability (plan item #12, order-modify)."""

    @pytest.mark.asyncio
    async def test_requires_auth(self, live_config, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        with pytest.raises(BrokerAuthenticationError, match="authenticated"):
            await adapter.modify_order("ord-050", quantity=50)

    @pytest.mark.asyncio
    async def test_modify_success(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        req = OrderRequest(
            client_order_id="ord-051",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.LIMIT,
            quantity=75,
            price=19500.0,
        )
        await adapter.submit_order(req)

        result = await adapter.modify_order(
            "ord-051",
            quantity=50,
            price=19600.0,
        )
        assert result.status != OrderStatus.REJECTED
        assert result.broker_order_id
        assert mock._last_modify["variety"] == "NORMAL"
        assert mock._last_modify["orderid"] == "ord-051"
        assert mock._last_modify["ordertype"] == "LIMIT"
        assert mock._last_modify["quantity"] == 50
        assert mock._last_modify["price"] == 19600.0

    @pytest.mark.asyncio
    async def test_modify_unknown_order_fails_closed(self, live_config, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        adapter._authenticated = True
        with pytest.raises(OrderValidationError, match="unknown order"):
            await adapter.modify_order("ord-nope", quantity=50)

    @pytest.mark.asyncio
    async def test_modify_requires_quantity(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True
        req = OrderRequest(
            client_order_id="ord-052",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        await adapter.submit_order(req)
        with pytest.raises(OrderValidationError, match="quantity"):
            await adapter.modify_order("ord-052")

    @pytest.mark.asyncio
    async def test_modify_rejected_response(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        mock._modify_response = {
            "status": "error",
            "message": "Order no longer modifiable",
        }
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True
        req = OrderRequest(
            client_order_id="ord-053",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        await adapter.submit_order(req)

        result = await adapter.modify_order("ord-053", quantity=50)
        assert result.status == OrderStatus.REJECTED
        assert "modifiable" in result.reject_reason


class TestAngelOneRateLimit:
    """P0-#12: rate-limit/cooldown for order+quote APIs."""

    @pytest.mark.asyncio
    async def test_no_throttle_when_interval_zero(self, live_config, symbol_mapper):
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        adapter._authenticated = True
        assert adapter._rate_limiter._min_interval == 0.0
        await adapter.get_funds()
        await adapter.get_funds()
        # When interval is zero, the throttle does not sleep — calls go through immediately.
        assert not adapter._rate_limiter.in_cooldown()

    @pytest.mark.asyncio
    async def test_throttle_sleeps_between_calls(self, live_config, symbol_mapper, monkeypatch):
        live_config.angel_one.api_min_interval_seconds = 1.0
        live_config.angel_one.api_max_wait_seconds = 5.0
        sleeps: list[float] = []

        async def _fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)

        monkeypatch.setattr("alpha.intelligence.market_data.angel_one_provider.asyncio.sleep", _fake_sleep)
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        adapter._authenticated = True

        await adapter.get_funds()
        await adapter.get_funds()

        assert sleeps, "second API call should have waited for the min interval"

    @pytest.mark.asyncio
    async def test_throttle_fails_closed_when_wait_exceeds_max(self, live_config, symbol_mapper):
        live_config.angel_one.api_min_interval_seconds = 60.0
        live_config.angel_one.api_max_wait_seconds = 0.1
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=_MockSmartApi(),
        )
        adapter._authenticated = True

        await adapter.get_funds()
        with pytest.raises(Exception, match="throttle wait"):
            await adapter.get_funds()

    @pytest.mark.asyncio
    async def test_rate_limit_error_response_raises(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        mock._rate_limit_response = {
            "errorcode": "AB1021",
            "message": "Too many requests: exceeding access rate",
        }
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        with pytest.raises(BrokerApiError, match="rate-limited"):
            await adapter.get_order_status("ord-filled")


class TestAngelOneSessionRefresh:
    """P0-#12: reconnect/session-refresh (expired session re-auth + retry)."""

    @pytest.mark.asyncio
    async def test_proactive_refresh_before_expiry(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True
        adapter._jwt_token = _make_jwt(time.time() + 60)

        req = OrderRequest(
            client_order_id="ord-060",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        result = await adapter.submit_order(req)
        assert result.status != OrderStatus.REJECTED
        assert mock._login_count == 1

    @pytest.mark.asyncio
    async def test_no_refresh_when_token_far_from_expiry(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True
        adapter._jwt_token = _make_jwt(time.time() + 3600)

        req = OrderRequest(
            client_order_id="ord-061",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        await adapter.submit_order(req)
        assert mock._login_count == 0

    @pytest.mark.asyncio
    async def test_expired_session_reauths_and_retries(self, live_config, symbol_mapper):
        mock = _MockSmartApi()
        mock._auth_error_count = 1
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        req = OrderRequest(
            client_order_id="ord-062",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        result = await adapter.submit_order(req)
        assert result.status == OrderStatus.SUBMITTED
        assert mock._login_count == 1

    @pytest.mark.asyncio
    async def test_reauth_failure_fails_closed(self, live_config, symbol_mapper):
        class _FailingLoginApi(_MockSmartApi):
            def generateSession(self, clientCode=None, password=None, totp=None):
                raise Exception("login rejected")

        mock = _FailingLoginApi()
        mock._auth_error_count = 1
        adapter = AngelOneBrokerAdapter(
            config=live_config,
            symbol_mapper=symbol_mapper,
            smartapi_client=mock,
        )
        adapter._authenticated = True

        req = OrderRequest(
            client_order_id="ord-063",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        with pytest.raises(BrokerAuthenticationError):
            await adapter.submit_order(req)
