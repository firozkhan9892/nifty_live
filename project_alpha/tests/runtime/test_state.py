import datetime

from alpha.runtime.state import RuntimeState


class TestRuntimeState:
    def test_default_state(self) -> None:
        state = RuntimeState()
        assert state.current_cycle == 0
        assert state.start_time is None
        assert state.market_status == "stopped"
        assert state.signals_generated == 0
        assert state.signals_rejected == 0
        assert state.signals_risk_rejected == 0
        assert state.orders_placed == 0
        assert state.positions_opened == 0
        assert state.positions_closed == 0
        assert state.mtm_updates == 0
        assert state.errors == 0
        assert state.telegram_messages_sent == 0
        assert state.is_running is False

    def test_reset(self) -> None:
        state = RuntimeState(
            current_cycle=10,
            start_time=datetime.datetime(2026, 7, 1, tzinfo=datetime.timezone.utc),
            market_status="open",
            signals_generated=5,
            signals_rejected=2,
            signals_risk_rejected=1,
            orders_placed=3,
            positions_opened=2,
            positions_closed=1,
            mtm_updates=4,
            errors=1,
            telegram_messages_sent=2,
            is_running=True,
        )
        state.reset()
        assert state.current_cycle == 0
        assert state.start_time is None
        assert state.market_status == "stopped"
        assert state.signals_generated == 0
        assert state.signals_rejected == 0
        assert state.signals_risk_rejected == 0
        assert state.orders_placed == 0
        assert state.positions_opened == 0
        assert state.positions_closed == 0
        assert state.mtm_updates == 0
        assert state.errors == 0
        assert state.telegram_messages_sent == 0
        assert state.is_running is False

    def test_to_dict(self) -> None:
        state = RuntimeState(
            current_cycle=42,
            market_status="open",
            is_running=True,
        )
        d = state.to_dict()
        assert d["current_cycle"] == 42
        assert d["market_status"] == "open"
        assert d["is_running"] is True
        assert d["start_time"] is None
        assert d["signals_generated"] == 0
        assert d["signals_rejected"] == 0
        assert d["signals_risk_rejected"] == 0
        assert d["positions_opened"] == 0
        assert d["positions_closed"] == 0
        assert d["mtm_updates"] == 0
