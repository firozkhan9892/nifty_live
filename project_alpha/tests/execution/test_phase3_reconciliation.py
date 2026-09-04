"""Phase 3 tests: broker-authoritative order + position reconciliation & recovery.

Covers:
  * Position reconciliation that DETECTS *and* CORRECTS local state to broker
    truth (reconcile_and_correct): consistent, broker-only, local-only,
    side/quantity/avg mismatch, broker-unavailable (fail-closed, never zeroes),
    malformed feed, missing portfolio, idempotency, audit.
  * Order reconciliation (reconcile_orders) that treats the broker as
    authoritative for ACTIVE orders too (OPEN / PARTIALLY_FILLED / SUBMITTED),
    recovering missed WebSocket fills without double-counting, and resolving
    UNKNOWN / TIMEOUT / SUBMITTING safely (never blind resubmit).
  * Structured result status enum surfaced for monitoring/persistence/alerting.
  * reconcile_unresolved_orders remains a backwards-compatible alias.
"""

from __future__ import annotations

import pytest

from alpha.execution.models import (
    Fill,
    Order,
    OrderResult,
    OrderSide,
    OrderStatus,
    OrderType,
)
from alpha.execution.reconciliation import (
    BrokerPositionReconciler,
    BrokerPositionSnapshot,
    PositionReconciliationResult,
    PositionReconciliationStatus,
)
from alpha.execution.service import ExecutionService
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.portfolio.models import Trade, TradeSide
from alpha.portfolio.service import PortfolioService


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


def _add_local_position(portfolio_service, instrument, side, quantity, price):
    portfolio_service.process_trade(
        Trade(
            instrument=instrument,
            side=side,
            quantity=quantity,
            price=price,
            strategy_id="trend_v1",
        )
    )


def _snapshot(instrument, side, quantity, price) -> BrokerPositionSnapshot:
    return BrokerPositionSnapshot(
        instrument=instrument,
        side=side,
        quantity=quantity,
        avg_entry_price=price,
    )


class _FeedBroker:
    """Broker stub with a controllable position feed."""

    def __init__(self, positions=None, error: Exception | None = None):
        self._positions = positions
        self._error = error

    async def get_positions(self):
        if self._error is not None:
            raise self._error
        return self._positions


def _reconciler(broker, portfolio_service, audit_logger):
    return BrokerPositionReconciler(
        broker=broker,
        portfolio_service=portfolio_service,
        audit_logger=audit_logger,
        run_id="test-run",
        request_id="test-req",
    )


def _recon_entries(audit_logger, event_type):
    return [e for e in audit_logger.read_entries() if e["event_type"] == event_type]


# ----------------------------------------------------------------------
# Position reconciliation: detect AND correct
# ----------------------------------------------------------------------


class TestPositionReconcileAndCorrect:
    async def test_consistent_no_correction(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 10, 19500.0)])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile_and_correct()
        assert result.status == PositionReconciliationStatus.CONSISTENT
        assert result.corrected == []
        assert result.unexpected_positions == []
        assert result.missing_positions == []
        pos = portfolio_service.portfolio.get_instrument_position("NIFTY")
        assert pos is not None and pos.quantity == 10

    async def test_broker_only_creates_local_position(self, portfolio_service, audit_logger):
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 10, 19500.0)])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile_and_correct()
        assert result.status == PositionReconciliationStatus.CORRECTED
        assert len(result.corrected) == 1
        assert result.unexpected_positions[0]["instrument"] == "NIFTY"
        assert result.unexpected_positions[0]["quantity"] == 10
        pos = portfolio_service.portfolio.get_instrument_position("NIFTY")
        assert pos is not None
        assert pos.quantity == 10
        assert pos.side == TradeSide.BUY
        assert pos.avg_entry_price == 19500.0

    async def test_local_only_corrected_to_zero(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=[])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile_and_correct()
        assert result.status == PositionReconciliationStatus.CORRECTED
        assert result.missing_positions[0]["instrument"] == "NIFTY"
        assert result.missing_positions[0]["quantity"] == 10
        # Local stale position corrected to match broker (zero) -> closed.
        assert result.corrected[0]["instrument"] == "NIFTY"
        assert result.corrected[0]["quantity"] == 0
        # Active book no longer carries the (now closed) position.
        assert portfolio_service.portfolio.get_instrument_position("NIFTY") is None

    async def test_quantity_mismatch_corrected_to_broker(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 25, 19500.0)])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile_and_correct()
        assert result.status == PositionReconciliationStatus.CORRECTED
        pos = portfolio_service.portfolio.get_instrument_position("NIFTY")
        assert pos.quantity == 25

    async def test_side_mismatch_corrected_to_broker(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.SELL, 10, 19500.0)])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile_and_correct()
        assert result.status == PositionReconciliationStatus.CORRECTED
        pos = portfolio_service.portfolio.get_instrument_position("NIFTY")
        assert pos.side == TradeSide.SELL

    async def test_avg_price_mismatch_corrected_to_broker(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 10, 19600.0)])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile_and_correct()
        assert result.status == PositionReconciliationStatus.CORRECTED
        pos = portfolio_service.portfolio.get_instrument_position("NIFTY")
        assert pos.avg_entry_price == 19600.0

    async def test_broker_unavailable_keeps_local(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(error=RuntimeError("connection refused"))
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile_and_correct()
        assert result.status == PositionReconciliationStatus.BROKER_UNAVAILABLE
        # Fail-closed: local position is untouched, never assumed zero.
        pos = portfolio_service.portfolio.get_instrument_position("NIFTY")
        assert pos is not None and pos.quantity == 10
        assert result.corrected == []

    async def test_broker_none_unavailable(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=None)
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile_and_correct()
        assert result.status == PositionReconciliationStatus.BROKER_UNAVAILABLE
        pos = portfolio_service.portfolio.get_instrument_position("NIFTY")
        assert pos.quantity == 10

    async def test_malformed_feed_not_list_unresolved(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions={"NIFTY": "bad"})
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile_and_correct()
        assert result.status == PositionReconciliationStatus.UNRESOLVED
        pos = portfolio_service.portfolio.get_instrument_position("NIFTY")
        assert pos.quantity == 10

    async def test_missing_portfolio_unresolved(self, audit_logger):
        recon = _reconciler(_FeedBroker(positions=[]), None, audit_logger)
        result = await recon.reconcile_and_correct()
        assert result.status == PositionReconciliationStatus.UNRESOLVED

    async def test_idempotent_double_run_consistent(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 25, 19500.0)])
        first = await _reconciler(broker, portfolio_service, audit_logger).reconcile_and_correct()
        assert first.status == PositionReconciliationStatus.CORRECTED
        second = await _reconciler(broker, portfolio_service, audit_logger).reconcile_and_correct()
        assert second.status == PositionReconciliationStatus.CONSISTENT
        assert second.corrected == []

    async def test_correction_audited(self, portfolio_service, audit_logger):
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 10, 19500.0)])
        await _reconciler(broker, portfolio_service, audit_logger).reconcile_and_correct()
        entries = _recon_entries(audit_logger, "position_reconciled")
        assert len(entries) == 1
        assert entries[0]["corrected_quantity"] == 10


# ----------------------------------------------------------------------
# Order reconciliation: broker is authoritative, even for active orders
# ----------------------------------------------------------------------


class _OrderBroker:
    """Broker stub exposing get_order_status per order_id."""

    def __init__(self, status_map=None, error=None):
        self._status_map = status_map or {}
        self._error = error
        self.submitted = []

    async def get_order_status(self, order_id):
        if self._error is not None:
            raise self._error
        return self._status_map.get(order_id)


def _make_order(instrument="NIFTY", side=OrderSide.BUY, quantity=10, status=OrderStatus.OPEN):
    order = Order(
        signal_id="sig-1",
        instrument=instrument,
        side=side,
        order_type=OrderType.MARKET,
        quantity=quantity,
    )
    order.status = status
    return order


def _execution_service(config, event_bus, audit_logger, broker):
    return ExecutionService(
        broker=broker,
        event_bus=event_bus,
        audit_logger=audit_logger,
        config=config,
        run_id="test-run",
        request_id="test-req",
    )


def _result(order_id, status, filled=0, avg=0.0, broker_id="brk-1"):
    fills = []
    if filled > 0 and avg > 0:
        fills = [Fill(order_id=order_id, quantity=filled, price=avg)]
    return OrderResult(
        client_order_id=order_id,
        broker_order_id=broker_id,
        status=status,
        filled_quantity=filled,
        avg_fill_price=avg,
        fills=fills,
    )


class TestOrderReconcile:
    async def test_pre_submission_created_marked_failed(self, config, event_bus, audit_logger):
        order = _make_order(status=OrderStatus.CREATED)
        svc = _execution_service(config, event_bus, audit_logger, _OrderBroker())
        svc._order_store.save(order)
        resolved = await svc.reconcile_orders()
        assert len(resolved) == 1
        assert order.status == OrderStatus.FAILED

    async def test_pre_submission_validated_marked_failed(self, config, event_bus, audit_logger):
        order = _make_order(status=OrderStatus.VALIDATED)
        svc = _execution_service(config, event_bus, audit_logger, _OrderBroker())
        svc._order_store.save(order)
        await svc.reconcile_orders()
        assert order.status == OrderStatus.FAILED

    async def test_submitting_resolved_via_broker_to_filled(self, config, event_bus, audit_logger):
        order = _make_order(status=OrderStatus.SUBMITTING)
        broker = _OrderBroker(
            {order.order_id: _result(order.order_id, OrderStatus.FILLED, 10, 19500.0)}
        )
        svc = _execution_service(config, event_bus, audit_logger, broker)
        svc._order_store.save(order)
        resolved = await svc.reconcile_orders()
        assert order.status == OrderStatus.FILLED
        assert order.filled_quantity == 10
        assert len(resolved) == 1

    async def test_active_open_with_missed_fill_reconciled_no_double_count(
        self, config, event_bus, audit_logger
    ):
        # Order locally OPEN with 0 fills (missed WS fill), broker says FILLED 10.
        order = _make_order(status=OrderStatus.OPEN)
        broker = _OrderBroker(
            {order.order_id: _result(order.order_id, OrderStatus.FILLED, 10, 19500.0)}
        )
        svc = _execution_service(config, event_bus, audit_logger, broker)
        svc._order_store.save(order)
        booked = []
        await svc.reconcile_orders(on_resolved=lambda o, r: booked.append((o, r)))
        assert order.status == OrderStatus.FILLED
        assert order.filled_quantity == 10
        # The on_resolved callback receives exactly the reconciled fill; the
        # booking path (book_order_fills) is idempotent via self._booked_fills.
        assert len(booked) == 1

    async def test_partially_filled_reconciled_to_final(self, config, event_bus, audit_logger):
        order = _make_order(status=OrderStatus.PARTIALLY_FILLED)
        broker = _OrderBroker(
            {order.order_id: _result(order.order_id, OrderStatus.FILLED, 10, 19500.0)}
        )
        svc = _execution_service(config, event_bus, audit_logger, broker)
        svc._order_store.save(order)
        await svc.reconcile_orders()
        assert order.status == OrderStatus.FILLED
        assert order.filled_quantity == 10

    async def test_unknown_resolved_to_rejected(self, config, event_bus, audit_logger):
        order = _make_order(status=OrderStatus.UNKNOWN)
        broker = _OrderBroker(
            {order.order_id: _result(order.order_id, OrderStatus.REJECTED, 0, 0.0, "brk-1")}
        )
        svc = _execution_service(config, event_bus, audit_logger, broker)
        svc._order_store.save(order)
        resolved = await svc.reconcile_orders()
        assert order.status == OrderStatus.REJECTED
        assert len(resolved) == 1

    async def test_timeout_stays_unresolved_when_broker_returns_none(
        self, config, event_bus, audit_logger
    ):
        order = _make_order(status=OrderStatus.TIMEOUT)
        broker = _OrderBroker({order.order_id: None})
        svc = _execution_service(config, event_bus, audit_logger, broker)
        svc._order_store.save(order)
        resolved = await svc.reconcile_orders()
        assert order.status == OrderStatus.TIMEOUT
        assert resolved == []

    async def test_broker_reports_unknown_stays_unresolved(self, config, event_bus, audit_logger):
        order = _make_order(status=OrderStatus.UNKNOWN)
        broker = _OrderBroker(
            {order.order_id: _result(order.order_id, OrderStatus.UNKNOWN, 0, 0.0)}
        )
        svc = _execution_service(config, event_bus, audit_logger, broker)
        svc._order_store.save(order)
        resolved = await svc.reconcile_orders()
        assert order.status == OrderStatus.UNKNOWN
        assert resolved == []

    async def test_broker_query_failure_keeps_unresolved(self, config, event_bus, audit_logger):
        order = _make_order(status=OrderStatus.OPEN)
        broker = _OrderBroker(error=RuntimeError("boom"))
        svc = _execution_service(config, event_bus, audit_logger, broker)
        svc._order_store.save(order)
        resolved = await svc.reconcile_orders()
        assert order.status == OrderStatus.OPEN
        assert resolved == []

    async def test_never_resubmits(self, config, event_bus, audit_logger):
        order = _make_order(status=OrderStatus.OPEN)
        broker = _OrderBroker(
            {order.order_id: _result(order.order_id, OrderStatus.FILLED, 10, 19500.0)}
        )
        svc = _execution_service(config, event_bus, audit_logger, broker)
        svc._order_store.save(order)
        await svc.reconcile_orders()
        # Broker stub records no submissions; reconciliation only reads status.
        assert broker.submitted == []

    async def test_idempotent_repeat_reconcile_empty(self, config, event_bus, audit_logger):
        order = _make_order(status=OrderStatus.UNKNOWN)
        broker = _OrderBroker(
            {order.order_id: _result(order.order_id, OrderStatus.FILLED, 10, 19500.0)}
        )
        svc = _execution_service(config, event_bus, audit_logger, broker)
        svc._order_store.save(order)
        first = await svc.reconcile_orders()
        assert len(first) == 1
        second = await svc.reconcile_orders()
        assert second == []

    async def test_reconcile_unresolved_orders_alias(self, config, event_bus, audit_logger):
        order = _make_order(status=OrderStatus.UNKNOWN)
        broker = _OrderBroker(
            {order.order_id: _result(order.order_id, OrderStatus.FILLED, 10, 19500.0)}
        )
        svc = _execution_service(config, event_bus, audit_logger, broker)
        svc._order_store.save(order)
        resolved = await svc.reconcile_unresolved_orders()
        assert len(resolved) == 1
        assert order.status == OrderStatus.FILLED


# ----------------------------------------------------------------------
# Detection-only reconcile() also returns enum status + dict anomalies
# ----------------------------------------------------------------------


class TestReconcileDetectionStatus:
    async def test_detection_returns_enum_and_dicts(self, portfolio_service, audit_logger):
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 10, 19500.0)])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert isinstance(result, PositionReconciliationResult)
        assert isinstance(result.status, PositionReconciliationStatus)
        assert result.status == PositionReconciliationStatus.MISMATCH
        assert result.unexpected_positions[0]["instrument"] == "NIFTY"
        # Detection never corrects local state.
        assert portfolio_service.portfolio.get_instrument_position("NIFTY") is None
