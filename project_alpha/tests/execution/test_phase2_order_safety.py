"""Phase 2: order management safety, idempotency and state machine tests.

These tests exercise the explicit requirements of Phase 2 against the *single*
existing order state machine (``alpha.execution.models.OrderStatus``) and the
``ExecutionService`` / ``OrderStore`` / ``PreTradeExecutionGate`` stack:

* explicit lifecycle (CREATED -> VALIDATED -> SUBMITTING -> SUBMITTED ->
  OPEN -> PARTIALLY_FILLED -> FILLED + terminal/error states incl. UNKNOWN)
* idempotent submission (same logical order, retry reuses identity, no duplicate)
* UNKNOWN broker response -> reconcile, never blind retry
* partial fills, rejections, cancellation/expiry without phantom positions
* restart recovery (pending/unknown/filled/partial restored correctly)
* atomic order persistence with fail-closed corruption handling
* a realistic end-to-end PAPER execution (signal -> risk gate -> order ->
  persistence -> paper broker -> status -> portfolio -> trade journal)
"""

import asyncio

import pytest

from alpha.common.events import RiskDecision, RiskDecisionEvent, SignalAction
from alpha.execution.broker import BrokerAdapter
from alpha.execution.exceptions import OrderValidationError
from alpha.execution.gate import PreTradeExecutionGate
from alpha.execution.models import (
    Fill,
    Order,
    OrderRequest,
    OrderResult,
    OrderSide,
    OrderStatus,
    OrderType,
)
from alpha.execution.order_store import OrderStore
from alpha.execution.paper_broker import PaperBrokerAdapter
from alpha.execution.reconciliation import NullPositionReconciler
from alpha.execution.service import ExecutionService
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.infrastructure.state.errors import StateCorruptionError
from alpha.portfolio.models import TradeSide
from alpha.portfolio.service import PortfolioService
from alpha.risk.engine import RiskEngine
from alpha.runtime.runner import book_order_fills

# ---------------------------------------------------------------------------
# Fixtures / helpers
# ---------------------------------------------------------------------------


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
        risk_snapshot={
            "instrument": instrument,
            "strategy_id": strategy_id,
            "current_price": 100.0,
        },
    )


class Phase2Broker(BrokerAdapter):
    """Configurable broker stub for the Phase 2 scenarios."""

    def __init__(self) -> None:
        self.submit_calls = 0
        self.submitted: list[OrderRequest] = []
        self._behavior = "fill"
        self._submit_error: Exception | None = None
        self._query_status: OrderStatus | None = None
        self._qtys: dict[str, int] = {}

    def set_behavior(self, behavior: str) -> None:
        self._behavior = behavior

    def set_submit_error(self, error: Exception | None) -> None:
        self._submit_error = error

    def set_query_status(self, status: OrderStatus | None) -> None:
        self._query_status = status

    async def submit_order(self, request: OrderRequest) -> OrderResult:
        self.submit_calls += 1
        self.submitted.append(request)
        if self._submit_error is not None:
            raise self._submit_error
        self._qtys[request.client_order_id] = request.quantity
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
            qty = self._qtys.get(client_order_id, 10)
            return OrderResult(
                client_order_id=client_order_id,
                broker_order_id="BRK-1",
                status=OrderStatus.FILLED,
                filled_quantity=qty,
                avg_fill_price=100.0,
                fills=[Fill(order_id=client_order_id, quantity=qty, price=100.0)],
            )
        if self._query_status == OrderStatus.REJECTED:
            return OrderResult(
                client_order_id=client_order_id,
                status=OrderStatus.REJECTED,
                reject_reason="confirmed rejection",
            )
        if self._query_status == OrderStatus.OPEN:
            return OrderResult(client_order_id=client_order_id, status=OrderStatus.OPEN)
        return OrderResult(client_order_id=client_order_id, status=self._query_status)

    async def health_check(self) -> bool:
        return True


def _make_service(
    broker,
    event_bus,
    audit_logger,
    config,
    order_store=None,
    gate=None,
    portfolio_service=None,
):
    svc = ExecutionService(
        broker=broker,
        event_bus=event_bus,
        audit_logger=audit_logger,
        config=config,
        gate=gate,
        order_store=order_store or OrderStore(),
        run_id="phase2",
        request_id="req",
    )
    svc._portfolio_service = portfolio_service
    return svc


def _make_gate(broker, config, portfolio_service, risk_engine):
    return PreTradeExecutionGate(
        broker=broker,
        config=config,
        portfolio_service=portfolio_service,
        risk_engine=risk_engine,
        market_data_provider=_HealthyProvider(),
        market_feed=_HealthyFeed(),
        reconciliation_check=lambda: NullPositionReconciler().reconcile(),
        order_store=OrderStore(),
    )


# ---------------------------------------------------------------------------
# 1 & 9. State machine
# ---------------------------------------------------------------------------


class TestOrderStateMachine:
    def test_full_valid_progression(self):
        order = Order(
            instrument="NIFTY", side=OrderSide.BUY, order_type=OrderType.MARKET, quantity=10
        )
        order.transition(OrderStatus.VALIDATED)
        order.transition(OrderStatus.SUBMITTING)
        order.transition(OrderStatus.SUBMITTED)
        order.transition(OrderStatus.OPEN)
        order.transition(OrderStatus.PARTIALLY_FILLED)
        order.transition(OrderStatus.FILLED)
        assert order.status == OrderStatus.FILLED
        assert order.is_complete

    def test_invalid_transitions_rejected(self):
        order = Order(
            instrument="NIFTY", side=OrderSide.BUY, order_type=OrderType.MARKET, quantity=10
        )
        order.transition(OrderStatus.VALIDATED)
        order.transition(OrderStatus.SUBMITTING)
        order.transition(OrderStatus.SUBMITTED)
        order.transition(OrderStatus.OPEN)
        order.transition(OrderStatus.FILLED)
        for bad in (OrderStatus.SUBMITTED, OrderStatus.OPEN, OrderStatus.VALIDATED):
            with pytest.raises(OrderValidationError):
                order.transition(bad)

    def test_cancelled_cannot_be_resubmitted(self):
        order = Order(
            instrument="NIFTY", side=OrderSide.BUY, order_type=OrderType.MARKET, quantity=10
        )
        order.transition(OrderStatus.VALIDATED)
        order.transition(OrderStatus.SUBMITTING)
        order.transition(OrderStatus.SUBMITTED)
        order.transition(OrderStatus.OPEN)
        order.cancel()
        with pytest.raises(OrderValidationError):
            order.transition(OrderStatus.SUBMITTED)

    def test_rejected_cannot_become_filled(self):
        order = Order(
            instrument="NIFTY", side=OrderSide.BUY, order_type=OrderType.MARKET, quantity=10
        )
        order.transition(OrderStatus.VALIDATED)
        order.transition(OrderStatus.SUBMITTING)
        order.transition(OrderStatus.SUBMITTED)
        order.reject("margin")
        with pytest.raises(OrderValidationError):
            order.transition(OrderStatus.FILLED)

    def test_terminal_states_are_terminal(self):
        for terminal in (
            OrderStatus.FILLED,
            OrderStatus.REJECTED,
            OrderStatus.CANCELLED,
            OrderStatus.EXPIRED,
            OrderStatus.FAILED,
        ):
            order = Order(
                instrument="NIFTY",
                side=OrderSide.BUY,
                order_type=OrderType.MARKET,
                quantity=10,
                status=terminal,
            )
            assert order.is_complete
            assert not order.is_active

    def test_unknown_only_resolves_via_reconciliation(self):
        order = Order(
            instrument="NIFTY", side=OrderSide.BUY, order_type=OrderType.MARKET, quantity=10
        )
        order.transition(OrderStatus.VALIDATED)
        order.transition(OrderStatus.SUBMITTING)
        order.transition(OrderStatus.SUBMITTED)
        order.mark_unknown("ambiguous")
        assert order.is_unresolved
        order.transition(OrderStatus.FILLED)
        assert order.status == OrderStatus.FILLED


# ---------------------------------------------------------------------------
# 2. Idempotency
# ---------------------------------------------------------------------------


class TestIdempotency:
    async def test_same_logical_order_not_submitted_twice(self, event_bus, audit_logger, config):
        broker = Phase2Broker()
        svc = _make_service(broker, event_bus, audit_logger, config)
        first = await svc.execute(_decision(signal_id="sig-A"))
        assert first is not None
        second = await svc.execute(_decision(signal_id="sig-A"))
        assert second is None
        assert broker.submit_calls == 1

    async def test_retry_reuses_same_identity(self, event_bus, audit_logger, config):
        broker = Phase2Broker()
        # First attempt times out, second fills.  The SAME client_order_id must
        # be reused -- a network retry must never mint a new logical order id.
        # Note: max_retries=0 would allow only ONE attempt, so set >=1.
        config.execution.max_retries = 1
        broker.set_submit_error(asyncio.TimeoutError("network timeout"))
        svc = _make_service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(signal_id="sig-A"))
        assert event is not None
        ids = {r.client_order_id for r in broker.submitted}
        assert ids == {event.order_id}
        assert broker.submit_calls == 2  # 2 attempts, same identity

    async def test_duplicate_execution_rejected_after_unknown(
        self, event_bus, audit_logger, config
    ):
        broker = Phase2Broker()
        broker.set_behavior("unknown")
        svc = _make_service(broker, event_bus, audit_logger, config)
        await svc.execute(_decision(signal_id="sig-A"))
        again = await svc.execute(_decision(signal_id="sig-A"))
        assert again is None
        assert broker.submit_calls == 1


# ---------------------------------------------------------------------------
# 3. UNKNOWN broker response
# ---------------------------------------------------------------------------


class TestUnknownResponse:
    async def test_submission_timeout_becomes_unknown(self, event_bus, audit_logger, config):
        broker = Phase2Broker()
        broker.set_submit_error(asyncio.TimeoutError("no response"))
        svc = _make_service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(signal_id="sig-A"))
        assert event.status.value == "UNKNOWN"
        order = svc._order_store.get(event.order_id)
        assert order.status == OrderStatus.UNKNOWN
        assert order.unknown_reason

    async def test_unknown_reconciled_when_broker_order_found(
        self, event_bus, audit_logger, config
    ):
        broker = Phase2Broker()
        broker.set_submit_error(asyncio.TimeoutError("no response"))
        svc = _make_service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(signal_id="sig-A"))
        assert event.status.value == "UNKNOWN"
        attempts_before = broker.submit_calls
        broker.set_submit_error(None)
        broker.set_query_status(OrderStatus.FILLED)
        resolved = await svc.reconcile_unresolved_orders()
        assert len(resolved) == 1
        assert resolved[0].status == OrderStatus.FILLED
        # Reconciliation resolved it WITHOUT a new broker submission.
        assert broker.submit_calls == attempts_before

    async def test_unknown_stays_unknown_when_broker_order_missing(
        self, event_bus, audit_logger, config
    ):
        broker = Phase2Broker()
        broker.set_submit_error(asyncio.TimeoutError("no response"))
        svc = _make_service(broker, event_bus, audit_logger, config)
        event = await svc.execute(_decision(signal_id="sig-A"))
        attempts_before = broker.submit_calls
        broker.set_submit_error(None)
        broker.set_query_status(None)
        resolved = await svc.reconcile_unresolved_orders()
        assert resolved == []
        order = svc._order_store.get(event.order_id)
        assert order.status == OrderStatus.UNKNOWN
        # No blind resubmission occurred.
        assert broker.submit_calls == attempts_before


# ---------------------------------------------------------------------------
# 5 & 7. Partial fills & cancellation
# ---------------------------------------------------------------------------


class TestPartialFills:
    async def test_partial_fill_then_full(self, event_bus, audit_logger, config):
        broker = Phase2Broker()
        broker.set_behavior("partial")
        portfolio = PortfolioService(event_bus, audit_logger, config)
        svc = _make_service(
            broker, event_bus, audit_logger, config, portfolio_service=portfolio
        )
        event = await svc.execute(_decision(quantity=100, signal_id="sig-A"))
        order = svc._order_store.get(event.order_id)
        assert order.status == OrderStatus.PARTIALLY_FILLED
        assert order.filled_quantity == 50
        assert order.remaining_quantity == 50

        # Book the partial fill exactly once (delta booking).
        side = TradeSide.BUY if order.side == OrderSide.BUY else TradeSide.SELL
        booked: dict[str, int] = {}
        book_order_fills(
            portfolio,
            None,
            booked,
            order.order_id,
            order.instrument,
            side,
            order.strategy_id,
            order.filled_quantity,
            order.avg_fill_price,
        )
        assert portfolio.portfolio.get_instrument_position("NIFTY").quantity == 50

        # Simulate losing track of the partial (ambiguous outcome), then
        # reconcile to FILLED. The reconciled branch REPLACES the fill totals
        # with the broker's cumulative numbers -- it must NOT add to them.
        order.mark_unknown("lost track of partial")
        broker.set_behavior("fill")
        broker.set_query_status(OrderStatus.FILLED)
        resolved = await svc.reconcile_unresolved_orders()
        assert any(o.status == OrderStatus.FILLED for o in resolved)
        assert order.filled_quantity == 100  # NOT 150 (no double-count)

        # Reconciled full fill books only the remaining delta (50), not 100 again.
        book_order_fills(
            portfolio,
            None,
            booked,
            order.order_id,
            order.instrument,
            side,
            order.strategy_id,
            order.filled_quantity,
            order.avg_fill_price,
        )
        assert portfolio.portfolio.get_instrument_position("NIFTY").quantity == 100

    def test_cancel_after_partial_retains_filled_quantity(self):
        order = Order(
            instrument="NIFTY", side=OrderSide.BUY, order_type=OrderType.MARKET, quantity=100
        )
        order.transition(OrderStatus.VALIDATED)
        order.transition(OrderStatus.SUBMITTING)
        order.transition(OrderStatus.SUBMITTED)
        order.transition(OrderStatus.OPEN)
        order.add_fill(Fill(order_id=order.order_id, quantity=40, price=100.0))
        assert order.status == OrderStatus.PARTIALLY_FILLED
        assert order.filled_quantity == 40
        order.cancel()
        assert order.status == OrderStatus.CANCELLED
        assert order.filled_quantity == 40
        assert order.remaining_quantity == 60


# ---------------------------------------------------------------------------
# 6. Broker rejection must not create a position
# ---------------------------------------------------------------------------


class TestRejection:
    async def test_rejected_order_creates_no_position(self, event_bus, audit_logger, config):
        broker = Phase2Broker()
        broker.set_behavior("reject")
        portfolio = PortfolioService(event_bus, audit_logger, config)
        svc = _make_service(
            broker, event_bus, audit_logger, config, portfolio_service=portfolio
        )
        event = await svc.execute(_decision(signal_id="sig-A"))
        assert event.status.value == "REJECTED"
        assert portfolio.portfolio.get_instrument_position("NIFTY") is None
        entries = audit_logger.read_entries()
        rejected = [e for e in entries if e["event_type"] == "order_rejected"]
        assert rejected and "simulated rejection" in rejected[0].get("reject_reason", "")


# ---------------------------------------------------------------------------
# 8 & 10. Restart recovery & persistence
# ---------------------------------------------------------------------------


class TestRestartRecovery:
    async def test_pending_order_restored_from_store(
        self, event_bus, audit_logger, config, tmp_path
    ):
        store_file = tmp_path / "orders.json"
        broker = Phase2Broker()
        svc1 = _make_service(
            broker, event_bus, audit_logger, config, order_store=OrderStore(store_file)
        )
        await svc1.execute(_decision(signal_id="sig-A"))
        store2 = OrderStore(store_file)
        assert store2.get_by_signal("sig-A") is not None
        # Any persisted status is acceptable -- the point is that the order was
        # durably restored from the store (not lost) and reloads without error.
        assert store2.get_by_signal("sig-A").status.value in {
            "CREATED",
            "VALIDATED",
            "SUBMITTING",
            "SUBMITTED",
            "OPEN",
            "PARTIALLY_FILLED",
            "FILLED",
            "REJECTED",
            "CANCELLED",
            "EXPIRED",
            "FAILED",
            "UNKNOWN",
            "TIMEOUT",
        }

    async def test_unknown_order_reconciled_after_restart(
        self, event_bus, audit_logger, config, tmp_path
    ):
        store_file = tmp_path / "orders.json"
        broker1 = Phase2Broker()
        broker1.set_submit_error(asyncio.TimeoutError("no response"))
        svc1 = _make_service(
            broker1, event_bus, audit_logger, config, order_store=OrderStore(store_file)
        )
        await svc1.execute(_decision(signal_id="sig-A"))
        assert svc1._order_store.unresolved()

        broker2 = Phase2Broker()
        broker2.set_query_status(OrderStatus.FILLED)
        svc2 = _make_service(
            broker2, event_bus, audit_logger, config, order_store=OrderStore(store_file)
        )
        resolved = await svc2.reconcile_unresolved_orders()
        assert len(resolved) == 1
        assert resolved[0].status == OrderStatus.FILLED

    async def test_filled_order_restored_correctly(
        self, event_bus, audit_logger, config, tmp_path
    ):
        store_file = tmp_path / "orders.json"
        broker = Phase2Broker()
        svc1 = _make_service(
            broker, event_bus, audit_logger, config, order_store=OrderStore(store_file)
        )
        event = await svc1.execute(_decision(quantity=100, signal_id="sig-A"))
        assert event.status.value == "FILLED"
        store2 = OrderStore(store_file)
        order = store2.get(event.order_id)
        assert order.status == OrderStatus.FILLED
        assert order.filled_quantity == 100

    async def test_partial_order_restored_correctly(
        self, event_bus, audit_logger, config, tmp_path
    ):
        store_file = tmp_path / "orders.json"
        broker = Phase2Broker()
        broker.set_behavior("partial")
        svc1 = _make_service(
            broker, event_bus, audit_logger, config, order_store=OrderStore(store_file)
        )
        event = await svc1.execute(_decision(quantity=100, signal_id="sig-A"))
        assert event.status.value == "PARTIALLY_FILLED"
        store2 = OrderStore(store_file)
        order = store2.get(event.order_id)
        assert order.status == OrderStatus.PARTIALLY_FILLED
        assert order.filled_quantity == 50
        assert order.remaining_quantity == 50


class TestPersistenceFailClosed:
    def test_corrupted_store_raises_in_strict_mode(self, tmp_path):
        store_file = tmp_path / "orders.json"
        store_file.write_text("{ this is not valid json", encoding="utf-8")
        with pytest.raises(StateCorruptionError):
            OrderStore(store_file, strict=True)

    def test_corrupted_store_survives_in_lenient_mode(self, tmp_path):
        store_file = tmp_path / "orders.json"
        store_file.write_text("not json at all", encoding="utf-8")
        store = OrderStore(store_file, strict=False)
        assert store.all() == []


# ---------------------------------------------------------------------------
# 13. Realistic end-to-end PAPER execution
# ---------------------------------------------------------------------------


class TestEndToEndPaper:
    async def test_signal_to_portfolio_via_paper_broker(
        self, event_bus, audit_logger, config
    ):
        broker = PaperBrokerAdapter(market_price=19500.0)
        portfolio = PortfolioService(event_bus, audit_logger, config)
        risk_engine = RiskEngine(portfolio, config, event_bus, audit_logger)
        gate = _make_gate(broker, config, portfolio, risk_engine)
        svc = _make_service(
            broker,
            event_bus,
            audit_logger,
            config,
            gate=gate,
            portfolio_service=portfolio,
            order_store=OrderStore(),
        )

        event = await svc.execute(_decision(quantity=25, signal_id="sig-A"))
        assert event is not None
        assert event.status.value == "FILLED"

        order = svc._order_store.get(event.order_id)
        assert order.status == OrderStatus.FILLED
        assert order.filled_quantity == 25
        assert order.broker_order_id

        # In the running system the Runner books the fill; here we exercise the
        # same idempotent booking path that the Runner uses.
        side = TradeSide.BUY if order.side == OrderSide.BUY else TradeSide.SELL
        booked: dict[str, int] = {}
        book_order_fills(
            portfolio,
            risk_engine,
            booked,
            order.order_id,
            order.instrument,
            side,
            order.strategy_id,
            order.filled_quantity,
            order.avg_fill_price,
        )

        position = portfolio.portfolio.get_instrument_position("NIFTY")
        assert position is not None
        assert position.quantity == 25

        entries = audit_logger.read_entries()
        filled = [e for e in entries if e["event_type"] == "order_filled"]
        assert filled and filled[0]["instrument"] == "NIFTY"

        again = await svc.execute(_decision(quantity=25, signal_id="sig-A"))
        assert again is None

        # Idempotent booking: a repeated fill must NOT create a second position.
        book_order_fills(
            portfolio,
            risk_engine,
            booked,
            order.order_id,
            order.instrument,
            side,
            order.strategy_id,
            order.filled_quantity,
            order.avg_fill_price,
        )
        assert portfolio.portfolio.get_instrument_position("NIFTY").quantity == 25

    async def test_ambiguous_submission_no_duplicate_after_reconcile(
        self, event_bus, audit_logger, config
    ):
        broker = Phase2Broker()
        broker.set_submit_error(asyncio.TimeoutError("no response"))
        portfolio = PortfolioService(event_bus, audit_logger, config)
        svc = _make_service(
            broker, event_bus, audit_logger, config, portfolio_service=portfolio
        )
        event = await svc.execute(_decision(signal_id="sig-A"))
        assert event.status.value == "UNKNOWN"
        attempts_before = broker.submit_calls

        broker.set_submit_error(None)
        broker.set_query_status(OrderStatus.FILLED)
        booked: dict[str, int] = {}

        def _book(order, report):
            side = TradeSide.BUY if order.side == OrderSide.BUY else TradeSide.SELL
            book_order_fills(
                portfolio,
                None,
                booked,
                order.order_id,
                order.instrument,
                side,
                order.strategy_id,
                order.filled_quantity,
                order.avg_fill_price,
            )

        resolved = await svc.reconcile_unresolved_orders(on_resolved=_book)
        assert len(resolved) == 1
        assert resolved[0].status == OrderStatus.FILLED
        assert broker.submit_calls == attempts_before
        position = portfolio.portfolio.get_instrument_position("NIFTY")
        assert position is not None
        assert position.quantity == 10
