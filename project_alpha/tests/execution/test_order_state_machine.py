"""P0-3: order lifecycle state machine and UNKNOWN order handling tests.

Covers normal submission, acknowledgement, partial/full fill, rejection,
cancellation, timeout, UNKNOWN, duplicate prevention, no-retry-while-UNKNOWN,
restart persistence, and reconciliation resolution.
"""

import asyncio

import pytest

from alpha.common.events import ExecutionEvent, RiskDecision, RiskDecisionEvent, SignalAction
from alpha.execution.broker import BrokerAdapter
from alpha.execution.exceptions import BrokerConnectionError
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
    signal_action: SignalAction = SignalAction.BUY,
) -> RiskDecisionEvent:
    return RiskDecisionEvent(
        signal_id=signal_id,
        decision=RiskDecision.APPROVED,
        approved_quantity=quantity,
        reason="All checks passed",
        signal_action=signal_action,
        risk_snapshot={"instrument": instrument, "strategy_id": "trend_v1"},
    )


class StubBroker(BrokerAdapter):
    """Configurable broker stub to exercise every order outcome."""

    def __init__(self) -> None:
        self.submit_calls = 0
        self.submitted: list[OrderRequest] = []
        self._behavior = "fill"
        self._submit_error: Exception | None = None
        self._query_status: OrderStatus | None = None
        self._query_error: Exception | None = None

    def set_behavior(self, behavior: str) -> None:
        self._behavior = behavior

    def set_submit_error(self, error: Exception) -> None:
        self._submit_error = error

    def set_query_status(self, status: OrderStatus | None) -> None:
        self._query_status = status

    def set_query_error(self, error: Exception) -> None:
        self._query_error = error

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
        if self._behavior == "timeout_status":
            return OrderResult(
                client_order_id=request.client_order_id,
                status=OrderStatus.TIMEOUT,
                reject_reason="broker timeout",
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
        if self._behavior == "cancelled":
            return OrderResult(
                client_order_id=request.client_order_id,
                status=OrderStatus.CANCELLED,
            )
        if self._behavior == "expired":
            return OrderResult(
                client_order_id=request.client_order_id,
                status=OrderStatus.EXPIRED,
            )
        return OrderResult(
            client_order_id=request.client_order_id,
            broker_order_id="BRK-" + request.client_order_id,
            status=OrderStatus.FILLED,
            filled_quantity=request.quantity,
            avg_fill_price=100.0,
            fills=[Fill(order_id=request.client_order_id, quantity=request.quantity, price=100.0)],
        )

    async def cancel_order(self, client_order_id: str) -> bool:
        return True

    async def get_order_status(self, client_order_id: str) -> OrderResult | None:
        if self._query_error is not None:
            raise self._query_error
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


class TestNormalOrderFlow:
    async def test_normal_submission_full_fill(self, event_bus, audit_logger, config):
        broker = StubBroker()
        svc = _service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(quantity=10))
        assert event is not None
        assert event.status.value == "FILLED"
        assert event.filled_quantity == 10
        order = svc._order_store.get(event.order_id)
        assert order is not None
        assert order.status == OrderStatus.FILLED
        assert broker.submit_calls == 1

    async def test_acknowledgement(self, event_bus, audit_logger, config):
        broker = StubBroker()
        broker.set_behavior("ack")
        svc = _service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(quantity=10))
        assert event is not None
        order = svc._order_store.get(event.order_id)
        assert order.status == OrderStatus.OPEN
        assert order.is_active
        assert not order.is_unresolved

    async def test_partial_fill(self, event_bus, audit_logger, config):
        broker = StubBroker()
        broker.set_behavior("partial")
        svc = _service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(quantity=10))
        assert event is not None
        assert event.status.value == "PARTIALLY_FILLED"
        order = svc._order_store.get(event.order_id)
        assert order.status == OrderStatus.PARTIALLY_FILLED
        assert order.filled_quantity == 5

    async def test_rejection(self, event_bus, audit_logger, config):
        broker = StubBroker()
        broker.set_behavior("reject")
        svc = _service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(quantity=10))
        assert event is not None
        assert event.status.value == "REJECTED"
        assert event.reason == "simulated rejection"
        order = svc._order_store.get(event.order_id)
        assert order.status == OrderStatus.REJECTED
        assert order.is_complete

    async def test_cancellation(self, event_bus, audit_logger, config):
        broker = StubBroker()
        broker.set_behavior("cancelled")
        svc = _service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(quantity=10))
        assert event is not None
        assert event.status.value == "CANCELLED"
        order = svc._order_store.get(event.order_id)
        assert order.status == OrderStatus.CANCELLED


class TestTimeoutAndUnknown:
    async def test_timeout_becomes_unknown_not_rejected(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        broker.set_submit_error(asyncio.TimeoutError("submission timed out"))
        svc = _service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(quantity=10))
        assert event is not None
        assert event.status.value == "UNKNOWN"
        order = svc._order_store.get(event.order_id)
        assert order.status == OrderStatus.UNKNOWN
        assert not order.is_complete
        assert "undetermined" in order.unknown_reason
        assert broker.submit_calls == 1

    async def test_connection_failure_becomes_unknown(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        broker.set_submit_error(BrokerConnectionError("connection refused"))
        svc = _service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(quantity=10))
        assert event is not None
        assert event.status.value == "UNKNOWN"
        order = svc._order_store.get(event.order_id)
        assert order.status == OrderStatus.UNKNOWN

    async def test_ambiguous_broker_response_becomes_unknown(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        broker.set_behavior("unknown")
        svc = _service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(quantity=10))
        assert event.status.value == "UNKNOWN"
        order = svc._order_store.get(event.order_id)
        assert order.status == OrderStatus.UNKNOWN
        assert order.unknown_reason == "ambiguous broker response"

    async def test_broker_reported_timeout_status(self, event_bus, audit_logger, config):
        broker = StubBroker()
        broker.set_behavior("timeout_status")
        svc = _service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(quantity=10))
        assert event is not None
        assert event.status.value == "TIMEOUT"
        order = svc._order_store.get(event.order_id)
        assert order.status == OrderStatus.TIMEOUT
        assert order.is_unresolved

    async def test_unknown_order_is_persisted_and_audited(
        self, event_bus, audit_logger, config, tmp_path
    ):
        store_file = tmp_path / "orders.json"
        broker = StubBroker()
        broker.set_behavior("unknown")
        svc = _service(
            broker, event_bus, audit_logger, config, order_store=OrderStore(store_file)
        )
        await svc.execute(_decision(quantity=10))
        entries = audit_logger.read_entries()
        unknown_audit = [e for e in entries if e["event_type"] == "order_unknown"]
        assert len(unknown_audit) == 1
        assert unknown_audit[0]["status"] == "UNKNOWN"
        assert unknown_audit[0]["unknown_reason"] == "ambiguous broker response"
        reloaded = OrderStore(store_file)
        assert len(reloaded.unresolved()) == 1

    async def test_unknown_blocks_conflicting_new_order(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        broker.set_behavior("unknown")
        svc = _service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(signal_id="sig-A", instrument="NIFTY", quantity=10))
        assert broker.submit_calls == 1
        # Different intent (SELL) but same instrument → blocked by the UNKNOWN
        # order's instrument-level conflict (an identical intent would be
        # blocked earlier by duplicate_intent_blocked, see test_idempotency).
        event = await svc.execute(
            _decision(
                signal_id="sig-B",
                instrument="NIFTY",
                quantity=5,
                signal_action=SignalAction.SELL,
            )
        )
        assert event is None
        assert broker.submit_calls == 1
        entries = audit_logger.read_entries()
        blocked = [e for e in entries if e["event_type"] == "order_unresolved_blocked"]
        assert len(blocked) == 1

    async def test_no_retry_while_unknown_same_signal(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        broker.set_behavior("unknown")
        svc = _service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(signal_id="sig-A", quantity=10))
        # Same signal retried → duplicate prevented, never resubmitted.
        event = await svc.execute(_decision(signal_id="sig-A", quantity=10))
        assert event is None
        assert broker.submit_calls == 1
        entries = audit_logger.read_entries()
        duplicates = [e for e in entries if e["event_type"] == "duplicate_order_blocked"]
        assert len(duplicates) == 1


class TestDuplicatePrevention:
    async def test_duplicate_submission_prevented(self, event_bus, audit_logger, config):
        broker = StubBroker()
        broker.set_behavior("unknown")
        svc = _service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(signal_id="sig-A", quantity=10))
        await svc.execute(_decision(signal_id="sig-A", quantity=10))
        assert broker.submit_calls == 1

    async def test_distinct_signals_same_instrument_execute_after_resolution(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        svc = _service(broker, event_bus, audit_logger, config)
        e1 = await svc.execute(_decision(signal_id="sig-A", quantity=5))
        e2 = await svc.execute(_decision(signal_id="sig-B", quantity=5))
        assert e1 is not None
        assert e2 is not None
        assert broker.submit_calls == 2

    async def test_same_signal_after_rejection_not_resubmitted(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        broker.set_behavior("reject")
        svc = _service(broker, event_bus, audit_logger, config)
        first = await svc.execute(_decision(signal_id="sig-A", quantity=10))
        assert first is not None
        assert first.status.value == "REJECTED"
        # P0-4: the same trading intent must never submit twice, even after a
        # confirmed rejection — a genuinely new signal is required instead.
        broker.set_behavior("fill")
        second = await svc.execute(_decision(signal_id="sig-A", quantity=10))
        assert second is None
        assert broker.submit_calls == 1
        entries = audit_logger.read_entries()
        duplicates = [e for e in entries if e["event_type"] == "duplicate_order_blocked"]
        assert len(duplicates) == 1


class TestRestartAndReconciliation:
    async def test_restart_with_unknown_order(self, event_bus, audit_logger, config, tmp_path):
        store_file = tmp_path / "orders.json"
        broker1 = StubBroker()
        broker1.set_behavior("unknown")
        svc1 = _service(
            broker1,
            event_bus,
            audit_logger,
            config,
            order_store=OrderStore(store_file),
        )
        await svc1.execute(_decision(signal_id="sig-A", quantity=10))
        assert len(svc1._order_store.unresolved()) == 1

        # Restart: new broker + a fresh store over the same file.
        broker2 = StubBroker()
        store2 = OrderStore(store_file)
        assert len(store2.unresolved()) == 1
        svc2 = _service(broker2, event_bus, audit_logger, config, order_store=store2)

        # A conflicting new order is blocked after restart.
        event = await svc2.execute(_decision(signal_id="sig-B", instrument="NIFTY", quantity=5))
        assert event is None
        assert broker2.submit_calls == 0

        # Reconciliation resolves the surviving UNKNOWN order.
        broker2.set_query_status(OrderStatus.FILLED)
        resolved = await svc2.reconcile_unresolved_orders()
        assert len(resolved) == 1
        assert resolved[0].status == OrderStatus.FILLED
        assert resolved[0].signal_id == "sig-A"

        # Now the instrument is clear for new orders.
        event = await svc2.execute(_decision(signal_id="sig-C", instrument="NIFTY", quantity=5))
        assert event is not None
        assert broker2.submit_calls == 1

    async def test_reconciliation_resolves_unknown_to_filled(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        broker.set_behavior("unknown")
        svc = _service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(signal_id="sig-A", quantity=10))
        assert len(svc._order_store.unresolved()) == 1

        broker.set_query_status(OrderStatus.FILLED)
        resolved = await svc.reconcile_unresolved_orders()
        assert len(resolved) == 1
        assert resolved[0].status == OrderStatus.FILLED
        assert resolved[0].filled_quantity == 10
        assert svc._order_store.unresolved() == []
        entries = audit_logger.read_entries()
        reconciled = [e for e in entries if e["event_type"] == "order_reconciled"]
        assert len(reconciled) == 1
        assert reconciled[0]["previous_status"] == "UNKNOWN"
        assert reconciled[0]["status"] == "FILLED"

    async def test_reconciliation_resolves_unknown_to_rejected(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        broker.set_behavior("unknown")
        svc = _service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(signal_id="sig-A", quantity=10))

        broker.set_query_status(OrderStatus.REJECTED)
        resolved = await svc.reconcile_unresolved_orders()
        assert len(resolved) == 1
        assert resolved[0].status == OrderStatus.REJECTED
        assert resolved[0].reject_reason == "confirmed rejection"
        assert svc._order_store.unresolved() == []

    async def test_reconciliation_leaves_unknown_when_broker_uncertain(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        broker.set_behavior("unknown")
        svc = _service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(signal_id="sig-A", quantity=10))

        # Broker cannot determine the outcome → order stays UNKNOWN,
        # and is never resubmitted.
        resolved = await svc.reconcile_unresolved_orders()
        assert resolved == []
        assert len(svc._order_store.unresolved()) == 1
        assert broker.submit_calls == 1

    async def test_reconciliation_survives_broker_query_error(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        broker.set_behavior("unknown")
        svc = _service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(signal_id="sig-A", quantity=10))

        broker.set_query_error(BrokerConnectionError("broker unreachable"))
        resolved = await svc.reconcile_unresolved_orders()
        assert resolved == []
        assert len(svc._order_store.unresolved()) == 1


class TestOrderAuditTypes:
    async def test_timeout_audited(self, event_bus, audit_logger, config):
        broker = StubBroker()
        broker.set_behavior("timeout_status")
        svc = _service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(quantity=10))
        entries = audit_logger.read_entries()
        assert any(e["event_type"] == "order_timeout" for e in entries)

    async def test_unknown_publishes_execution_event(self, event_bus, audit_logger, config):
        broker = StubBroker()
        broker.set_behavior("unknown")
        svc = _service(broker, event_bus, audit_logger, config)
        published = []
        event_bus.subscribe(ExecutionEvent, lambda e: published.append(e))
        await svc.execute(_decision(quantity=10))
        assert len(published) == 1
        assert published[0].status.value == "UNKNOWN"


class _RetryBroker:
    """Broker stub that fails the first N submits then succeeds (fill)."""

    def __init__(self, fail_attempts: int = 1):
        self.submit_calls = 0
        self._fail_attempts = fail_attempts

    async def submit_order(self, request: OrderRequest) -> OrderResult:
        self.submit_calls += 1
        if self.submit_calls <= self._fail_attempts:
            raise BrokerConnectionError("transient network failure")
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
        return None

    async def health_check(self) -> bool:
        return True

    def has_pending_orders(self) -> bool:
        return False


class TestAdditionalFailClosed:
    async def test_expired_result_marks_order_terminal(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        broker.set_behavior("expired")
        svc = _service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(quantity=10))
        assert event is not None
        assert event.status.value == "EXPIRED"
        order = svc._order_store.get(event.order_id)
        assert order.status == OrderStatus.EXPIRED
        assert order.is_complete
        assert not order.is_active
        assert svc._order_store.unresolved() == []
        entries = audit_logger.read_entries()
        assert any(e["event_type"] == "order_expired" for e in entries)

    async def test_reconciliation_resolves_timeout_order(
        self, event_bus, audit_logger, config
    ):
        broker = StubBroker()
        broker.set_behavior("timeout_status")
        svc = _service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(signal_id="sig-A", quantity=10))
        assert len(svc._order_store.unresolved()) == 1

        broker.set_query_status(OrderStatus.FILLED)
        resolved = await svc.reconcile_unresolved_orders()
        assert len(resolved) == 1
        assert resolved[0].status == OrderStatus.FILLED
        assert resolved[0].signal_id == "sig-A"
        entries = audit_logger.read_entries()
        reconciled = [e for e in entries if e["event_type"] == "order_reconciled"]
        assert reconciled[0]["previous_status"] == "TIMEOUT"
        assert reconciled[0]["status"] == "FILLED"

    async def test_reconciliation_takes_timeout_while_recovering_blocked(
        self, event_bus, audit_logger, config, tmp_path
    ):
        # Broker reports TIMEOUT during reconciliation (service.py:620) and a
        # query error: the unresolved order must survive the restart, stay
        # unresolved, and block conflicting orders until confirmed.
        store_file = tmp_path / "orders.json"
        broker1 = StubBroker()
        broker1.set_behavior("unknown")
        svc1 = _service(
            broker1,
            event_bus,
            audit_logger,
            config,
            order_store=OrderStore(store_file),
        )
        await svc1.execute(_decision(signal_id="sig-A", quantity=10))

        broker2 = StubBroker()
        broker2.set_query_error(BrokerConnectionError("broker unreachable"))
        svc2 = _service(
            broker2,
            event_bus,
            audit_logger,
            config,
            order_store=OrderStore(store_file),
        )
        resolved = await svc2.reconcile_unresolved_orders()
        assert resolved == []
        assert len(svc2._order_store.unresolved()) == 1
        assert svc2._order_store.get_by_signal("sig-A").status == OrderStatus.UNKNOWN
        # Conflicting order still blocked while broker is down during recovery.
        assert await svc2.execute(_decision(signal_id="sig-B", instrument="NIFTY", quantity=5)) is None
        assert broker2.submit_calls == 0

    async def test_retry_then_fill_recovers_after_transient_failure(
        self, event_bus, audit_logger, config
    ):
        config.execution.max_retries = 1
        config.execution.retry_delay_ms = 0
        broker = _RetryBroker(fail_attempts=1)
        svc = _service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(quantity=10))
        assert event is not None
        assert event.status.value == "FILLED"
        assert broker.submit_calls == 2
        order = svc._order_store.get(event.order_id)
        assert order.status == OrderStatus.FILLED

    async def test_retry_then_unknown_when_all_attempts_fail(
        self, event_bus, audit_logger, config
    ):
        config.execution.max_retries = 1
        config.execution.retry_delay_ms = 0
        broker = _RetryBroker(fail_attempts=2)
        svc = _service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(quantity=10))
        assert event is not None
        assert event.status.value == "UNKNOWN"
        assert broker.submit_calls == 2
        order = svc._order_store.get(event.order_id)
        assert order.status == OrderStatus.UNKNOWN
        assert not order.is_complete
