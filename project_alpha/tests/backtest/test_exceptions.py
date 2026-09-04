import pytest

from alpha.backtest.exceptions import (
    BacktestError,
    HistoricalDataError,
    InvalidBacktestConfiguration,
    ReplayError,
)


class TestBacktestExceptions:
    def test_backtest_error_inherits_exception(self):
        assert issubclass(BacktestError, Exception)

    def test_invalid_config_inherits(self):
        assert issubclass(InvalidBacktestConfiguration, BacktestError)

    def test_historical_data_error_inherits(self):
        assert issubclass(HistoricalDataError, BacktestError)

    def test_replay_error_inherits(self):
        assert issubclass(ReplayError, BacktestError)

    def test_raise_backtest_error(self):
        with pytest.raises(BacktestError, match="general"):
            raise BacktestError("general error")

    def test_raise_invalid_config(self):
        with pytest.raises(InvalidBacktestConfiguration, match="bad config"):
            raise InvalidBacktestConfiguration("bad config")

    def test_raise_historical_data(self):
        with pytest.raises(HistoricalDataError, match="no data"):
            raise HistoricalDataError("no data")

    def test_raise_replay(self):
        with pytest.raises(ReplayError, match="replay"):
            raise ReplayError("replay failed")
