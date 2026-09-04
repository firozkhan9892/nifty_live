"""P0-5 tests: broker-vs-local position reconciliation.

Covers the fail-closed comparison model: exact match, broker-only, local-only,
quantity/side/avg-price mismatch, avg-price tolerance, unavailable and malformed
broker feeds, incomplete reconciliation, no silent overwrite of mismatched
state, audit events, gate blocking, restart recovery, and the paper broker's
position feed (including an end-to-end fill cycle).
"""

from __future__ import annotations

import pytest

from alpha.common.events import RiskDecision, RiskDecisionEvent, SignalAction
from alpha.execution.gate import PreTradeExecutionGate
from alpha.execution.order_store import OrderStore
from alpha.execution.paper_broker import PaperBrokerAdapter
from alpha.execution.reconciliation import (
    BrokerPositionReconciler,
    BrokerPositionSnapshot,
    NullPositionReconciler,
    PositionReconciliationResult,
)
from alpha.execution.service import ExecutionService
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.portfolio.models import Trade, TradeSide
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
def portfolio_service(event_bus, audit_logger, config):
    return PortfolioService(
        event_bus=event_bus,
        audit_logger=audit_logger,
        config=config,
        run_id="test-run",
        request_id="test-req",
    )


def _add_local_position(portfolio_service, instrument, side, quantity, price):
    """Seed the local portfolio with a single-trade position."""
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


def _decision(
    signal_id="sig-001",
    quantity=10,
    price=19500.0,
    instrument="NIFTY",
    action: SignalAction = SignalAction.BUY,
) -> RiskDecisionEvent:
    return RiskDecisionEvent(
        signal_id=signal_id,
        decision=RiskDecision.APPROVED,
        approved_quantity=quantity,
        reason="All checks passed",
        signal_action=action,
        risk_snapshot={
            "instrument": instrument,
            "strategy_id": "trend_v1",
            "current_price": price,
        },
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


class TestBrokerPositionReconciler:
    async def test_exact_match_reconciled(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 10, 19500.0)])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert result.reconciled
        assert result.discrepancies == []
        assert result.resolution_status == "ok"
        assert "NIFTY" in result.instruments_checked

    async def test_empty_both_reconciled(self, portfolio_service, audit_logger):
        broker = _FeedBroker(positions=[])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert result.reconciled
        assert result.instruments_checked == []

    async def test_broker_only_position_blocks(self, portfolio_service, audit_logger):
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 10, 19500.0)])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        assert result.resolution_status == "unresolved"
        assert any("broker-only" in d for d in result.discrepancies)

    async def test_local_only_position_blocks(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=[])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        assert any("local-only" in d for d in result.discrepancies)

    async def test_quantity_mismatch_blocks(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 12, 19500.0)])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        assert any("quantity mismatch" in d for d in result.discrepancies)

    async def test_side_mismatch_blocks(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.SELL, 10, 19500.0)])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        assert any("side mismatch" in d for d in result.discrepancies)

    async def test_avg_price_mismatch_blocks(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 10, 19501.0)])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        assert any("avg-price mismatch" in d for d in result.discrepancies)

    async def test_avg_price_within_tolerance_passes(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 10, 19500.01)])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert result.reconciled

    async def test_broker_feed_unavailable_none_blocks(self, portfolio_service, audit_logger):
        broker = _FeedBroker(positions=None)
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        assert result.resolution_status == "feed_unavailable"

    async def test_broker_feed_raises_blocks(self, portfolio_service, audit_logger):
        broker = _FeedBroker(error=RuntimeError("connection refused"))
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        assert result.resolution_status == "feed_unavailable"

    async def test_malformed_feed_not_list_blocks(self, portfolio_service, audit_logger):
        broker = _FeedBroker(positions={"NIFTY": "nope"})
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        assert result.resolution_status == "malformed"

    async def test_malformed_feed_wrong_entry_type_blocks(self, portfolio_service, audit_logger):
        broker = _FeedBroker(positions=["not-a-snapshot"])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        assert result.resolution_status == "malformed"

    async def test_malformed_feed_negative_quantity_blocks(self, portfolio_service, audit_logger):
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, -5, 19500.0)])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        assert result.resolution_status == "malformed"

    async def test_malformed_feed_duplicate_instrument_blocks(
        self, portfolio_service, audit_logger
    ):
        positions = [
            _snapshot("NIFTY", TradeSide.BUY, 10, 19500.0),
            _snapshot("NIFTY", TradeSide.SELL, 5, 19500.0),
        ]
        broker = _FeedBroker(positions=positions)
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        assert result.resolution_status == "malformed"

    async def test_malformed_feed_empty_instrument_blocks(
        self, portfolio_service, audit_logger
    ):
        broker = _FeedBroker(
            positions=[BrokerPositionSnapshot(instrument="", side=TradeSide.BUY, quantity=10, avg_entry_price=19500.0)]
        )
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        assert result.resolution_status == "malformed"

    async def test_malformed_feed_zero_quantity_blocks(
        self, portfolio_service, audit_logger
    ):
        broker = _FeedBroker(
            positions=[BrokerPositionSnapshot(instrument="NIFTY", side=TradeSide.BUY, quantity=0, avg_entry_price=19500.0)]
        )
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        assert result.resolution_status == "malformed"

    async def test_malformed_feed_negative_price_blocks(
        self, portfolio_service, audit_logger
    ):
        broker = _FeedBroker(
            positions=[BrokerPositionSnapshot(instrument="NIFTY", side=TradeSide.BUY, quantity=10, avg_entry_price=-100.0)]
        )
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        assert result.resolution_status == "malformed"

    async def test_malformed_feed_invalid_side_blocks(
        self, portfolio_service, audit_logger
    ):
        broker = _FeedBroker(
            positions=[BrokerPositionSnapshot(instrument="NIFTY", side="LONG", quantity=10, avg_entry_price=19500.0)]
        )
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        assert result.resolution_status == "malformed"

    async def test_missing_portfolio_is_incomplete_and_blocks(self, audit_logger):
        result = await _reconciler(_FeedBroker(positions=[]), None, audit_logger).reconcile()
        assert not result.reconciled
        assert result.resolution_status == "incomplete"

    async def test_mismatch_never_overwrites_local_state(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 40, 21000.0)])
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert not result.reconciled
        position = portfolio_service.portfolio.get_instrument_position("NIFTY")
        assert position is not None
        assert position.quantity == 10
        assert position.avg_entry_price == 19500.0
        assert len(portfolio_service.portfolio.positions) == 1

    async def test_multiple_instruments_reported(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        _add_local_position(portfolio_service, "BANKNIFTY", TradeSide.SELL, 5, 48000.0)
        broker = _FeedBroker(
            positions=[
                _snapshot("NIFTY", TradeSide.BUY, 10, 19500.0),
                _snapshot("BANKNIFTY", TradeSide.SELL, 5, 48000.0),
            ]
        )
        result = await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        assert result.reconciled
        assert set(result.instruments_checked) == {"BANKNIFTY", "NIFTY"}


class TestReconciliationAudit:
    async def test_success_audits_detailed_event(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 10, 19500.0)])
        await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        entries = _recon_entries(audit_logger, "position_reconciliation")
        assert len(entries) == 1
        entry = entries[0]
        assert entry["status"] == "ok"
        assert entry["resolution_status"] == "ok"
        assert entry["instruments_checked"] == ["NIFTY"]
        assert entry["discrepancies"] == []
        assert "timestamp" in entry

    async def test_failure_audits_discrepancies(self, portfolio_service, audit_logger):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 12, 19500.0)])
        await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        entries = _recon_entries(audit_logger, "position_reconciliation")
        assert len(entries) == 1
        entry = entries[0]
        assert entry["status"] == "failed"
        assert entry["resolution_status"] == "unresolved"
        assert any("quantity mismatch" in d for d in entry["discrepancies"])

    async def test_feed_unavailable_audits_resolution(self, portfolio_service, audit_logger):
        broker = _FeedBroker(error=RuntimeError("down"))
        await _reconciler(broker, portfolio_service, audit_logger).reconcile()
        entries = _recon_entries(audit_logger, "position_reconciliation")
        assert len(entries) == 1
        assert entries[0]["status"] == "failed"
        assert entries[0]["resolution_status"] == "feed_unavailable"


class _FeedPaperBroker(PaperBrokerAdapter):
    """Paper broker whose position feed returns a fixed view."""

    def __init__(self, positions, market_price=19500.0):
        super().__init__(market_price=market_price)
        self._feed = positions

    async def get_positions(self):
        return self._feed


def _execution_stack(config, event_bus, audit_logger, portfolio_service, broker):
    risk_engine = RiskEngine(
        portfolio_service=portfolio_service,
        config=config,
        event_bus=event_bus,
        audit_logger=audit_logger,
        run_id="test-run",
    )
    reconciler = BrokerPositionReconciler(
        broker=broker,
        portfolio_service=portfolio_service,
        audit_logger=audit_logger,
        run_id="test-run",
        request_id="test-req",
    )
    order_store = OrderStore()
    gate = PreTradeExecutionGate(
        broker=broker,
        config=config,
        portfolio_service=portfolio_service,
        risk_engine=risk_engine,
        market_data_provider=_HealthyProvider(),
        market_feed=_HealthyFeed(),
        reconciliation_check=reconciler.reconcile,
        order_store=order_store,
        run_id="test-run",
    )
    service = ExecutionService(
        broker=broker,
        event_bus=event_bus,
        audit_logger=audit_logger,
        config=config,
        gate=gate,
        order_store=order_store,
        run_id="test-run",
        request_id="test-req",
    )
    return service


class TestGateIntegration:
    async def test_mismatch_blocks_order_via_execution_service(
        self, config, event_bus, audit_logger, portfolio_service
    ):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedPaperBroker(positions=[])
        service = _execution_stack(config, event_bus, audit_logger, portfolio_service, broker)
        event = await service.execute(_decision())
        assert event is None
        blocked = _recon_entries(audit_logger, "pre_trade_gate_blocked")
        assert len(blocked) == 1
        assert any("reconciliation failed" in e["reason"] for e in blocked)

    async def test_match_allows_order_via_execution_service(
        self, config, event_bus, audit_logger, portfolio_service
    ):
        _add_local_position(portfolio_service, "NIFTY", TradeSide.BUY, 10, 19500.0)
        broker = _FeedPaperBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 10, 19500.0)])
        service = _execution_stack(config, event_bus, audit_logger, portfolio_service, broker)
        event = await service.execute(_decision(signal_id="sig-002"))
        assert event is not None

    async def test_restart_with_broker_positions_blocks_new_orders(
        self, config, event_bus, audit_logger, portfolio_service
    ):
        broker = _FeedPaperBroker(positions=[_snapshot("NIFTY", TradeSide.BUY, 10, 19500.0)])
        service = _execution_stack(config, event_bus, audit_logger, portfolio_service, broker)
        event = await service.execute(_decision(signal_id="sig-restart"))
        assert event is None
        blocked = _recon_entries(audit_logger, "pre_trade_gate_blocked")
        assert len(blocked) == 1
        assert any("reconciliation failed" in e["reason"] for e in blocked)

    async def test_restart_with_empty_broker_allows_fresh_orders(
        self, config, event_bus, audit_logger, portfolio_service
    ):
        broker = _FeedPaperBroker(positions=[])
        service = _execution_stack(config, event_bus, audit_logger, portfolio_service, broker)
        event = await service.execute(_decision(signal_id="sig-fresh"))
        assert event is not None


class TestPaperBrokerPositions:
    async def test_no_positions_initial(self):
        broker = PaperBrokerAdapter()
        assert await broker.get_positions() == []

    async def test_buy_fill_reports_long_position(self):
        from alpha.execution.models import OrderRequest, OrderSide, OrderType

        broker = PaperBrokerAdapter(market_price=19500.0)
        await broker.submit_order(
            OrderRequest(
                client_order_id="ord-1",
                instrument="NIFTY",
                side=OrderSide.BUY,
                order_type=OrderType.MARKET,
                quantity=10,
            )
        )
        positions = await broker.get_positions()
        assert len(positions) == 1
        assert positions[0].instrument == "NIFTY"
        assert positions[0].side == TradeSide.BUY
        assert positions[0].quantity == 10
        assert positions[0].avg_entry_price == 19500.0

    async def test_buy_then_sell_nets_position_to_empty(self):
        from alpha.execution.models import OrderRequest, OrderSide, OrderType

        broker = PaperBrokerAdapter(market_price=19500.0)
        for oid, side in [("ord-1", OrderSide.BUY), ("ord-2", OrderSide.SELL)]:
            await broker.submit_order(
                OrderRequest(
                    client_order_id=oid,
                    instrument="NIFTY",
                    side=side,
                    order_type=OrderType.MARKET,
                    quantity=10,
                )
            )
        assert await broker.get_positions() == []


class TestPaperEndToEnd:
    async def test_buy_sell_cycle_reconciles(
        self, config, event_bus, audit_logger, portfolio_service
    ):
        broker = PaperBrokerAdapter(market_price=19500.0)
        service = _execution_stack(config, event_bus, audit_logger, portfolio_service, broker)
        reconciler = BrokerPositionReconciler(
            broker=broker,
            portfolio_service=portfolio_service,
            audit_logger=audit_logger,
            run_id="test-run",
            request_id="test-req",
        )

        buy_event = await service.execute(
            _decision(signal_id="sig-buy", action=SignalAction.BUY)
        )
        assert buy_event is not None
        assert buy_event.filled_quantity == 10
        portfolio_service.process_trade(
            Trade(
                instrument="NIFTY",
                side=TradeSide.BUY,
                quantity=10,
                price=buy_event.avg_price,
                strategy_id="trend_v1",
            )
        )
        result = await reconciler.reconcile()
        assert result.reconciled, result.discrepancies

        sell_event = await service.execute(
            _decision(signal_id="sig-sell", action=SignalAction.SELL)
        )
        assert sell_event is not None
        portfolio_service.process_trade(
            Trade(
                instrument="NIFTY",
                side=TradeSide.SELL,
                quantity=10,
                price=sell_event.avg_price,
                strategy_id="trend_v1",
            )
        )
        result = await reconciler.reconcile()
        assert result.reconciled, result.discrepancies
        assert result.instruments_checked == []


class TestReconcilerInterfaces:
    async def test_null_reconciler_is_async_and_passes(self):
        result = await NullPositionReconciler().reconcile()
        assert isinstance(result, PositionReconciliationResult)
        assert result.reconciled

    async def test_gate_awaits_async_reconciliation_check(
        self, config, event_bus, audit_logger, portfolio_service
    ):
        from alpha.execution.models import Order, OrderRequest, OrderSide, OrderType

        async def _async_ok():
            return PositionReconciliationResult(reconciled=True)

        risk_engine = RiskEngine(
            portfolio_service=portfolio_service,
            config=config,
            event_bus=event_bus,
            audit_logger=audit_logger,
            run_id="test-run",
        )
        gate = PreTradeExecutionGate(
            broker=PaperBrokerAdapter(),
            config=config,
            portfolio_service=portfolio_service,
            risk_engine=risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
            reconciliation_check=_async_ok,
            order_store=OrderStore(),
        )
        decision = _decision()
        order = Order(
            signal_id=decision.signal_id,
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
        )
        request = OrderRequest(
            client_order_id=order.order_id,
            instrument=order.instrument,
            side=order.side,
            order_type=order.order_type,
            quantity=order.quantity,
        )
        result = await gate.check(decision, order, request)
        assert result.approved

    async def test_gate_still_accepts_sync_reconciliation_check(self, config):
        from alpha.execution.models import Order, OrderRequest, OrderSide, OrderType

        def _sync_fail():
            return PositionReconciliationResult(reconciled=False, details="stale")

        gate = PreTradeExecutionGate(
            broker=PaperBrokerAdapter(),
            config=config,
            reconciliation_check=_sync_fail,
        )
        decision = _decision()
        order = Order(
            signal_id=decision.signal_id,
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
        )
        request = OrderRequest(
            client_order_id=order.order_id,
            instrument=order.instrument,
            side=order.side,
            order_type=order.order_type,
            quantity=order.quantity,
        )
        result = await gate.check(decision, order, request)
        assert result.blocked
        assert any("reconciliation failed" in r for r in result.reasons)
