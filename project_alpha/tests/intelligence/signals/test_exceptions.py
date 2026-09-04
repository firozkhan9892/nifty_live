"""Tests for signal engine exceptions."""

import pytest

from alpha.intelligence.signals.exceptions import (
    IndicatorCalculationError,
    SignalEngineError,
    SignalValidationError,
    StrategyConfigError,
)


class TestSignalExceptions:
    def test_signal_engine_error_inherits_exception(self):
        assert issubclass(SignalEngineError, Exception)

    def test_strategy_config_error_inherits_signal_engine_error(self):
        assert issubclass(StrategyConfigError, SignalEngineError)

    def test_indicator_calculation_error_inherits_signal_engine_error(self):
        assert issubclass(IndicatorCalculationError, SignalEngineError)

    def test_signal_validation_error_inherits_signal_engine_error(self):
        assert issubclass(SignalValidationError, SignalEngineError)

    def test_catch_via_base(self):
        with pytest.raises(SignalEngineError):
            raise StrategyConfigError("bad config")
        with pytest.raises(SignalEngineError):
            raise IndicatorCalculationError("bad calc")
        with pytest.raises(SignalEngineError):
            raise SignalValidationError("bad signal")
