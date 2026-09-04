import asyncio

import pytest

from alpha.execution.broker import BrokerAdapter


class TestBrokerAdapterInterface:
    """Verify the BrokerAdapter ABC enforces the correct interface."""

    def test_cannot_instantiate_abstract(self):
        with pytest.raises(TypeError):
            BrokerAdapter()


class TestBrokerAdapterConformance:
    """Verify that a minimal implementation satisfies the ABC."""

    def test_concrete_must_implement_all_methods(self):
        class Incomplete(BrokerAdapter):
            pass

        with pytest.raises(TypeError):
            Incomplete()

    def test_valid_concrete_implementation(self):
        import asyncio

        class ValidBroker(BrokerAdapter):
            async def submit_order(self, request):
                from alpha.execution.models import OrderResult
                return OrderResult(client_order_id=request.client_order_id, status="FILLED")

            async def cancel_order(self, client_order_id):
                return True

            async def get_order_status(self, client_order_id):
                return None

            async def health_check(self):
                return True

        broker = ValidBroker()
        assert asyncio.run(broker.health_check()) is True


class TestBrokerFundsInterface:
    """P0-#10: margin/funds validation interface must fail-closed when the
    broker cannot report funds (default returns None)."""

    def test_default_get_funds_is_none_fail_closed(self):
        class NoFundsBroker(BrokerAdapter):
            async def submit_order(self, request):
                from alpha.execution.models import OrderResult
                return OrderResult(client_order_id=request.client_order_id, status="FILLED")

            async def cancel_order(self, client_order_id):
                return True

            async def get_order_status(self, client_order_id):
                return None

            async def health_check(self):
                return True

        broker = NoFundsBroker()
        result = asyncio.run(broker.get_funds())
        assert result is None

    def test_angel_one_get_funds_fails_closed_when_unavailable(self):
        from alpha.execution.brokers.angel_one import AngelOneBrokerAdapter
        from alpha.execution.brokers.symbol_mapper import AngelOneSymbolMapper
        from alpha.infrastructure.config.models import AlphaConfig

        # P0-#12: the Angel adapter now implements get_funds via SmartAPI
        # getRMS; when funds cannot be verified (API error / malformed RMS
        # response) it must return None so the pre-trade gate fails closed,
        # never a fabricated success.

        class _ErroringClient:
            def getRMS(self):
                raise RuntimeError("getRMS unavailable")

        c = AlphaConfig()
        c.execution.mode = "live"
        c.execution.broker = "angel_one"
        c.angel_one.enable_live_trading = True
        c.angel_one.api_key = "test_api_key"
        c.angel_one.client_code = "TEST123"
        c.angel_one.password = "test_pass"
        c.angel_one.api_min_interval_seconds = 0.0
        adapter = AngelOneBrokerAdapter(
            config=c,
            symbol_mapper=AngelOneSymbolMapper(),
            smartapi_client=_ErroringClient(),
        )
        adapter._authenticated = True
        result = asyncio.run(adapter.get_funds())
        assert result is None
