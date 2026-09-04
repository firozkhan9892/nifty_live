
import datetime

import pytest

from alpha.common.events import (
    KillSeverity,
    KillSwitchEvent,
    RiskDecision,
    RiskDecisionEvent,
    SignalAction,
    SignalEvent,
)
from alpha.infrastructure.config.models import AlphaConfig, RiskConfig
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.portfolio.models import Portfolio, Position, Trade, TradeSide
from alpha.portfolio.service import PortfolioService
from alpha.risk.engine import KILL_SWITCH_RESET_TOKEN, RiskEngine
from alpha.risk.exceptions import KillSwitchActiveError
from alpha.risk.rules import MaxPositionSizeRule, RiskRule, RiskVerdict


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


def _signal(
    action: SignalAction = SignalAction.BUY,
    quantity: int = 10,
    confidence: float = 0.85,
    strategy_id: str = "trend_v1",
    instrument: str = "NIFTY",
    metadata: dict | None = None,
) -> SignalEvent:
    return SignalEvent(
        strategy_id=strategy_id,
        instrument=instrument,
        action=action,
        confidence=confidence,
        quantity=quantity,
        reason="Test signal",
        metadata=metadata or {},
    )


class TestRiskEngineEvaluate:
    def test_approves_valid_signal(self, engine):
        signal = _signal(quantity=10)
        decision = engine.evaluate(signal)
        assert decision.decision == RiskDecision.APPROVED
        assert decision.approved_quantity == 10
        assert decision.signal_id == signal.event_id

    def test_rejects_excessive_quantity(self, engine):
        signal = _signal(quantity=9999)
        decision = engine.evaluate(signal)
        # Engine modifies qty to max allowed (100), so decision is MODIFIED
        assert decision.decision == RiskDecision.MODIFIED
        assert decision.approved_quantity == 100
        assert "exceeds max" in decision.reason

    def test_modifies_quantity_when_possible(self, engine):
        signal = _signal(quantity=9999, metadata={"stop_loss": 90.0, "current_price": 100.0})
        decision = engine.evaluate(signal)
        assert decision.decision == RiskDecision.MODIFIED
        assert decision.approved_quantity <= 100

    def test_drawdown_rule_rejects(self, engine, portfolio_service):
        engine.evaluate(_signal(quantity=1))
        portfolio_service.process_trade(
            Trade(instrument="NIFTY", side=TradeSide.BUY, quantity=900, price=1000.0)
        )
        portfolio_service.mark_to_market("NIFTY", 1100.0)
        engine.evaluate(_signal(quantity=1))
        portfolio_service.mark_to_market("NIFTY", 500.0)
        signal = _signal(quantity=1)
        decision = engine.evaluate(signal)
        assert decision.decision == RiskDecision.REJECTED
        assert "Drawdown" in decision.reason

    def test_kill_switch_rejects(self, engine):
        engine.activate_kill_switch(reason="Test kill")
        signal = _signal(quantity=1)
        decision = engine.evaluate(signal)
        assert decision.decision == RiskDecision.REJECTED
        assert "Kill switch" in decision.reason

    def test_full_flow_approve_with_position(self, engine, portfolio_service):
        portfolio_service.process_trade(
            Trade(instrument="NIFTY", side=TradeSide.BUY, quantity=10, price=100.0)
        )
        portfolio_service.mark_to_market("NIFTY", 110.0)
        signal = _signal(quantity=5)
        decision = engine.evaluate(signal)
        assert decision.decision == RiskDecision.APPROVED


class TestRiskEngineKillSwitch:
    def test_activate_and_deactivate(self, engine):
        assert not engine.kill_switch_active
        engine.activate_kill_switch(reason="Manual override")
        assert engine.kill_switch_active
        engine.deactivate_kill_switch(confirmation=KILL_SWITCH_RESET_TOKEN)
        assert not engine.kill_switch_active

    def test_activate_publishes_event(self, engine, event_bus):
        published = []
        event_bus.subscribe(KillSwitchEvent, lambda e: published.append(e))
        engine.activate_kill_switch(reason="Emergency", severity=KillSeverity.CRITICAL)
        assert len(published) == 1
        assert published[0].reason == "Emergency"
        assert published[0].severity == KillSeverity.CRITICAL

    def test_audit_log_on_kill(self, engine, audit_logger):
        engine.activate_kill_switch(reason="Test")
        entries = audit_logger.read_entries()
        kill_entries = [e for e in entries if e["event_type"] == "kill_switch_activated"]
        assert len(kill_entries) == 1
        assert kill_entries[0]["reason"] == "Test"

    def test_audit_log_on_deactivate(self, engine, audit_logger):
        engine.activate_kill_switch(reason="Test")
        engine.deactivate_kill_switch(confirmation=KILL_SWITCH_RESET_TOKEN)
        entries = audit_logger.read_entries()
        deact = [e for e in entries if e["event_type"] == "kill_switch_deactivated"]
        assert len(deact) == 1

    def test_kill_switch_without_rule_raises(
        self, portfolio_service, config, event_bus, audit_logger
    ):
        engine = RiskEngine(
            portfolio_service=portfolio_service,
            config=config,
            event_bus=event_bus,
            audit_logger=audit_logger,
            rules=[MaxPositionSizeRule(config.risk)],
        )
        with pytest.raises(KillSwitchActiveError):
            engine.activate_kill_switch()


class TestRiskEngineAudit:
    def test_audit_log_written_for_approval(self, engine, audit_logger):
        signal = _signal(quantity=5)
        engine.evaluate(signal)
        entries = audit_logger.read_entries()
        decision_entries = [e for e in entries if e["event_type"] == "risk_decision"]
        assert len(decision_entries) >= 1
        assert decision_entries[0]["signal_id"] == signal.event_id
        assert decision_entries[0]["decision"] == "APPROVED"

    def test_audit_log_written_for_rejection(self, engine, audit_logger):
        engine.activate_kill_switch(reason="Test rejection")
        signal = _signal(quantity=5)
        engine.evaluate(signal)
        entries = audit_logger.read_entries()
        decision_entries = [e for e in entries if e["event_type"] == "risk_decision"]
        assert len(decision_entries) >= 1
        assert decision_entries[0]["decision"] == "REJECTED"


class TestRiskEngineSnapshot:
    def test_risk_snapshot_in_decision(self, engine):
        signal = _signal(quantity=5)
        decision = engine.evaluate(signal)
        snapshot = decision.risk_snapshot
        assert "total_value" in snapshot
        assert "cash" in snapshot
        assert "total_exposure" in snapshot
        assert "open_positions" in snapshot
        assert snapshot["kill_switch_active"] is False

    def test_risk_snapshot_with_position(self, engine, portfolio_service):
        portfolio_service.process_trade(
            Trade(instrument="NIFTY", side=TradeSide.BUY, quantity=50, price=5000.0)
        )
        portfolio_service.mark_to_market("NIFTY", 5100.0)
        signal = _signal(quantity=5)
        decision = engine.evaluate(signal)
        assert decision.risk_snapshot["total_exposure"] == 255000.0
        assert decision.risk_snapshot["total_unrealized_pnl"] == 5000.0


class TestRiskEngineTradeResults:
    def test_record_trade_result_updates_daily_loss(self, engine, portfolio_service, config):
        """Live-recorded P&L feeds MaxDailyLossRule so it can reject."""
        engine.record_trade_result(-50000.0)  # 5% loss on 1M capital
        decision = engine.evaluate(_signal(quantity=1))
        assert decision.decision == RiskDecision.REJECTED
        assert "Daily" in decision.reason

    def test_record_trade_result_loss_triggers_cooldown(self, engine):
        """A losing trade activates the cooldown rule for new entries."""
        engine.record_trade_result(-1000.0)
        decision = engine.evaluate(_signal(quantity=1))
        assert decision.decision == RiskDecision.REJECTED
        assert "Cooldown" in decision.reason

    def test_record_trade_result_win_no_cooldown(self, engine):
        engine.record_trade_result(5000.0)
        decision = engine.evaluate(_signal(quantity=1))
        assert decision.decision == RiskDecision.APPROVED


class TestRiskEngineEventBusWiring:
    def test_subscribe_to_bus(self, engine, event_bus):
        engine.subscribe_to(event_bus)
        assert event_bus.subscriber_count(SignalEvent) >= 1

    def test_on_signal_evaluates(self, engine, event_bus):
        published = []
        event_bus.subscribe(RiskDecisionEvent, lambda e: published.append(e))
        engine.subscribe_to(event_bus)
        signal = _signal(quantity=5)
        event_bus.publish(signal)
        assert len(published) >= 1
        assert published[0].decision == RiskDecision.APPROVED


class TestRiskEngineCustomRules:
    def test_custom_rules_used(self, portfolio_service, config, event_bus, audit_logger):
        custom_rule = MaxPositionSizeRule(config.risk)
        engine = RiskEngine(
            portfolio_service=portfolio_service,
            config=config,
            event_bus=event_bus,
            audit_logger=audit_logger,
            rules=[custom_rule],
            run_id="test-run",
        )
        signal = _signal(quantity=9999)
        decision = engine.evaluate(signal)
        assert decision.decision == RiskDecision.MODIFIED
        assert decision.approved_quantity == 100


class _AlwaysPassRule(RiskRule):
    def check(self, signal: SignalEvent, portfolio: Portfolio) -> RiskVerdict:
        return RiskVerdict.pass_(self.__class__.__name__)


class _AlwaysFailRule(RiskRule):
    def check(self, signal: SignalEvent, portfolio: Portfolio) -> RiskVerdict:
        return RiskVerdict.fail(self.__class__.__name__, "test rule rejection")


class _RaisingRule(RiskRule):
    def check(self, signal: SignalEvent, portfolio: Portfolio) -> RiskVerdict:
        raise RuntimeError("simulated rule failure")


class _MissingStatePortfolio:
    total_value = None
    cash = 1000.0
    total_exposure = 0.0
    exposure_pct = 0.0
    return_pct = 0.0
    active_positions = []


class _InvalidStatePortfolio:
    total_value = -500.0
    cash = 1000.0
    total_exposure = 0.0
    exposure_pct = 0.0
    return_pct = 0.0
    active_positions = []


def _engine_with_rules(event_bus, audit_logger, config, portfolio, rules):
    service = PortfolioService(
        event_bus=event_bus,
        audit_logger=audit_logger,
        config=config,
        run_id="test-run",
        request_id="test-req",
        portfolio=portfolio,
    )
    return RiskEngine(
        portfolio_service=service,
        config=config,
        event_bus=event_bus,
        audit_logger=audit_logger,
        rules=rules,
        run_id="test-run",
    )


class TestRiskEngineFailClosed:
    """P0-1: any rule exception, missing risk state, or invalid risk state must REJECT."""

    def test_normal_pass_approves(self, event_bus, audit_logger, config, portfolio_service):
        engine = _engine_with_rules(
            event_bus, audit_logger, config, portfolio_service.portfolio, [_AlwaysPassRule()]
        )
        decision = engine.evaluate(_signal(quantity=10))
        assert decision.decision == RiskDecision.APPROVED
        assert decision.approved_quantity == 10

    def test_normal_rejection_rejects(self, event_bus, audit_logger, config, portfolio_service):
        engine = _engine_with_rules(
            event_bus, audit_logger, config, portfolio_service.portfolio, [_AlwaysFailRule()]
        )
        decision = engine.evaluate(_signal(quantity=10))
        assert decision.decision == RiskDecision.REJECTED
        assert "test rule rejection" in decision.reason
        assert decision.approved_quantity == 0

    def test_rule_exception_rejects(self, event_bus, audit_logger, config, portfolio_service):
        engine = _engine_with_rules(
            event_bus, audit_logger, config, portfolio_service.portfolio, [_RaisingRule()]
        )
        decision = engine.evaluate(_signal(quantity=10))
        assert decision.decision == RiskDecision.REJECTED
        assert "fail-closed" in decision.reason
        assert decision.approved_quantity == 0

    def test_missing_risk_state_rejects(self, event_bus, audit_logger, config):
        engine = _engine_with_rules(
            event_bus, audit_logger, config, _MissingStatePortfolio(), [_AlwaysPassRule()]
        )
        decision = engine.evaluate(_signal(quantity=10))
        assert decision.decision == RiskDecision.REJECTED
        assert "fail-closed" in decision.reason
        assert "total_value" in decision.reason
        assert decision.approved_quantity == 0

    def test_invalid_risk_state_rejects(self, event_bus, audit_logger, config):
        engine = _engine_with_rules(
            event_bus, audit_logger, config, _InvalidStatePortfolio(), [_AlwaysPassRule()]
        )
        decision = engine.evaluate(_signal(quantity=10))
        assert decision.decision == RiskDecision.REJECTED
        assert "fail-closed" in decision.reason
        assert decision.approved_quantity == 0

    def test_multiple_rules_one_failing_rejects(
        self, event_bus, audit_logger, config, portfolio_service
    ):
        engine = _engine_with_rules(
            event_bus,
            audit_logger,
            config,
            portfolio_service.portfolio,
            [_AlwaysPassRule(), _RaisingRule(), _AlwaysPassRule()],
        )
        decision = engine.evaluate(_signal(quantity=10))
        assert decision.decision == RiskDecision.REJECTED
        assert "fail-closed" in decision.reason
        assert "simulated rule failure" in decision.reason
        assert decision.approved_quantity == 0

    def test_rule_failure_never_reaches_execution(
        self, event_bus, audit_logger, config, portfolio_service
    ):
        engine = _engine_with_rules(
            event_bus, audit_logger, config, portfolio_service.portfolio, [_RaisingRule()]
        )
        published = []
        event_bus.subscribe(RiskDecisionEvent, lambda e: published.append(e))
        engine.evaluate(_signal(quantity=10))
        assert len(published) == 1
        assert published[0].decision == RiskDecision.REJECTED
        assert published[0].approved_quantity == 0

    def test_rule_without_now_param_still_approves(
        self, event_bus, audit_logger, config, portfolio_service
    ):
        engine = _engine_with_rules(
            event_bus, audit_logger, config, portfolio_service.portfolio, [_AlwaysPassRule()]
        )
        decision = engine.evaluate(_signal(quantity=10), now=datetime.datetime(2026, 1, 1))
        assert decision.decision == RiskDecision.APPROVED
        assert decision.approved_quantity == 10


class _NonePortfolioService:
    """Portfolio service stub whose ``portfolio`` is unavailable (None)."""

    portfolio = None


class _RaisingSnapshotPortfolio:
    """Portfolio that passes total_value validation but fails snapshot build."""

    total_value = 1000.0
    total_exposure = 0.0
    exposure_pct = 0.0
    total_realized_pnl = 0.0
    total_unrealized_pnl = 0.0
    total_pnl = 0.0
    return_pct = 0.0
    active_positions = []

    @property
    def cash(self):
        raise RuntimeError("portfolio cash unavailable")


class TestRiskEngineAdditionalFailClosed:
    """P0-1: portfolio unavailable and risk-snapshot build failure must fail closed."""

    def test_portfolio_none_fails_closed(
        self, event_bus, audit_logger, config
    ):
        engine = RiskEngine(
            portfolio_service=_NonePortfolioService(),
            config=config,
            event_bus=event_bus,
            audit_logger=audit_logger,
            rules=[_AlwaysPassRule()],
            run_id="test-run",
        )
        decision = engine.evaluate(_signal(quantity=10))
        assert decision.decision == RiskDecision.REJECTED
        assert decision.approved_quantity == 0
        assert "portfolio not available" in decision.reason

    def test_snapshot_build_failure_fails_closed(
        self, event_bus, audit_logger, config
    ):
        engine = _engine_with_rules(
            event_bus,
            audit_logger,
            config,
            _RaisingSnapshotPortfolio(),
            [_AlwaysPassRule()],
        )
        decision = engine.evaluate(_signal(quantity=10))
        assert decision.decision == RiskDecision.REJECTED
        assert decision.approved_quantity == 0
        assert "risk snapshot build failed" in decision.reason


class TestRiskEngineP010Controls:
    """P0-#10: max trades/day + consecutive-loss breaker + per-strategy limits
    enforced through the default RiskEngine rules and record_trade_result."""

    @staticmethod
    def _engine(event_bus, audit_logger, **risk_overrides):
        config = AlphaConfig(risk=RiskConfig(**risk_overrides))
        portfolio_service = PortfolioService(
            event_bus=event_bus,
            audit_logger=audit_logger,
            config=config,
            run_id="test-run",
            request_id="test-req",
        )
        return RiskEngine(
            portfolio_service=portfolio_service,
            config=config,
            event_bus=event_bus,
            audit_logger=audit_logger,
            run_id="test-run",
        )

    def test_max_trades_per_day_blocks_after_cap(self, event_bus, audit_logger):
        engine = self._engine(
            event_bus,
            audit_logger,
            max_trades_per_day=2,
            cooldown_minutes=0,
            max_daily_loss_pct=99.0,
            consecutive_loss_reduction=20,
        )
        engine.record_trade_result(100.0)
        engine.record_trade_result(100.0)
        decision = engine.evaluate(_signal(quantity=1))
        assert decision.decision == RiskDecision.REJECTED
        assert "daily trade cap" in decision.reason

    def test_max_trades_per_day_allows_before_cap(self, event_bus, audit_logger):
        engine = self._engine(
            event_bus,
            audit_logger,
            max_trades_per_day=2,
            cooldown_minutes=0,
            max_daily_loss_pct=99.0,
            consecutive_loss_reduction=20,
        )
        engine.record_trade_result(100.0)
        decision = engine.evaluate(_signal(quantity=1))
        assert decision.decision == RiskDecision.APPROVED

    def test_consecutive_loss_breaker_blocks(self, event_bus, audit_logger):
        engine = self._engine(
            event_bus,
            audit_logger,
            consecutive_loss_reduction=3,
            cooldown_minutes=0,
            max_daily_loss_pct=99.0,
            max_trades_per_day=20,
        )
        for _ in range(3):
            engine.record_trade_result(-100.0)
        decision = engine.evaluate(_signal(quantity=1))
        assert decision.decision == RiskDecision.REJECTED
        assert "consecutive" in decision.reason

    def test_consecutive_loss_breaker_resets_on_win(self, event_bus, audit_logger):
        engine = self._engine(
            event_bus,
            audit_logger,
            consecutive_loss_reduction=3,
            cooldown_minutes=0,
            max_daily_loss_pct=99.0,
            max_trades_per_day=20,
        )
        for _ in range(2):
            engine.record_trade_result(-100.0)
        engine.record_trade_result(500.0)
        decision = engine.evaluate(_signal(quantity=1))
        assert decision.decision == RiskDecision.APPROVED

    def test_per_strategy_limit_blocks(self, event_bus, audit_logger):
        engine = self._engine(
            event_bus,
            audit_logger,
            per_strategy_max_open_positions=1,
            consecutive_loss_reduction=20,
            max_trades_per_day=20,
            cooldown_minutes=0,
            max_daily_loss_pct=99.0,
        )
        position = Position(
            instrument="NIFTY", side=TradeSide.BUY, strategy_id="s1"
        )
        engine.portfolio.add_position(position)
        decision = engine.evaluate(_signal(quantity=1, strategy_id="s1"))
        assert decision.decision == RiskDecision.REJECTED
        assert "per-strategy" in decision.reason
