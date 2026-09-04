import pytest

from alpha.common.errors import TradingSystemError
from alpha.risk.exceptions import KillSwitchActiveError, RiskEngineError, RiskLimitExceededError


class TestRiskExceptions:
    def test_risk_engine_error_inherits(self):
        assert issubclass(RiskEngineError, TradingSystemError)

    def test_risk_limit_exceeded_inherits(self):
        assert issubclass(RiskLimitExceededError, RiskEngineError)

    def test_kill_switch_active_inherits(self):
        assert issubclass(KillSwitchActiveError, RiskEngineError)

    def test_raise_and_catch_risk_engine_error(self):
        with pytest.raises(RiskEngineError):
            raise RiskEngineError("engine failure")

    def test_raise_risk_limit(self):
        with pytest.raises(RiskLimitExceededError, match="drawdown"):
            raise RiskLimitExceededError("max drawdown exceeded")

    def test_raise_kill_switch(self):
        with pytest.raises(KillSwitchActiveError, match="halted"):
            raise KillSwitchActiveError("trading halted")
