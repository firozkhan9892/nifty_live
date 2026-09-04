"""Tests for market data exception hierarchy."""

import pytest

from alpha.intelligence.market_data.exceptions import (
    InstrumentNotFoundError,
    InvalidMarketDataError,
    MarketDataError,
    ProviderConnectionError,
)


class TestMarketDataExceptions:
    def test_market_data_error_inherits_data_error(self):
        assert issubclass(MarketDataError, Exception)

    def test_provider_connection_error_inherits_market_data_error(self):
        assert issubclass(ProviderConnectionError, MarketDataError)

    def test_invalid_market_data_error_inherits_market_data_error(self):
        assert issubclass(InvalidMarketDataError, MarketDataError)

    def test_instrument_not_found_error_inherits_market_data_error(self):
        assert issubclass(InstrumentNotFoundError, MarketDataError)

    def test_provider_connection_error_message(self):
        err = ProviderConnectionError("Broker API unreachable")
        assert "Broker API unreachable" in str(err)

    def test_invalid_market_data_error_message(self):
        err = InvalidMarketDataError("Negative price")
        assert "Negative price" in str(err)

    def test_instrument_not_found_message(self):
        err = InstrumentNotFoundError("NIFTY not in CSV")
        assert "NIFTY not in CSV" in str(err)

    def test_catch_via_base_market_data_error(self):
        with pytest.raises(MarketDataError):
            raise ProviderConnectionError("fail")
        with pytest.raises(MarketDataError):
            raise InvalidMarketDataError("fail")
        with pytest.raises(MarketDataError):
            raise InstrumentNotFoundError("fail")

    def test_exception_chaining(self):
        try:
            raise ValueError("root cause")
        except ValueError as cause:
            err = InvalidMarketDataError("bad data")
            err.__cause__ = cause
        assert err.__cause__ is not None
