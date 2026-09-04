from __future__ import annotations


class BacktestError(Exception):
    pass


class InvalidBacktestConfiguration(BacktestError):
    pass


class HistoricalDataError(BacktestError):
    pass


class ReplayError(BacktestError):
    pass
