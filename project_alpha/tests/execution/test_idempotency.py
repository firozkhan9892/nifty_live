"""P0-4: idempotency and duplicate-order protection tests.

The deterministic intent key (strategy|instrument|side|order_type) guarantees
the same trading intent never submits the same order twice, across retries,
process/worker restarts, duplicate signals, duplicate Telegram/manual requests,
duplicate worker executions, network timeouts, and UNKNOWN states. A genuinely
new signal (distinct signal_id) is allowed once the prior intent reached a
definitive outcome.
"""

import asyncio

import pytest

from alpha.common.events import RiskDecision, RiskDecisionEvent, SignalAction
from alpha.execution.broker import BrokerAdapter
from alpha.execution.models import Fill, OrderRequest, OrderResult, OrderStatus
from alpha.execution.order_store import OrderStore
from alpha.execution.service import ExecutionService
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus


@pytest.fixture
def event_bus():
    return EventBus()


@pytest.fixture
def audit_logger(tmp_path):
    return AuditLogger(audit_dir=str(tmp_path / "audit"))


@pytest.fixture
def config():
    c = AlphaConfig()
    c.execution.max_retries = 0
    c.execution.retry_delay_ms = 0
    return c


def _decision(
    quantity: int = 10,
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
        risk_snapshot={"instrument": instrument, "strategy_id": strategy_id},
    )


class StubBroker(BrokerAdapter):
    """Minimal broker stub with configurable outcomes."""

    def __init__(self) -> None:
        self.submit_calls = 0
        self.submitted: list[OrderRequest] = []
        self._behavior = "fill"
        self._submit_error: Exception | None = None
        self._query_status: OrderStatus | None = None

    def set_behavior(self, behavior: str) -> None:
        self._behavior = behavior

    def set_submit_error(self, error: Exception) -> None:
        self._submit_error = error

    def set_query_status(self, status: OrderStatus) -> None:
        self._query_status = status

    async def submit_order(self, request: OrderRequest) -> OrderResult:
        self.submit_calls += 1
        self.submitted.append(request)
        if self._submit_error is not None:
            raise self._submit_error
        if self._behavior == "reject":
            return OrderResult(
                client_order_id=request.client_order_id,
                status=OrderStatus.REJECTED,
                reject_reason="simulated rejection",
            )
        if self._behavior == "unknown":
            return OrderResult(
                client_order_id=request.client_order_id,
                status=OrderStatus.UNKNOWN,
                reject_reason="ambiguous broker response",
            )
        if self._behavior == "ack":
            return OrderResult(
                client_order_id=request.client_order_id,
                status=OrderStatus.OPEN,
            )
        if self._behavior == "partial":
            half = max(1, request.quantity // 2)
            return OrderResult(
                client_order_id=request.client_order_id,
                broker_order_id="BRK-1",
                status=OrderStatus.PARTIALLY_FILLED,
                filled_quantity=half,
                avg_fill_price=100.0,
                fills=[Fill(order_id=request.client_order_id, quantity=half, price=100.0)],
            )
        return OrderResult(
            client_order_id=request.client_order_id,
            broker_order_id="BRK-1",
            status=OrderStatus.FILLED,
            filled_quantity=request.quantity,
            avg_fill_price=100.0,
            fills=[Fill(order_id=request.client_order_id, quantity=request.quantity, price=100.0)],
        )

    async def cancel_order(self, client_order_id: str) -> bool:
        return True

    async def get_order_status(self, client_order_id: str) -> OrderResult | None:
        if self._query_status is None:
            return None
        if self._query_status == OrderStatus.FILLED:
            return OrderResult(
                client_order_id=client_order_id,
                broker_order_id="BRK-1",
                status=OrderStatus.FILLED,
                filled_quantity=10,
                avg_fill_price=100.0,
                fills=[Fill(order_id=client_order_id, quantity=10, price=100.0)],
            )
        if self._query_status == OrderStatus.REJECTED:
            return OrderResult(
                client_order_id=client_order_id,
                status=OrderStatus.REJECTED,
                reject_reason="confirmed rejection",
            )
        return OrderResult(client_order_id=client_order_id, status=self._query_status)

    async def health_check(self) -> bool:
        return True

    def has_pending_orders(self) -> bool:
        return False


def _service(
    broker: BrokerAdapter,
    event_bus: EventBus,
    audit_logger: AuditLogger,
    config: AlphaConfig,
    order_store: OrderStore | None = None,
) -> ExecutionService:
    return ExecutionService(
        broker=broker,
        event_bus=event_bus,
        audit_logger=audit_logger,
        config=config,
        order_store=order_store or OrderStore(),
        run_id="test-run",
        request_id="test-req",
    )


class TestIntentKey:
    def test_intent_key_is_deterministic_and_stable(self):
        from alpha.execution.models import OrderSide, OrderType

        a = ExecutionService._compute_intent_key(
            "NIFTY", "trend_v1", OrderSide.BUY, OrderType.MARKET
        )
        b = ExecutionService._compute_intent_key(
            "NIFTY", "trend_v1", OrderSide.BUY, OrderType.MARKET
        )
        assert a == b == "trend_v1|NIFTY|BUY|MARKET"

    def test_intent_key_differs_by_intent_component(self):
        from alpha.execution.models import OrderSide, OrderType

        base = ExecutionService._compute_intent_key(
            "NIFTY", "trend_v1", OrderSide.BUY, OrderType.MARKET
        )
        assert ExecutionService._compute_intent_key(
            "NIFTY", "other_strategy", OrderSide.BUY, OrderType.MARKET
        ) != base
        assert ExecutionService._compute_intent_key(
            "BANKNIFTY", "trend_v1", OrderSide.BUY, OrderType.MARKET
        ) != base
        assert ExecutionService._compute_intent_key(
            "NIFTY", "trend_v1", OrderSide.SELL, OrderType.MARKET
        ) != base

    async def test_order_records_and_persists_intent_key(
        self, event_bus, audit_logger, config, tmp_path
    ):
        store_file = tmp_path / "orders.json"
        broker = StubBroker()
        svc = _service(
            broker, event_bus, audit_logger, config, order_store=OrderStore(store_file)
        )
        event = await svc.execute(_decision(signal_id="sig-A"))
        assert event is not None
        order = svc._order_store.get(event.order_id)
        assert order is not None
        assert order.intent_key == "trend_v1|NIFTY|BUY|MARKET"
        reloaded = OrderStore(store_file)
        assert reloaded.get(event.order_id).intent_key == "trend_v1|NIFTY|BUY|MARKET"
        entries = audit_logger.read_entries()
        filled = [e for e in entries if e["event_type"] == "order_filled"]
        assert filled and filled[0]["intent_key"] == "trend_v1|NIFTY|BUY|MARKET"


class TestDuplicatePrevention:
    async def test_same_signal_twice_blocked(self, event_bus, audit_logger, config):
        broker = StubBroker()
        svc = _service(broker, event_bus, audit_logger, config)
        first = await svc.execute(_decision(signal_id="sig-A"))
        assert first is not None
        second = await svc.execute(_decision(signal_id="sig-A"))
        assert second is None
        assert broker.submit_calls == 1

    async def test_same_signal_after_filled_blocked(self, event_bus, audit_logger, config):
        broker = StubBroker()
        svc = _service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(signal_id="sig-A"))
        event = await svc.execute(_decision(signal_id="sig-A"))
        assert event is None
        assert broker.submit_calls == 1

    async def test_same_signal_after_rejected_blocked(self, event_bus, audit_logger, config):
        broker = StubBroker()
        broker.set_behavior("reject")
        svc = _service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(signal_id="sig-A"))
        event = await svc.execute(_decision(signal_id="sig-A"))
        assert event is None
        assert broker.submit_calls == 1
        entries = audit_logger.read_entries()
        blocked = [e for e in entries if e["event_type"] == "duplicate_order_blocked"]
        assert len(blocked) == 1
        assert "completed" in blocked[0]["reason"]

    async def test_retry_after_timeout_blocked(self, event_bus, audit_logger, config):
        broker = StubBroker()
        broker.set_submit_error(asyncio.TimeoutError("submission timed out"))
        svc = _service(broker, event_bus, audit_logger, config)
        first = await svc.execute(_decision(signal_id="sig-A"))
        assert first is not None
        assert first.status.value == "UNKNOWN"
        # Retry after a network timeout must never resubmit the same intent.
        broker.set_submit_error(None)
        second = await svc.execute(_decision(signal_id="sig-A"))
        assert second is None
        assert broker.submit_calls == 1

    async def test_retry_while_unknown_blocked(self, event_bus, audit_logger, config):
        broker = StubBroker()
        broker.set_behavior("unknown")
        svc = _service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(signal_id="sig-A"))
        event = await svc.execute(_decision(signal_id="sig-A"))
        assert event is None
        assert broker.submit_calls == 1

    async def test_duplicate_telegram_manual_request_blocked(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        broker.set_behavior("ack")
        svc = _service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(signal_id="sig-A"))
        # A duplicate manual/Telegram command arrives as a NEW event with the
        # same trading intent while the first order is still live.
        event = await svc.execute(_decision(signal_id="sig-B"))
        assert event is None
        assert broker.submit_calls == 1
        entries = audit_logger.read_entries()
        blocked = [e for e in entries if e["event_type"] == "duplicate_intent_blocked"]
        assert len(blocked) == 1
        assert blocked[0]["intent_key"] == "trend_v1|NIFTY|BUY|MARKET"

    async def test_duplicate_worker_execution_blocked(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        broker.set_behavior("partial")
        svc = _service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(signal_id="sig-A"))
        # A worker re-executes the same decision event while the order is
        # PARTIALLY_FILLED: duplicate is blocked, no double submission.
        event = await svc.execute(_decision(signal_id="sig-A"))
        assert event is None
        assert broker.submit_calls == 1

    async def test_duplicate_partially_filled_intent_from_new_signal_blocked(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        broker.set_behavior("partial")
        svc = _service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(signal_id="sig-A"))
        event = await svc.execute(_decision(signal_id="sig-B"))
        assert event is None
        assert broker.submit_calls == 1


class TestRestartPersistence:
    async def test_same_intent_after_restart_blocked(
        self, event_bus, audit_logger, config, tmp_path
    ):
        store_file = tmp_path / "orders.json"
        broker1 = StubBroker()
        svc1 = _service(
            broker1, event_bus, audit_logger, config, order_store=OrderStore(store_file)
        )
        await svc1.execute(_decision(signal_id="sig-A"))
        assert broker1.submit_calls == 1

        # Process restart: a fresh broker and a fresh store over the same file.
        broker2 = StubBroker()
        store2 = OrderStore(store_file)
        svc2 = _service(broker2, event_bus, audit_logger, config, order_store=store2)

        # Same signal replayed after restart → idempotently blocked.
        event = await svc2.execute(_decision(signal_id="sig-A"))
        assert event is None
        assert broker2.submit_calls == 0

        # A genuinely new signal after restart → allowed.
        event = await svc2.execute(_decision(signal_id="sig-B"))
        assert event is not None
        assert broker2.submit_calls == 1

    async def test_unknown_after_restart_blocks_then_reconciles(
        self, event_bus, audit_logger, config, tmp_path
    ):
        store_file = tmp_path / "orders.json"
        broker1 = StubBroker()
        broker1.set_behavior("unknown")
        svc1 = _service(
            broker1, event_bus, audit_logger, config, order_store=OrderStore(store_file)
        )
        await svc1.execute(_decision(signal_id="sig-A"))
        assert len(svc1._order_store.unresolved()) == 1

        broker2 = StubBroker()
        store2 = OrderStore(store_file)
        svc2 = _service(broker2, event_bus, audit_logger, config, order_store=store2)

        # Same intent (new signal) blocked while UNKNOWN → reconcile first.
        event = await svc2.execute(_decision(signal_id="sig-B"))
        assert event is None
        assert broker2.submit_calls == 0
        entries = audit_logger.read_entries()
        assert any(e["event_type"] == "duplicate_intent_blocked" for e in entries)

        # Reconciliation resolves the UNKNOWN order to FILLED.
        broker2.set_query_status(OrderStatus.FILLED)
        resolved = await svc2.reconcile_unresolved_orders()
        assert len(resolved) == 1
        assert resolved[0].signal_id == "sig-A"

        # Now the genuinely new signal can execute.
        event = await svc2.execute(_decision(signal_id="sig-B"))
        assert event is not None
        assert broker2.submit_calls == 1


class TestGenuinelyNewSignal:
    async def test_new_signal_after_rejected_allowed(self, event_bus, audit_logger, config):
        broker = StubBroker()
        broker.set_behavior("reject")
        svc = _service(broker, event_bus, audit_logger, config)
        first = await svc.execute(_decision(signal_id="sig-A"))
        assert first.status.value == "REJECTED"
        # Same signal still blocked...
        assert await svc.execute(_decision(signal_id="sig-A")) is None
        # ...but a genuinely new signal is allowed.
        broker.set_behavior("fill")
        third = await svc.execute(_decision(signal_id="sig-B"))
        assert third is not None
        assert third.status.value == "FILLED"
        assert broker.submit_calls == 2

    async def test_new_signal_after_filled_allowed(self, event_bus, audit_logger, config):
        broker = StubBroker()
        svc = _service(broker, event_bus, audit_logger, config)
        first = await svc.execute(_decision(signal_id="sig-A"))
        assert first.status.value == "FILLED"
        second = await svc.execute(_decision(signal_id="sig-B"))
        assert second is not None
        assert broker.submit_calls == 2

    async def test_new_intent_on_same_instrument_allowed(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        svc = _service(broker, event_bus, audit_logger, config)
        first = await svc.execute(_decision(signal_id="sig-A"))
        assert first.status.value == "FILLED"
        # Different direction is a different intent: allowed immediately.
        second = await svc.execute(
            _decision(signal_id="sig-B", signal_action=SignalAction.SELL)
        )
        assert second is not None
        assert broker.submit_calls == 2


class TestConcurrency:
    async def test_concurrent_duplicate_execution_single_submit(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        svc = _service(broker, event_bus, audit_logger, config)
        decision = _decision(signal_id="sig-A")

        first, second = await asyncio.gather(
            svc.execute(decision), svc.execute(decision)
        )

        results = [r for r in (first, second) if r is not None]
        assert len(results) == 1
        assert broker.submit_calls == 1

    async def test_concurrent_distinct_signals_both_execute(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        svc = _service(broker, event_bus, audit_logger, config)
        results = await asyncio.gather(
            svc.execute(_decision(signal_id="sig-A")),
            svc.execute(_decision(signal_id="sig-B")),
        )
        assert all(r is not None for r in results)
        assert broker.submit_calls == 2
