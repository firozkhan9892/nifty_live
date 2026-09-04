import pytest

from alpha.common.errors import TradingSystemError
from alpha.execution.exceptions import (
    BrokerConnectionError,
    ExecutionError,
    OrderNotFoundError,
    OrderRejectedError,
    OrderValidationError,
)


class TestExecutionExceptions:
    def test_execution_error_inherits(self):
        assert issubclass(ExecutionError, TradingSystemError)

    def test_order_validation_inherits(self):
        assert issubclass(OrderValidationError, ExecutionError)

    def test_broker_connection_inherits(self):
        assert issubclass(BrokerConnectionError, ExecutionError)

    def test_order_rejected_inherits(self):
        assert issubclass(OrderRejectedError, ExecutionError)

    def test_order_not_found_inherits(self):
        assert issubclass(OrderNotFoundError, ExecutionError)

    def test_raise_execution_error(self):
        with pytest.raises(ExecutionError, match="execution"):
            raise ExecutionError("execution failed")

    def test_raise_validation_error(self):
        with pytest.raises(OrderValidationError, match="invalid"):
            raise OrderValidationError("invalid order")

    def test_raise_broker_connection(self):
        with pytest.raises(BrokerConnectionError, match="connect"):
            raise BrokerConnectionError("cannot connect")

    def test_raise_rejected(self):
        with pytest.raises(OrderRejectedError, match="rejected"):
            raise OrderRejectedError("order rejected")

    def test_raise_not_found(self):
        with pytest.raises(OrderNotFoundError, match="not found"):
            raise OrderNotFoundError("order not found")
