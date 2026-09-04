"""P0-#11: circuit-breaker drop-from-session-open.

The rule trips (and latches) when the traded symbol's price falls >=
``circuit_breaker_drop_pct`` below the current session's open price. The
baseline is supplied by the runtime from the intraday candles it already
fetches (``RiskEngine.update_circuit_breaker_reference``). A breach latches
the existing ``MARKET_DATA`` kill-switch domain, requires the deliberate
``RESUME_TRADING`` token to recover, persists across restarts, and never
silently resumes.
"""

import datetime

import pytest

from alpha.common.events import RiskDecision, SignalAction, SignalEvent
from alpha.infrastructure.config.models import AlphaConfig, RiskConfig
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.infrastructure.state.snapshot import RiskState
from alpha.portfolio.models import Portfolio
from alpha.portfolio.service import PortfolioService
from alpha.risk.engine import KILL_SWITCH_RESET_TOKEN, RiskEngine
from alpha.risk.exceptions import KillSwitchActiveError
from alpha.risk.rules import CircuitBreakerRule, KillSwitchDomain

_IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


def _today_ist() -> datetime.date:
    return datetime.datetime.now(datetime.timezone.utc).astimezone(_IST).date()


def _yesterday_ist() -> datetime.date:
    return _today_ist() - datetime.timedelta(days=1)


def _now_for(ist_date: datetime.date) -> datetime.datetime:
    """UTC-naive timestamp whose IST date equals *ist_date* (12:00 IST)."""
    ist = datetime.datetime.combine(ist_date, datetime.time(12, 0), tzinfo=_IST)
    return ist.astimezone(datetime.timezone.utc).replace(tzinfo=None)


def _signal(
    quantity: int = 1,
    instrument: str = "NIFTY",
    current_price: float | None = None,
) -> SignalEvent:
    metadata: dict[str, float] = {}
    if current_price is not None:
        metadata["current_price"] = current_price
    return SignalEvent(
        strategy_id="trend_v1",
        instrument=instrument,
        action=SignalAction.BUY,
        confidence=0.85,
        quantity=quantity,
        reason="Test",
        metadata=metadata,
    )


def _portfolio(initial_capital: float = 1_000_000.0) -> Portfolio:
    return Portfolio(initial_capital=initial_capital, cash=initial_capital)


def _rule(threshold: float = 5.0) -> CircuitBreakerRule:
    return CircuitBreakerRule(RiskConfig(circuit_breaker_drop_pct=threshold))


class TestCircuitBreakerRule:
    def test_passes_when_not_armed(self) -> None:
        rule = _rule()
        verdict = rule.check(_signal(current_price=80.0), _portfolio())
        assert verdict.approved is True
        assert rule.tripped is False

    def test_approves_when_price_above_session_open(self) -> None:
        rule = _rule(threshold=5.0)
        rule.set_session_open("NIFTY", _today_ist(), 100.0)
        verdict = rule.check(_signal(current_price=100.0), _portfolio())
        assert verdict.approved is True

    def test_approves_below_threshold(self) -> None:
        rule = _rule(threshold=5.0)
        rule.set_session_open("NIFTY", _today_ist(), 100.0)
        verdict = rule.check(_signal(current_price=96.0), _portfolio())
        assert verdict.approved is True
        assert rule.tripped is False

    def test_trips_at_exact_threshold(self) -> None:
        rule = _rule(threshold=5.0)
        rule.set_session_open("NIFTY", _today_ist(), 100.0)
        verdict = rule.check(_signal(current_price=95.0), _portfolio())
        assert verdict.approved is False
        assert "circuit breaker" in verdict.reason
        assert rule.tripped is True

    def test_trips_above_threshold(self) -> None:
        rule = _rule(threshold=5.0)
        rule.set_session_open("NIFTY", _today_ist(), 100.0)
        verdict = rule.check(_signal(current_price=90.0), _portfolio())
        assert verdict.approved is False
        assert "circuit breaker" in verdict.reason
        assert rule.tripped is True

    def test_latches_after_trip_even_when_price_recovers(self) -> None:
        rule = _rule(threshold=5.0)
        rule.set_session_open("NIFTY", _today_ist(), 100.0)
        rule.check(_signal(current_price=90.0), _portfolio())
        verdict = rule.check(_signal(current_price=100.0), _portfolio())
        assert verdict.approved is False
        assert rule.tripped is True

    def test_fail_closed_when_price_missing_after_armed(self) -> None:
        rule = _rule(threshold=5.0)
        rule.set_session_open("NIFTY", _today_ist(), 100.0)
        verdict = rule.check(_signal(), _portfolio())
        assert verdict.approved is False
        assert "circuit breaker" in verdict.reason
        assert rule.tripped is False  # not a breach; just cannot verify the drop

    def test_fail_closed_on_invalid_baseline(self) -> None:
        rule = _rule(threshold=5.0)
        rule.set_session_open("NIFTY", _today_ist(), 0.0)
        verdict = rule.check(_signal(current_price=100.0), _portfolio())
        assert verdict.approved is False
        assert rule.tripped is False

    def test_fail_closed_on_stale_baseline_date(self) -> None:
        rule = _rule(threshold=5.0)
        rule.set_session_open("NIFTY", _yesterday_ist(), 100.0)
        verdict = rule.check(
            _signal(current_price=100.0), _portfolio(), now=_now_for(_today_ist())
        )
        assert verdict.approved is False
        assert rule.tripped is False

    def test_fail_closed_on_nan_current_price(self) -> None:
        rule = _rule(threshold=5.0)
        rule.set_session_open("NIFTY", _today_ist(), 100.0)
        verdict = rule.check(_signal(current_price=float("nan")), _portfolio())
        assert verdict.approved is False
        assert rule.tripped is False

    def test_fail_closed_on_infinite_current_price(self) -> None:
        rule = _rule(threshold=5.0)
        rule.set_session_open("NIFTY", _today_ist(), 100.0)
        verdict = rule.check(_signal(current_price=float("inf")), _portfolio())
        assert verdict.approved is False
        assert rule.tripped is False

    def test_fail_closed_on_nan_baseline(self) -> None:
        rule = _rule(threshold=5.0)
        rule.set_session_open("NIFTY", _today_ist(), float("nan"))
        verdict = rule.check(_signal(current_price=100.0), _portfolio())
        assert verdict.approved is False
        assert rule.tripped is False

    def test_sell_and_buy_blocked_identically_after_breach(self) -> None:
        rule = _rule(threshold=5.0)
        rule.set_session_open("NIFTY", _today_ist(), 100.0)
        sell = SignalEvent(
            strategy_id="trend_v1",
            instrument="NIFTY",
            action=SignalAction.SELL,
            confidence=0.85,
            quantity=1,
            reason="Test",
            metadata={"current_price": 90.0},
        )
        verdict = rule.check(sell, _portfolio())
        assert verdict.approved is False
        assert rule.tripped is True
        buy = rule.check(_signal(current_price=100.0), _portfolio())
        assert buy.approved is False

    def test_new_session_rearms(self) -> None:
        rule = _rule(threshold=5.0)
        rule.set_session_open("NIFTY", _yesterday_ist(), 100.0)
        verdict = rule.check(
            _signal(current_price=80.0), _portfolio(), now=_now_for(_yesterday_ist())
        )
        assert verdict.approved is False
        assert rule.tripped is True
        # A fresh session baseline re-arms the detector.
        rule.set_session_open("NIFTY", _today_ist(), 100.0)
        assert rule.tripped is False
        verdict = rule.check(
            _signal(current_price=96.0), _portfolio(), now=_now_for(_today_ist())
        )
        assert verdict.approved is True

    def test_restore_restores_trip(self) -> None:
        rule = _rule(threshold=5.0)
        rule.restore(tripped=True, reason="breach", session_date=_today_ist())
        assert rule.tripped is True
        verdict = rule.check(_signal(current_price=100.0), _portfolio())
        assert verdict.approved is False
        assert "circuit breaker" in verdict.reason

    def test_restore_stale_session_rearms(self) -> None:
        rule = _rule(threshold=5.0)
        rule.restore(tripped=True, reason="breach", session_date=_yesterday_ist())
        # New session: the detector re-arms; safety is still held by the kill switch.
        assert rule.tripped is False

    def test_restore_clear_passes(self) -> None:
        rule = _rule(threshold=5.0)
        rule.restore(tripped=False, reason="", session_date=None)
        assert rule.tripped is False
        verdict = rule.check(_signal(current_price=80.0), _portfolio())
        assert verdict.approved is True


@pytest.fixture
def event_bus():
    return EventBus()


@pytest.fixture
def audit_logger(tmp_path):
    return AuditLogger(audit_dir=str(tmp_path / "audit"))


@pytest.fixture
def config():
    return AlphaConfig()


@pytest.fixture
def portfolio_service(event_bus, audit_logger, config):
    return PortfolioService(
        event_bus=event_bus,
        audit_logger=audit_logger,
        config=config,
        run_id="test-run",
        request_id="test-req",
    )


@pytest.fixture
def engine(portfolio_service, config, event_bus, audit_logger):
    return RiskEngine(
        portfolio_service=portfolio_service,
        config=config,
        event_bus=event_bus,
        audit_logger=audit_logger,
        run_id="test-run",
    )


def _arm(
    engine: RiskEngine,
    instrument: str = "NIFTY",
    open_price: float = 100.0,
    session_date: datetime.date | None = None,
) -> None:
    engine.update_circuit_breaker_reference(
        instrument, session_date or _today_ist(), open_price
    )


class TestCircuitBreakerEngine:
    def test_breach_trips_market_data_kill_switch(self, engine) -> None:
        _arm(engine, open_price=100.0)
        decision = engine.evaluate(_signal(current_price=90.0))
        assert decision.decision == RiskDecision.REJECTED
        assert "circuit breaker" in decision.reason
        assert engine.kill_switch_active
        assert KillSwitchDomain.MARKET_DATA in engine.active_kill_switches
        assert "CIRCUIT_BREAKER_KILL" in engine.kill_switch_reason

    def test_below_threshold_no_trip(self, engine) -> None:
        _arm(engine, open_price=100.0)
        decision = engine.evaluate(_signal(current_price=96.0))
        assert decision.decision == RiskDecision.APPROVED
        assert not engine.kill_switch_active

    def test_subsequent_signals_rejected_after_breach(self, engine) -> None:
        _arm(engine, open_price=100.0)
        engine.evaluate(_signal(current_price=90.0))
        decision = engine.evaluate(_signal(current_price=100.0))  # price recovered
        assert decision.decision == RiskDecision.REJECTED
        assert "Kill switch" in decision.reason

    def test_recovery_requires_token(self, engine) -> None:
        _arm(engine, open_price=100.0)
        engine.evaluate(_signal(current_price=90.0))
        with pytest.raises(KillSwitchActiveError):
            engine.deactivate_kill_switch(components=[KillSwitchDomain.MARKET_DATA])
        with pytest.raises(KillSwitchActiveError):
            engine.deactivate_kill_switch(
                confirmation="WRONG", components=[KillSwitchDomain.MARKET_DATA]
            )
        assert engine.kill_switch_active

    def test_market_data_kill_cannot_be_cleared_while_breach_active(self, engine) -> None:
        _arm(engine, open_price=100.0)
        engine.evaluate(_signal(current_price=90.0))
        with pytest.raises(KillSwitchActiveError):
            engine.deactivate_kill_switch(
                confirmation=KILL_SWITCH_RESET_TOKEN,
                components=[KillSwitchDomain.MARKET_DATA],
            )
        assert KillSwitchDomain.MARKET_DATA in engine.active_kill_switches

    def test_market_data_kill_clearable_after_new_session(self, engine) -> None:
        _arm(engine, open_price=100.0, session_date=_yesterday_ist())
        engine.evaluate(_signal(current_price=80.0), now=_now_for(_yesterday_ist()))
        assert engine.kill_switch_active
        # New session baseline re-arms the detector; deliberate resume is honored.
        _arm(engine, open_price=100.0, session_date=_today_ist())
        engine.deactivate_kill_switch(
            confirmation=KILL_SWITCH_RESET_TOKEN,
            components=[KillSwitchDomain.MARKET_DATA],
        )
        assert not engine.kill_switch_active
        decision = engine.evaluate(_signal(current_price=96.0), now=_now_for(_today_ist()))
        assert decision.decision == RiskDecision.APPROVED

    def test_engine_fail_closed_when_price_missing_after_armed(self, engine) -> None:
        _arm(engine, open_price=100.0)
        decision = engine.evaluate(_signal())
        assert decision.decision == RiskDecision.REJECTED
        assert "circuit breaker" in decision.reason
        assert not engine.kill_switch_active  # not a breach, just unverifiable

    def test_export_restore_roundtrip(
        self, engine, portfolio_service, config, event_bus, audit_logger
    ) -> None:
        _arm(engine, open_price=100.0)
        engine.evaluate(_signal(current_price=90.0))
        state = engine.export_state()
        assert state.circuit_breaker_tripped is True
        assert "circuit breaker" in state.circuit_breaker_reason

        restarted = RiskEngine(
            portfolio_service=portfolio_service,
            config=config,
            event_bus=event_bus,
            audit_logger=audit_logger,
            run_id="restarted",
        )
        restarted.load_state(state)
        assert restarted.kill_switch_active
        assert KillSwitchDomain.MARKET_DATA in restarted.active_kill_switches
        decision = restarted.evaluate(_signal(current_price=100.0))
        assert decision.decision == RiskDecision.REJECTED

    def test_restart_with_tripped_breaker_but_lost_kill_switch_auto_kills(self, engine) -> None:
        state = RiskState(
            kill_switch_active=False,
            kill_switch_reason="",
            kill_switches={},
            circuit_breaker_tripped=True,
            circuit_breaker_reason="persisted breach",
            circuit_breaker_session_date=_today_ist(),
        )
        engine.load_state(state)
        assert engine.kill_switch_active
        assert KillSwitchDomain.MARKET_DATA in engine.active_kill_switches
        assert "CIRCUIT_BREAKER_KILL" in engine.kill_switch_reason

    def test_backtest_compatibility_no_baseline_approves(self, engine) -> None:
        backtest_now = datetime.datetime(2026, 1, 5, 5, 0, 0)
        decision = engine.evaluate(_signal(current_price=100.0), now=backtest_now)
        assert decision.decision == RiskDecision.APPROVED
        assert not engine.kill_switch_active
