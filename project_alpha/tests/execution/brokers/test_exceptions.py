import pytest

from alpha.execution.exceptions import (
    BrokerApiError,
    BrokerAuthenticationError,
    LiveTradingDisabledError,
    SymbolMappingError,
)


class TestBrokerExceptions:
    def test_broker_authentication_inherits_execution_error(self):
        assert issubclass(BrokerAuthenticationError, Exception)

    def test_broker_api_error_inherits(self):
        assert issubclass(BrokerApiError, Exception)

    def test_symbol_mapping_inherits(self):
        assert issubclass(SymbolMappingError, Exception)

    def test_live_trading_disabled_inherits(self):
        assert issubclass(LiveTradingDisabledError, Exception)

    def test_raise_broker_authentication(self):
        with pytest.raises(BrokerAuthenticationError, match="auth"):
            raise BrokerAuthenticationError("auth failed")

    def test_raise_broker_api(self):
        with pytest.raises(BrokerApiError, match="api error"):
            raise BrokerApiError("api error")

    def test_raise_symbol_mapping(self):
        with pytest.raises(SymbolMappingError, match="unknown"):
            raise SymbolMappingError("unknown symbol")

    def test_raise_live_trading_disabled(self):
        with pytest.raises(LiveTradingDisabledError, match="live"):
            raise LiveTradingDisabledError("live trading disabled")
