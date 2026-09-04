from alpha.runtime.exceptions import RuntimeConfigError, RuntimeCycleError, RuntimeError, RuntimeShutdownError


class TestRuntimeExceptions:
    def test_runtime_error(self) -> None:
        err = RuntimeError("base error")
        assert str(err) == "base error"

    def test_runtime_config_error(self) -> None:
        err = RuntimeConfigError("invalid config")
        assert isinstance(err, RuntimeError)
        assert "invalid config" in str(err)

    def test_runtime_cycle_error(self) -> None:
        err = RuntimeCycleError("cycle failed")
        assert isinstance(err, RuntimeError)
        assert "cycle failed" in str(err)

    def test_runtime_shutdown_error(self) -> None:
        err = RuntimeShutdownError("shutdown issue")
        assert isinstance(err, RuntimeError)
        assert "shutdown issue" in str(err)
