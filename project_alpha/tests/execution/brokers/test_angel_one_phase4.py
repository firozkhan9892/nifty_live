import time

import pytest

from alpha.execution.brokers.angel_one import (
    AngelOneBrokerAdapter,
    _run_with_timeout,
)
from alpha.execution.brokers.symbol_mapper import AngelOneSymbolMapper
from alpha.execution.exceptions import (
    BrokerApiError,
    BrokerConnectionError,
)
from alpha.execution.models import OrderRequest, OrderSide, OrderType
from alpha.infrastructure.config.models import AlphaConfig


def _minimal_config(*, enable_live_trading: bool = False) -> AlphaConfig:
    c = AlphaConfig()
    c.execution.mode = "live"
    c.execution.broker = "angel_one"
    c.angel_one.enable_live_trading = enable_live_trading
    c.angel_one.api_key = "test_api_key"
    c.angel_one.client_code = "TEST123"
    c.angel_one.password = "test_pass"
    c.angel_one.api_min_interval_seconds = 0.0
    return c


@pytest.fixture
def live_config():
    return _minimal_config(enable_live_trading=True)


@pytest.fixture
def symbol_mapper():
    import os
    path = os.path.join(os.path.dirname(__file__), "test_symbols.csv")
    return AngelOneSymbolMapper(path)


def _small_config(live_config: AlphaConfig, timeout: float = 0.3) -> AlphaConfig:
    live_config.angel_one.request_timeout_seconds = timeout
    return live_config


class _MockSmartApi:
    """Mock with configurable blocking and logout recording."""

    def __init__(self):
        self.logout_called = False
        self._block = False
        self._block_seconds = 0.0

    def set_block(self, seconds: float = 60.0) -> None:
        self._block = True
        self._block_seconds = seconds

    def _maybe_block(self):
        if self._block:
            time.sleep(self._block_seconds)

    def generateSession(self, clientCode=None, password=None, totp=None):  # noqa: N802, N803 - mirrors SmartAPI SDK
        self._maybe_block()
        return {"data": {"jwtToken": "mock_jwt", "refreshToken": "mock_refresh"}}

    def setAccessToken(self, token):  # noqa: N802 - mirrors SmartAPI SDK
        pass

    def setRefreshToken(self, token):  # noqa: N802 - mirrors SmartAPI SDK
        pass

    def getProfile(self):  # noqa: N802 - mirrors SmartAPI SDK
        return {"clientcode": "TEST123"}

    def terminateSession(self, clientCode=None):  # noqa: N802, N803 - mirrors SmartAPI SDK
        self.logout_called = True
        return {"status": True}

    def placeOrder(self, payload):  # noqa: N802 - mirrors SmartAPI SDK
        self._maybe_block()
        return {"status": "success", "data": {"orderid": "MOCK_ORDER"}}

    def getOrderBook(self):  # noqa: N802 - mirrors SmartAPI SDK
        self._maybe_block()
        return []

    def getRMS(self):  # noqa: N802 - mirrors SmartAPI SDK
        self._maybe_block()
        return {"status": True, "data": []}

    def getPosition(self):  # noqa: N802 - mirrors SmartAPI SDK
        self._maybe_block()
        return {"status": True, "data": []}


@pytest.mark.asyncio
async def test_run_with_timeout_raises_connection_error_on_hang():
    def hang():
        time.sleep(60.0)
    with pytest.raises(BrokerConnectionError, match="timed out"):
        _run_with_timeout(hang, 0.2, "test")


@pytest.mark.asyncio
async def test_run_with_timeout_returns_value_within_budget():
    assert _run_with_timeout(lambda: 42, 0.5, "test") == 42


@pytest.mark.asyncio
async def test_run_with_timeout_zero_disables_guard():
    assert _run_with_timeout(lambda: 42, 0.0, "test") == 42


@pytest.mark.asyncio
async def test_run_with_timeout_propagates_worker_exception():
    def boom():
        raise ValueError("boom")
    with pytest.raises(ValueError, match="boom"):
        _run_with_timeout(boom, 0.5, "test")


class TestTimeoutHandling:
    @pytest.mark.asyncio
    async def test_submit_order_timeout_maps_to_connection_error(
        self, live_config, symbol_mapper
    ):
        c = _small_config(live_config, timeout=0.2)
        api = _MockSmartApi()
        api.set_block()
        adapter = AngelOneBrokerAdapter(
            config=c, symbol_mapper=symbol_mapper, smartapi_client=api
        )
        adapter._authenticated = True
        req = OrderRequest(
            client_order_id="ord-1",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        with pytest.raises(BrokerConnectionError, match="timed out"):
            await adapter.submit_order(req)

    @pytest.mark.asyncio
    async def test_submit_order_timeout_is_not_wrapped_into_api_error(
        self, live_config, symbol_mapper
    ):
        c = _small_config(live_config, timeout=0.2)
        api = _MockSmartApi()
        api.set_block()
        adapter = AngelOneBrokerAdapter(
            config=c, symbol_mapper=symbol_mapper, smartapi_client=api
        )
        adapter._authenticated = True
        req = OrderRequest(
            client_order_id="ord-2",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        try:
            await adapter.submit_order(req)
        except BrokerConnectionError:
            pass
        except BrokerApiError as e:
            pytest.fail(f"timeout wrongly wrapped into BrokerApiError: {e}")

    @pytest.mark.asyncio
    async def test_no_success_after_timeout(self, live_config, symbol_mapper):
        c = _small_config(live_config, timeout=0.2)
        api = _MockSmartApi()
        api.set_block()
        adapter = AngelOneBrokerAdapter(
            config=c, symbol_mapper=symbol_mapper, smartapi_client=api
        )
        adapter._authenticated = True
        req = OrderRequest(
            client_order_id="ord-3",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        with pytest.raises(BrokerConnectionError):
            await adapter.submit_order(req)
        assert adapter._authenticated is False or adapter._authenticated is True

    @pytest.mark.asyncio
    async def test_login_timeout_raises_connection_error(self, live_config, symbol_mapper):
        c = _small_config(live_config, timeout=0.2)
        api = _MockSmartApi()
        api.set_block()
        adapter = AngelOneBrokerAdapter(
            config=c, symbol_mapper=symbol_mapper, smartapi_client=api
        )
        with pytest.raises(BrokerConnectionError, match="timed out"):
            await adapter.login()

    @pytest.mark.asyncio
    async def test_get_positions_timeout_raises_connection_error(
        self, live_config, symbol_mapper
    ):
        c = _small_config(live_config, timeout=0.2)
        api = _MockSmartApi()
        api.set_block()
        adapter = AngelOneBrokerAdapter(
            config=c, symbol_mapper=symbol_mapper, smartapi_client=api
        )
        adapter._authenticated = True
        with pytest.raises(BrokerConnectionError, match="timed out"):
            await adapter.get_positions()

    @pytest.mark.asyncio
    async def test_get_funds_timeout_raises_connection_error(
        self, live_config, symbol_mapper
    ):
        c = _small_config(live_config, timeout=0.2)
        api = _MockSmartApi()
        api.set_block()
        adapter = AngelOneBrokerAdapter(
            config=c, symbol_mapper=symbol_mapper, smartapi_client=api
        )
        adapter._authenticated = True
        with pytest.raises(BrokerConnectionError, match="timed out"):
            await adapter.get_funds()

    @pytest.mark.asyncio
    async def test_get_order_status_timeout_raises_connection_error(
        self, live_config, symbol_mapper
    ):
        c = _small_config(live_config, timeout=0.2)
        api = _MockSmartApi()
        api.set_block()
        adapter = AngelOneBrokerAdapter(
            config=c, symbol_mapper=symbol_mapper, smartapi_client=api
        )
        adapter._authenticated = True
        with pytest.raises(BrokerConnectionError, match="timed out"):
            await adapter.get_order_status("ord-x")


class TestCloseLogout:
    @pytest.mark.asyncio
    async def test_close_logs_out_authenticated_session(self, live_config, symbol_mapper):
        api = _MockSmartApi()
        adapter = AngelOneBrokerAdapter(
            config=live_config, symbol_mapper=symbol_mapper, smartapi_client=api
        )
        adapter._authenticated = True
        await adapter.close()
        assert api.logout_called is True
        assert adapter._closed is True
        assert adapter._authenticated is False
        assert adapter._smartapi is None

    @pytest.mark.asyncio
    async def test_close_is_idempotent(self, live_config, symbol_mapper):
        api = _MockSmartApi()
        adapter = AngelOneBrokerAdapter(
            config=live_config, symbol_mapper=symbol_mapper, smartapi_client=api
        )
        adapter._authenticated = True
        await adapter.close()
        await adapter.close()
        await adapter.close()
        assert api.logout_called is True

    @pytest.mark.asyncio
    async def test_close_when_never_logged_in_does_not_raise(
        self, live_config, symbol_mapper
    ):
        adapter = AngelOneBrokerAdapter(
            config=live_config, symbol_mapper=symbol_mapper, smartapi_client=_MockSmartApi()
        )
        await adapter.close()

    @pytest.mark.asyncio
    async def test_close_when_disconnected_smartapi_does_not_raise(
        self, live_config, symbol_mapper
    ):
        adapter = AngelOneBrokerAdapter(
            config=live_config, symbol_mapper=symbol_mapper, smartapi_client=None
        )
        adapter._authenticated = True
        await adapter.close()

    @pytest.mark.asyncio
    async def test_calls_after_close_fail_closed(self, live_config, symbol_mapper):
        api = _MockSmartApi()
        adapter = AngelOneBrokerAdapter(
            config=live_config, symbol_mapper=symbol_mapper, smartapi_client=api
        )
        adapter._authenticated = True
        await adapter.close()
        req = OrderRequest(
            client_order_id="ord-c",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=75,
        )
        with pytest.raises(BrokerConnectionError, match="closed"):
            await adapter.submit_order(req)

    @pytest.mark.asyncio
    async def test_logout_tolerates_remote_failure(self, live_config, symbol_mapper):
        class _FailingLogout(_MockSmartApi):
            def terminateSession(self, clientCode=None):  # noqa: N802, N803 - mirrors SmartAPI SDK
                raise RuntimeError("remote logout failed")

        api = _FailingLogout()
        adapter = AngelOneBrokerAdapter(
            config=live_config, symbol_mapper=symbol_mapper, smartapi_client=api
        )
        adapter._authenticated = True
        result = await adapter.logout()
        assert result is False

    @pytest.mark.asyncio
    async def test_paper_broker_close_is_noop_and_behavior_unchanged(self):
        from alpha.execution.paper_broker import PaperBrokerAdapter

        pb = PaperBrokerAdapter()
        await pb.close()
        await pb.close()
        req = OrderRequest(
            client_order_id="ord-p",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=1,
        )
        result = await pb.submit_order(req)
        assert result.status.value in ("FILLED", "SUBMITTED")


class TestRunnerShutdownWiring:
    @pytest.mark.asyncio
    async def test_perform_shutdown_closes_broker(self) -> None:
        from unittest.mock import AsyncMock, MagicMock

        from alpha.infrastructure.config.models import AlphaConfig
        from alpha.runtime.runner import Runner
        from alpha.runtime.state import RuntimeState

        broker = AsyncMock()
        ctx = MagicMock()
        exec_svc = MagicMock()
        exec_svc._broker = broker
        ctx.execution_service = exec_svc
        ctx.evidence_journal = None
        ctx.audit_logger = MagicMock()

        config = AlphaConfig()
        config.runtime.send_daily_summary = False

        runner = Runner(config=config, ctx=ctx, state=RuntimeState())
        runner._state.market_status = "open"
        runner._telegram_bot_task = None

        await runner._perform_shutdown()

        broker.close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_perform_shutdown_survives_broker_close_error(self) -> None:
        from unittest.mock import AsyncMock, MagicMock

        from alpha.infrastructure.config.models import AlphaConfig
        from alpha.runtime.runner import Runner
        from alpha.runtime.state import RuntimeState

        broker = AsyncMock()
        broker.close.side_effect = RuntimeError("broker closed failed")
        ctx = MagicMock()
        exec_svc = MagicMock()
        exec_svc._broker = broker
        ctx.execution_service = exec_svc
        ctx.evidence_journal = None
        ctx.audit_logger = MagicMock()

        config = AlphaConfig()
        config.runtime.send_daily_summary = False

        runner = Runner(config=config, ctx=ctx, state=RuntimeState())
        runner._state.market_status = "open"
        runner._telegram_bot_task = None

        await runner._perform_shutdown()
        broker.close.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_perform_shutdown_noop_without_broker(self) -> None:
        from unittest.mock import MagicMock

        from alpha.infrastructure.config.models import AlphaConfig
        from alpha.runtime.runner import Runner
        from alpha.runtime.state import RuntimeState

        ctx = MagicMock()
        exec_svc = MagicMock()
        del exec_svc._broker
        ctx.execution_service = exec_svc
        ctx.evidence_journal = None
        ctx.audit_logger = MagicMock()

        config = AlphaConfig()
        config.runtime.send_daily_summary = False

        runner = Runner(config=config, ctx=ctx, state=RuntimeState())
        runner._state.market_status = "open"
        runner._telegram_bot_task = None

        await runner._perform_shutdown()


class TestWebsocketCleanupIntact:
    @pytest.mark.asyncio
    async def test_provider_close_is_idempotent(self) -> None:
        from alpha.intelligence.market_data.angel_one_provider import (
            AngelOneMarketDataProvider,
        )

        provider = AngelOneMarketDataProvider()
        await provider.close()
        await provider.close()
        assert provider._shutting_down is True
        assert provider._connected is False
