import pytest

from alpha.common.events import ExecutionEvent, RiskDecision, RiskDecisionEvent, SignalAction
from alpha.execution.gate import PreTradeExecutionGate
from alpha.execution.order_store import OrderStore
from alpha.execution.paper_broker import PaperBrokerAdapter
from alpha.execution.reconciliation import NullPositionReconciler
from alpha.execution.service import ExecutionService
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.portfolio.service import PortfolioService
from alpha.risk.engine import RiskEngine


class _HealthyProvider:
    async def health_check(self) -> bool:
        return True


class _HealthyFeed:
    def is_stale(self) -> bool:
        return False

    @property
    def state(self):
        class _State:
            provider_health = "ok"

        return _State()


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
def broker():
    return PaperBrokerAdapter(market_price=19500.0)


@pytest.fixture
def service(broker, event_bus, audit_logger, config):
    return ExecutionService(
        broker=broker,
        event_bus=event_bus,
        audit_logger=audit_logger,
        config=config,
        run_id="test-run",
        request_id="test-req",
    )


def _approved_decision(
    quantity: int = 50,
    signal_id: str = "sig-001",
    instrument: str = "NIFTY",
    strategy_id: str = "trend_v1",
    signal_action: SignalAction = SignalAction.BUY,
) -> RiskDecisionEvent:
    return RiskDecisionEvent(
        signal_id=signal_id,
        decision=RiskDecision.APPROVED,
        approved_quantity=quantity,
        reason="All checks passed",
        signal_action=signal_action,
        risk_snapshot={
            "instrument": instrument,
            "strategy_id": strategy_id,
        },
    )


def _rejected_decision(
    quantity: int = 50,
    reason: str = "Max drawdown exceeded",
) -> RiskDecisionEvent:
    return RiskDecisionEvent(
        signal_id="sig-rej",
        decision=RiskDecision.REJECTED,
        approved_quantity=0,
        reason=reason,
    )


class TestExecutionService:
    async def test_execute_approved_decision(self, service):
        decision = _approved_decision(quantity=25)
        event = await service.execute(decision)
        assert event is not None
        assert isinstance(event, ExecutionEvent)
        assert event.requested_quantity == 25
        assert event.filled_quantity == 25
        assert event.status.value == "FILLED"
        assert event.signal_id == "sig-001"
        assert event.run_id == "test-run"

    async def test_ignores_rejected_decision(self, service):
        decision = _rejected_decision()
        event = await service.execute(decision)
        assert event is None

    async def test_rejected_decision_logged(self, service, audit_logger):
        decision = _rejected_decision()
        await service.execute(decision)
        entries = audit_logger.read_entries()
        # No order events should be written for rejected decisions
        order_events = [e for e in entries if e["event_type"].startswith("order_")]
        assert len(order_events) == 0


class TestExecutionServicePublishesEvents:
    async def test_publishes_execution_event(self, service, event_bus):
        published = []
        event_bus.subscribe(ExecutionEvent, lambda e: published.append(e))

        decision = _approved_decision(quantity=10)
        await service.execute(decision)

        assert len(published) == 1
        assert published[0].instrument == "NIFTY"
        assert published[0].requested_quantity == 10
        assert published[0].filled_quantity == 10
        assert published[0].side == SignalAction.BUY

    async def test_execution_event_has_run_id(self, service, event_bus):
        published = []
        event_bus.subscribe(ExecutionEvent, lambda e: published.append(e))

        await service.execute(_approved_decision(quantity=5))
        assert published[0].run_id == "test-run"

    async def test_execution_event_rejected_path(self, service, event_bus):
        published = []
        event_bus.subscribe(ExecutionEvent, lambda e: published.append(e))

        await service.execute(_rejected_decision())
        assert len(published) == 0


class TestExecutionServiceAudit:
    async def test_audit_log_for_filled_order(self, service, audit_logger):
        await service.execute(_approved_decision(quantity=10))
        entries = audit_logger.read_entries()
        filled = [e for e in entries if e["event_type"] == "order_filled"]
        assert len(filled) >= 1
        assert filled[0]["instrument"] == "NIFTY"
        assert filled[0]["filled_quantity"] == 10

    async def test_audit_log_for_rejected_order(self, broker, event_bus, audit_logger, config):
        broker.set_rejection(True, "Test rejection")
        svc = ExecutionService(
            broker=broker,
            event_bus=event_bus,
            audit_logger=audit_logger,
            config=config,
        )
        await svc.execute(_approved_decision(quantity=10))
        entries = audit_logger.read_entries()
        rejected = [e for e in entries if e["event_type"] == "order_rejected"]
        assert len(rejected) >= 1
        assert "Test rejection" in rejected[0].get("reject_reason", "")


class TestExecutionServiceBrokerIntegration:
    async def test_broker_rejection_handled(self, broker, event_bus, audit_logger, config):
        broker.set_rejection(True, "Insufficient margin")
        svc = ExecutionService(
            broker=broker,
            event_bus=event_bus,
            audit_logger=audit_logger,
            config=config,
        )
        event = await svc.execute(_approved_decision(quantity=10))
        assert event is not None
        assert event.status.value == "REJECTED"
        assert event.reason == "Insufficient margin"

    async def test_partial_fill_not_simulated_by_default(self, service):
        decision = _approved_decision(quantity=100)
        event = await service.execute(decision)
        assert event.filled_quantity == 100  # paper broker fills fully


class TestExecutionServiceEventBusWiring:
    def test_subscribe_to_bus(self, service, event_bus):
        service.subscribe_to(event_bus)
        assert event_bus.subscriber_count(RiskDecisionEvent) >= 1

    async def test_on_decision_executes(self, service, event_bus):
        published = []
        event_bus.subscribe(ExecutionEvent, lambda e: published.append(e))
        service.subscribe_to(event_bus)

        decision = _approved_decision(quantity=5)
        event_bus.publish(decision)

        # Give async handler time to execute
        import asyncio
        await asyncio.sleep(0.05)

        assert len(published) >= 1


class TestExecutionServiceSlippage:
    async def test_slippage_in_execution_event(self, broker, event_bus, audit_logger, config):
        broker = PaperBrokerAdapter(market_price=100.0, slippage_points=2.0)
        svc = ExecutionService(
            broker=broker,
            event_bus=event_bus,
            audit_logger=audit_logger,
            config=config,
        )
        decision = _approved_decision(quantity=10)
        decision.risk_snapshot["instrument"] = "NIFTY"
        event = await svc.execute(decision)
        # slippage = fill - expected (market_price=100, no requested price)
        assert event is not None


class _RecordingBroker(PaperBrokerAdapter):
    def __init__(self, market_price: float = 100.0) -> None:
        super().__init__(market_price=market_price)
        self.submit_calls = 0

    async def submit_order(self, request):
        self.submit_calls += 1
        return await super().submit_order(request)


class TestExecutionServicePreTradeGate:
    @pytest.fixture
    def portfolio_service(self, event_bus, audit_logger, config):
        return PortfolioService(
            event_bus=event_bus,
            audit_logger=audit_logger,
            config=config,
            run_id="test-run",
            request_id="test-req",
        )

    @pytest.fixture
    def risk_engine(self, portfolio_service, event_bus, audit_logger, config):
        return RiskEngine(
            portfolio_service=portfolio_service,
            config=config,
            event_bus=event_bus,
            audit_logger=audit_logger,
            run_id="test-run",
        )

    async def test_gate_block_never_submits_to_broker(
        self, event_bus, audit_logger, config, portfolio_service, risk_engine
    ):
        broker = _RecordingBroker()
        gate = PreTradeExecutionGate(
            broker=broker,
            config=config,
            portfolio_service=portfolio_service,
            risk_engine=risk_engine,
            reconciliation_check=NullPositionReconciler().reconcile,
            run_id="test-run",
        )
        svc = ExecutionService(
            broker=broker,
            event_bus=event_bus,
            audit_logger=audit_logger,
            config=config,
            gate=gate,
            run_id="test-run",
            request_id="test-req",
        )
        # Decision has no current_price; gate cannot verify funds for a BUY → blocks.
        event = await svc.execute(_approved_decision(quantity=10))
        assert event is None
        assert broker.submit_calls == 0

    async def test_gate_block_is_audited(
        self, event_bus, audit_logger, config, portfolio_service, risk_engine
    ):
        broker = _RecordingBroker()
        gate = PreTradeExecutionGate(
            broker=broker,
            config=config,
            portfolio_service=portfolio_service,
            risk_engine=risk_engine,
            reconciliation_check=NullPositionReconciler().reconcile,
            run_id="test-run",
        )
        svc = ExecutionService(
            broker=broker,
            event_bus=event_bus,
            audit_logger=audit_logger,
            config=config,
            gate=gate,
            run_id="test-run",
            request_id="test-req",
        )
        await svc.execute(_approved_decision(quantity=10))
        entries = audit_logger.read_entries()
        blocked = [e for e in entries if e["event_type"] == "pre_trade_gate_blocked"]
        assert len(blocked) == 1
        assert blocked[0]["reason"]

    async def test_gate_block_publishes_no_execution_event(
        self, event_bus, audit_logger, config, portfolio_service, risk_engine
    ):
        broker = _RecordingBroker()
        gate = PreTradeExecutionGate(
            broker=broker,
            config=config,
            portfolio_service=portfolio_service,
            risk_engine=risk_engine,
            reconciliation_check=NullPositionReconciler().reconcile,
            run_id="test-run",
        )
        svc = ExecutionService(
            broker=broker,
            event_bus=event_bus,
            audit_logger=audit_logger,
            config=config,
            gate=gate,
            run_id="test-run",
            request_id="test-req",
        )
        published = []
        event_bus.subscribe(ExecutionEvent, lambda e: published.append(e))
        await svc.execute(_approved_decision(quantity=10))
        assert len(published) == 0

    async def test_healthy_gate_still_executes_paper_path(
        self, event_bus, audit_logger, config, portfolio_service, risk_engine
    ):
        broker = _RecordingBroker(market_price=19500.0)
        decision = RiskDecisionEvent(
            signal_id="sig-healthy",
            decision=RiskDecision.APPROVED,
            approved_quantity=10,
            reason="All checks passed",
            signal_action=SignalAction.BUY,
            risk_snapshot={
                "instrument": "NIFTY",
                "strategy_id": "trend_v1",
                "current_price": 19500.0,
            },
        )
        order_store = OrderStore()
        gate = PreTradeExecutionGate(
            broker=broker,
            config=config,
            portfolio_service=portfolio_service,
            risk_engine=risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
            reconciliation_check=NullPositionReconciler().reconcile,
            order_store=order_store,
            run_id="test-run",
        )
        svc = ExecutionService(
            broker=broker,
            event_bus=event_bus,
            audit_logger=audit_logger,
            config=config,
            gate=gate,
            order_store=order_store,
            run_id="test-run",
            request_id="test-req",
        )
        event = await svc.execute(decision)
        assert event is not None
        assert broker.submit_calls == 1
        assert event.status.value == "FILLED"

    async def test_gate_missing_safety_state_blocks_and_audits(
        self, event_bus, audit_logger, config
    ):
        broker = _RecordingBroker()
        gate = PreTradeExecutionGate(
            broker=broker,
            config=config,
            order_store=OrderStore(),
            run_id="test-run",
        )
        svc = ExecutionService(
            broker=broker,
            event_bus=event_bus,
            audit_logger=audit_logger,
            config=config,
            gate=gate,
            order_store=OrderStore(),
            run_id="test-run",
            request_id="test-req",
        )
        event = await svc.execute(_approved_decision(quantity=10))
        assert event is None
        assert broker.submit_calls == 0
        entries = audit_logger.read_entries()
        blocked = [e for e in entries if e["event_type"] == "pre_trade_gate_blocked"]
        assert len(blocked) == 1
        assert "safety state" in blocked[0]["reason"]

    async def test_gate_check_raising_fails_closed(
        self, event_bus, audit_logger, config
    ):
        broker = _RecordingBroker()

        class _RaisingGate(PreTradeExecutionGate):
            async def check(self, decision, order, request):
                raise RuntimeError("gate internal failure")

        svc = ExecutionService(
            broker=broker,
            event_bus=event_bus,
            audit_logger=audit_logger,
            config=config,
            gate=_RaisingGate(broker=broker, config=config),
            order_store=OrderStore(),
            run_id="test-run",
            request_id="test-req",
        )
        event = await svc.execute(_approved_decision(quantity=10))
        assert event is None
        assert broker.submit_calls == 0
        entries = audit_logger.read_entries()
        blocked = [e for e in entries if e["event_type"] == "pre_trade_gate_blocked"]
        assert len(blocked) == 1
        assert "failed closed" in blocked[0]["reason"]
