import pytest

from alpha.common.errors import TradingSystemError
from alpha.portfolio.exceptions import PortfolioError, PositionError, PositionSizingError


class TestPortfolioExceptions:
    def test_portfolio_error_inherits(self):
        assert issubclass(PortfolioError, TradingSystemError)

    def test_position_error_inherits(self):
        assert issubclass(PositionError, PortfolioError)

    def test_position_sizing_error_inherits(self):
        assert issubclass(PositionSizingError, PortfolioError)

    def test_portfolio_error_raise(self):
        with pytest.raises(PortfolioError):
            raise PortfolioError("test")

    def test_position_error_message(self):
        with pytest.raises(PositionError, match="invalid"):
            raise PositionError("invalid operation")

    def test_sizing_error_message(self):
        with pytest.raises(PositionSizingError, match="zero"):
            raise PositionSizingError("zero risk")
