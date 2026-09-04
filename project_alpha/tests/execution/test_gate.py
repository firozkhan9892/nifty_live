import pytest

from alpha.common.events import RiskDecision, RiskDecisionEvent, SignalAction
from alpha.execution.broker import BrokerAdapter, BrokerFundsSnapshot
from alpha.execution.gate import PreTradeExecutionGate, PreTradeGateResult
from alpha.execution.models import (
    Order,
    OrderRequest,
    OrderSide,
    OrderStatus,
    OrderType,
)
from alpha.execution.order_store import OrderStore
from alpha.execution.paper_broker import PaperBrokerAdapter
from alpha.execution.reconciliation import (
    NullPositionReconciler,
    PositionReconciliationResult,
)
from alpha.infrastructure.config.models import (
    AlphaConfig,
    ExecutionConfig,
    SystemConfig,
)
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.portfolio.models import Trade, TradeSide
from alpha.portfolio.service import PortfolioService
from alpha.risk.engine import RiskEngine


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
def portfolio_service(event_bus, audit_logger, config):
    return PortfolioService(
        event_bus=event_bus,
        audit_logger=audit_logger,
        config=config,
        run_id="test-run",
        request_id="test-req",
    )


@pytest.fixture
def risk_engine(portfolio_service, config, event_bus, audit_logger):
    return RiskEngine(
        portfolio_service=portfolio_service,
        config=config,
        event_bus=event_bus,
        audit_logger=audit_logger,
        run_id="test-run",
    )


def _decision(
    decision: RiskDecision = RiskDecision.APPROVED,
    quantity: int = 10,
    price: float = 100.0,
    instrument: str = "NIFTY",
    signal_id: str = "sig-001",
) -> RiskDecisionEvent:
    return RiskDecisionEvent(
        signal_id=signal_id,
        decision=decision,
        approved_quantity=quantity,
        reason="All checks passed",
        signal_action=SignalAction.BUY,
        risk_snapshot={
            "instrument": instrument,
            "strategy_id": "trend_v1",
            "current_price": price,
        },
    )


def _order(decision: RiskDecisionEvent) -> Order:
    return Order(
        signal_id=decision.signal_id,
        instrument=decision.risk_snapshot.get("instrument", "NIFTY"),
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        quantity=decision.approved_quantity,
    )


def _request(order: Order) -> OrderRequest:
    return OrderRequest(
        client_order_id=order.order_id,
        instrument=order.instrument,
        side=order.side,
        order_type=order.order_type,
        quantity=order.quantity,
    )


_RECONCILER = NullPositionReconciler().reconcile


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


def _gate(
    broker,
    config,
    portfolio_service=None,
    risk_engine=None,
    market_data_provider=None,
    market_feed=None,
    reconciliation_check=_RECONCILER,
    order_store=None,
) -> PreTradeExecutionGate:
    return PreTradeExecutionGate(
        broker=broker,
        config=config,
        portfolio_service=portfolio_service,
        risk_engine=risk_engine,
        market_data_provider=market_data_provider,
        market_feed=market_feed,
        reconciliation_check=reconciliation_check,
        order_store=order_store or OrderStore(),
        run_id="test-run",
    )


async def _check(gate, decision=None, order=None, request=None):
    decision = decision or _decision()
    order = order or _order(decision)
    request = request or _request(order)
    return await gate.check(decision, order, request)


class _BrokerRaisingHealth:
    async def health_check(self) -> bool:
        raise RuntimeError("health probe down")

    async def submit_order(self, request):
        raise AssertionError("gate must block before broker submit")


class _BrokerWithPendingOrders(PaperBrokerAdapter):
    def has_pending_orders(self) -> bool:
        return True


class _ProviderUnhealthy:
    async def health_check(self) -> bool:
        return False


class _ProviderRaising:
    async def health_check(self) -> bool:
        raise RuntimeError("provider probe down")


class _FeedStale:
    def is_stale(self) -> bool:
        return True


class _FeedRaising:
    """Feed whose health query raises; the gate must fail closed."""

    def is_stale(self) -> bool:
        raise RuntimeError("feed probe down")


class _ProviderNoHealthCheck:
    """Provider without a health_check; gate must treat state as unknown."""


class _RiskEngineRaisingKillSwitch:
    @property
    def kill_switch_active(self):
        raise RuntimeError("kill switch state unavailable")


class _RiskEngineRaisingDailyLoss:
    def daily_loss_limit_exceeded(self):
        raise RuntimeError("daily loss state unavailable")


class _FeedDown:
    def is_stale(self) -> bool:
        return False

    @property
    def state(self):
        class _State:
            provider_health = "down"

        return _State()


class TestPreTradeGateHealthyPath:
    async def test_fully_healthy_paper_path_approves(
        self, broker, config, portfolio_service, risk_engine
    ):
        gate = _gate(
            broker,
            config,
            portfolio_service,
            risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
        )
        result = await _check(gate)
        assert isinstance(result, PreTradeGateResult)
        assert result.approved
        assert result.reasons == []

    async def test_healthy_with_market_data_and_feed_approves(
        self, broker, config, portfolio_service, risk_engine
    ):
        gate = _gate(
            broker,
            config,
            portfolio_service,
            risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
        )
        result = await _check(gate)
        assert result.approved


class TestPreTradeGateRiskDecision:
    async def test_rejected_decision_blocks(self, broker, config):
        gate = _gate(broker, config)
        result = await _check(gate, _decision(decision=RiskDecision.REJECTED))
        assert result.blocked
        assert any("risk decision" in r for r in result.reasons)

    async def test_zero_approved_quantity_blocks(self, broker, config):
        gate = _gate(broker, config)
        decision = _decision(quantity=0)
        result = await _check(gate, decision, order=_order(_decision(quantity=1)))
        assert result.blocked
        assert any("approved quantity" in r for r in result.reasons)


class TestPreTradeGateSafetyState:
    async def test_live_mode_without_enable_blocks(self, broker, config):
        cfg = config.model_copy(
            update={
                "execution": ExecutionConfig(mode="live"),
                "system": SystemConfig(mode="paper"),
            }
        )
        gate = _gate(broker, cfg)
        result = await _check(gate)
        assert result.blocked
        assert any("enable_live_trading" in r for r in result.reasons)

    async def test_production_mode_without_live_blocks(self, broker, config):
        cfg = config.model_copy(
            update={"system": SystemConfig(mode="production")}
        )
        gate = _gate(broker, cfg)
        result = await _check(gate)
        assert result.blocked
        assert any("production mode" in r for r in result.reasons)

    async def test_paper_mode_healthy_passes(
        self, broker, config, portfolio_service, risk_engine
    ):
        gate = _gate(
            broker,
            config,
            portfolio_service,
            risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
        )
        result = await _check(gate)
        assert result.approved


class TestPreTradeGateBrokerHealth:
    async def test_unhealthy_broker_blocks(self, broker, config):
        broker.set_healthy(False)
        gate = _gate(broker, config)
        result = await _check(gate)
        assert result.blocked
        assert any("broker health" in r for r in result.reasons)

    async def test_broker_health_raises_blocks(self, config):
        gate = _gate(_BrokerRaisingHealth(), config)
        result = await _check(gate)
        assert result.blocked
        assert any("broker health unknown" in r for r in result.reasons)


class TestPreTradeGateKillSwitch:
    async def test_kill_switch_active_blocks(self, broker, config, risk_engine):
        risk_engine.activate_kill_switch(reason="Test kill")
        gate = _gate(broker, config, risk_engine=risk_engine)
        result = await _check(gate)
        assert result.blocked
        assert any("kill switch" in r for r in result.reasons)

    async def test_kill_switch_inactive_passes(
        self, broker, config, risk_engine, portfolio_service
    ):
        gate = _gate(
            broker,
            config,
            portfolio_service,
            risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
        )
        result = await _check(gate)
        assert result.approved


class TestPreTradeGateDailyLoss:
    async def test_daily_loss_breached_blocks(self, broker, config, risk_engine):
        risk_engine.record_trade_result(-60000.0)  # 6% loss on 1M capital
        gate = _gate(broker, config, risk_engine=risk_engine)
        result = await _check(gate)
        assert result.blocked
        assert any("daily loss" in r for r in result.reasons)

    async def test_daily_loss_raising_blocks(self, broker, config):
        risk = _RiskEngineRaisingDailyLoss()
        gate = _gate(broker, config, risk_engine=risk)
        result = await _check(gate)
        assert result.blocked
        assert any("daily loss state unknown" in r for r in result.reasons)

    async def test_kill_switch_raising_blocks(self, broker, config):
        risk = _RiskEngineRaisingKillSwitch()
        gate = _gate(broker, config, risk_engine=risk)
        result = await _check(gate)
        assert result.blocked
        assert any("kill switch state unknown" in r for r in result.reasons)


class TestPreTradeGateExposure:
    async def test_projected_exposure_over_limit_blocks(
        self, broker, config, portfolio_service, risk_engine
    ):
        decision = _decision(quantity=6000, price=100.0)  # 600k > 50% of 1M
        gate = _gate(broker, config, portfolio_service, risk_engine)
        result = await _check(gate, decision)
        assert result.blocked
        assert any("exposure" in r for r in result.reasons)

    async def test_current_exposure_over_limit_blocks(
        self, broker, config, portfolio_service, risk_engine
    ):
        for _i, symbol in enumerate(["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY"]):
            portfolio_service.process_trade(
                Trade(instrument=symbol, side=TradeSide.BUY, quantity=1000, price=100.0)
            )
            portfolio_service.mark_to_market(symbol, 200.0)
        decision = _decision(quantity=10, price=100.0, instrument="NEWSYM")
        gate = _gate(broker, config, portfolio_service, risk_engine)
        result = await _check(gate, decision)
        assert result.blocked
        assert any("exposure" in r for r in result.reasons)


class TestPreTradeGatePositionLimit:
    async def test_max_open_positions_blocks_new_instrument(
        self, broker, config, portfolio_service, risk_engine
    ):
        for symbol in ["NIFTY", "BANKNIFTY", "FINNIFTY", "MIDCPNIFTY", "NIFTYIT"]:
            portfolio_service.process_trade(
                Trade(instrument=symbol, side=TradeSide.BUY, quantity=5, price=100.0)
            )
        decision = _decision(quantity=5, price=100.0, instrument="NEWSYM")
        gate = _gate(broker, config, portfolio_service, risk_engine)
        result = await _check(gate, decision)
        assert result.blocked
        assert any("max" in r and "position" in r for r in result.reasons)


class TestPreTradeGateMarketData:
    async def test_unhealthy_provider_blocks(self, broker, config):
        gate = _gate(broker, config, market_data_provider=_ProviderUnhealthy())
        result = await _check(gate)
        assert result.blocked
        assert any("market data provider unhealthy" in r for r in result.reasons)

    async def test_provider_health_raises_blocks(self, broker, config):
        gate = _gate(broker, config, market_data_provider=_ProviderRaising())
        result = await _check(gate)
        assert result.blocked
        assert any("market data provider health unknown" in r for r in result.reasons)

    async def test_stale_feed_blocks(self, broker, config):
        gate = _gate(broker, config, market_feed=_FeedStale())
        result = await _check(gate)
        assert result.blocked
        assert any("feed is stale" in r for r in result.reasons)

    async def test_feed_provider_down_blocks(self, broker, config):
        gate = _gate(broker, config, market_feed=_FeedDown())
        result = await _check(gate)
        assert result.blocked
        assert any("provider is down" in r for r in result.reasons)


class TestPreTradeGateReconciliation:
    async def test_reconciliation_failure_blocks(self, broker, config):
        def _fail():
            return PositionReconciliationResult(reconciled=False, details="position mismatch")

        gate = _gate(broker, config, reconciliation_check=_fail)
        result = await _check(gate)
        assert result.blocked
        assert any("reconciliation failed" in r for r in result.reasons)

    async def test_reconciliation_raises_blocks(self, broker, config):
        def _raise():
            raise RuntimeError("recon probe failed")

        gate = _gate(broker, config, reconciliation_check=_raise)
        result = await _check(gate)
        assert result.blocked
        assert any("reconciliation unknown" in r for r in result.reasons)

    async def test_reconciliation_ok_passes(
        self, broker, config, portfolio_service, risk_engine
    ):
        def _ok():
            return PositionReconciliationResult(reconciled=True)

        gate = _gate(
            broker,
            config,
            portfolio_service,
            risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
            reconciliation_check=_ok,
        )
        result = await _check(gate)
        assert result.approved


class TestPreTradeGatePendingOrders:
    async def test_pending_orders_block(self, config):
        gate = _gate(_BrokerWithPendingOrders(), config)
        result = await _check(gate)
        assert result.blocked
        assert any("pending orders" in r for r in result.reasons)


class _BrokerWithRaisingPendingOrders(PaperBrokerAdapter):
    def has_pending_orders(self):
        raise RuntimeError("pending order probe down")


class TestPreTradeGateExceptionBranches:
    """Fail-closed when any safety probe RAISES (state must be 'unknown', never
    implicitly healthy)."""

    async def test_pending_orders_raising_blocks(self, config):
        gate = _gate(_BrokerWithRaisingPendingOrders(), config)
        result = await _check(gate)
        assert result.blocked
        assert any("pending order state unknown" in r for r in result.reasons)

    async def test_feed_health_raising_blocks(self, broker, config):
        gate = _gate(broker, config, market_feed=_FeedRaising())
        result = await _check(gate)
        assert result.blocked
        assert any("feed health unknown" in r for r in result.reasons)

    async def test_provider_without_health_check_blocks(self, broker, config):
        gate = _gate(broker, config, market_data_provider=_ProviderNoHealthCheck())
        result = await _check(gate)
        assert result.blocked
        assert any("no health check" in r for r in result.reasons)


class TestPreTradeGateProductionLive:
    async def test_production_live_enabled_approves(
        self, broker, config, portfolio_service, risk_engine
    ):
        cfg = config.model_copy(
            update={
                "execution": ExecutionConfig(mode="live"),
                "system": SystemConfig(mode="production"),
                "angel_one": config.angel_one.model_copy(
                    update={"enable_live_trading": True}
                ),
            }
        )
        gate = _gate(
            broker,
            cfg,
            portfolio_service,
            risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
        )
        result = await _check(gate)
        assert result.approved
        assert result.reasons == []


class TestPreTradeGateFunds:
    async def test_insufficient_funds_blocks(
        self, broker, config, portfolio_service, risk_engine
    ):
        decision = _decision(quantity=20000, price=100.0)  # 2M > 1M cash
        gate = _gate(broker, config, portfolio_service, risk_engine)
        result = await _check(gate, decision)
        assert result.blocked
        assert any("insufficient funds" in r for r in result.reasons)

    async def test_buy_without_price_blocks_funds_unknown(
        self, broker, config, portfolio_service, risk_engine
    ):
        decision = RiskDecisionEvent(
            signal_id="sig-002",
            decision=RiskDecision.APPROVED,
            approved_quantity=10,
            reason="ok",
            signal_action=SignalAction.BUY,
            risk_snapshot={"instrument": "NIFTY"},
        )
        gate = _gate(broker, config, portfolio_service, risk_engine)
        result = await _check(gate, decision)
        assert result.blocked
        assert any("cannot verify margin/funds" in r for r in result.reasons)

    async def test_sell_does_not_require_funds(
        self, broker, config, portfolio_service, risk_engine
    ):
        decision = RiskDecisionEvent(
            signal_id="sig-003",
            decision=RiskDecision.APPROVED,
            approved_quantity=10,
            reason="ok",
            signal_action=SignalAction.SELL,
            risk_snapshot={"instrument": "NIFTY"},
        )
        order = Order(
            signal_id=decision.signal_id,
            instrument="NIFTY",
            side=OrderSide.SELL,
            order_type=OrderType.MARKET,
            quantity=10,
        )
        gate = _gate(
            broker,
            config,
            portfolio_service,
            risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
        )
        result = await _check(gate, decision, order)
        assert result.approved

    async def test_funds_preferred_from_broker_when_available(
        self, broker, config, portfolio_service, risk_engine
    ):
        # broker (PaperBroker) reports cash; a small buy must be approved using
        # the broker's funds view.
        decision = _decision(quantity=10, price=100.0)  # 1000 <= 1M paper cash
        gate = _gate(
            broker,
            config,
            portfolio_service,
            risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
        )
        result = await _check(gate, decision)
        assert result.approved

    async def test_broker_funds_take_precedence_over_portfolio(
        self, config, portfolio_service, risk_engine
    ):
        # Broker reports only 1000 cash while portfolio reports 1M; the gate
        # must use the broker's (smaller) view and block the oversized buy.
        broker = _CashLimitedBroker(cash=1000.0)
        decision = _decision(quantity=20, price=100.0)  # 2000 > broker 1000
        gate = _gate(
            broker,
            config,
            portfolio_service,
            risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
        )
        result = await _check(gate, decision)
        assert result.blocked
        assert any("insufficient funds" in r for r in result.reasons)

    async def test_funds_fail_closed_when_no_source_available(self, config, risk_engine):
        # Broker cannot report funds (None) and no portfolio service: must block.
        broker = _NoFundsBroker()
        decision = _decision(quantity=10, price=100.0)
        gate = _gate(
            broker,
            config,
            None,
            risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
        )
        result = await _check(gate, decision)
        assert result.blocked
        assert any("cannot verify margin/funds" in r for r in result.reasons)


class _NoFundsBroker(BrokerAdapter):
    """Broker that cannot report funds (fail-closed) but is otherwise healthy."""

    async def submit_order(self, request):
        from alpha.execution.models import OrderResult, OrderStatus

        return OrderResult(client_order_id=request.client_order_id, status=OrderStatus.FILLED)

    async def cancel_order(self, client_order_id: str) -> bool:
        return True

    async def get_order_status(self, client_order_id: str):
        return None

    async def health_check(self) -> bool:
        return True

    async def get_positions(self):
        return []

    async def get_funds(self):
        return None


class _CashLimitedBroker(PaperBrokerAdapter):
    """Paper broker stub that advertises a fixed, limited cash balance."""

    def __init__(self, cash: float) -> None:
        super().__init__(market_price=100.0)
        self._stub_cash = cash

    async def get_funds(self):
        return BrokerFundsSnapshot(cash=self._stub_cash, margin_available=self._stub_cash)


class TestPreTradeGateRequiredSafetyState:
    async def test_missing_portfolio_blocks(self, broker, config, risk_engine):
        gate = _gate(
            broker,
            config,
            None,
            risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
        )
        result = await _check(gate)
        assert result.blocked
        assert any("portfolio safety state" in r for r in result.reasons)

    async def test_missing_risk_engine_blocks(self, broker, config, portfolio_service):
        gate = _gate(
            broker,
            config,
            portfolio_service,
            None,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
        )
        result = await _check(gate)
        assert result.blocked
        assert any("risk safety state" in r for r in result.reasons)

    async def test_missing_reconciliation_blocks(
        self, broker, config, portfolio_service, risk_engine
    ):
        gate = _gate(
            broker,
            config,
            portfolio_service,
            risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
            reconciliation_check=None,
        )
        result = await _check(gate)
        assert result.blocked
        assert any("position reconciliation unavailable" in r for r in result.reasons)

    async def test_missing_market_data_blocks(
        self, broker, config, portfolio_service, risk_engine
    ):
        gate = _gate(broker, config, portfolio_service, risk_engine)
        result = await _check(gate)
        assert result.blocked
        assert any("market data safety state" in r for r in result.reasons)

    async def test_missing_order_store_blocks(
        self, broker, config, portfolio_service, risk_engine
    ):
        gate = PreTradeExecutionGate(
            broker=broker,
            config=config,
            portfolio_service=portfolio_service,
            risk_engine=risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
            reconciliation_check=_RECONCILER,
            order_store=None,
            run_id="test-run",
        )
        result = await _check(gate)
        assert result.blocked
        assert any("order store unavailable" in r for r in result.reasons)

    async def test_empty_risk_snapshot_blocks(
        self, broker, config, portfolio_service, risk_engine
    ):
        decision = RiskDecisionEvent(
            signal_id="sig-empty",
            decision=RiskDecision.APPROVED,
            approved_quantity=10,
            reason="ok",
            signal_action=SignalAction.BUY,
        )
        gate = _gate(
            broker,
            config,
            portfolio_service,
            risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
        )
        result = await _check(gate, decision)
        assert result.blocked
        assert any("risk snapshot unavailable" in r for r in result.reasons)


class TestPreTradeGateOrderValidity:
    def _gate(self, broker, config, portfolio_service, risk_engine):
        return _gate(
            broker,
            config,
            portfolio_service,
            risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
        )

    async def test_order_quantity_exceeds_approved_blocks(
        self, broker, config, portfolio_service, risk_engine
    ):
        gate = self._gate(broker, config, portfolio_service, risk_engine)
        decision = _decision(quantity=5)
        order = _order(_decision(quantity=10))
        result = await _check(gate, decision, order, _request(order))
        assert result.blocked
        assert any("exceeds risk-approved" in r for r in result.reasons)

    async def test_order_request_quantity_mismatch_blocks(
        self, broker, config, portfolio_service, risk_engine
    ):
        gate = self._gate(broker, config, portfolio_service, risk_engine)
        decision = _decision(quantity=10)
        order = _order(decision)
        request = OrderRequest(
            client_order_id=order.order_id,
            instrument=order.instrument,
            side=order.side,
            order_type=order.order_type,
            quantity=9,
        )
        result = await _check(gate, decision, order, request)
        assert result.blocked
        assert any("quantity mismatch" in r for r in result.reasons)

    async def test_invalid_order_request_blocks(
        self, broker, config, portfolio_service, risk_engine
    ):
        gate = self._gate(broker, config, portfolio_service, risk_engine)
        decision = _decision(quantity=10)
        order = _order(decision)
        request = OrderRequest(
            client_order_id=order.order_id,
            instrument=order.instrument,
            side=order.side,
            order_type=OrderType.LIMIT,
            quantity=10,
            price=0,
        )
        result = await _check(gate, decision, order, request)
        assert result.blocked
        assert any("order request invalid" in r for r in result.reasons)

    async def test_order_instrument_differs_from_decision_blocks(
        self, broker, config, portfolio_service, risk_engine
    ):
        gate = self._gate(broker, config, portfolio_service, risk_engine)
        decision = _decision()
        order = Order(
            signal_id=decision.signal_id,
            instrument="BANKNIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
        )
        result = await _check(gate, decision, order, _request(order))
        assert result.blocked
        assert any("differs from risk decision" in r for r in result.reasons)


class TestPreTradeGateLocalOrderSafety:
    def _gate(self, broker, config, portfolio_service, risk_engine, order_store=None):
        return _gate(
            broker,
            config,
            portfolio_service,
            risk_engine,
            market_data_provider=_HealthyProvider(),
            market_feed=_HealthyFeed(),
            order_store=order_store,
        )

    async def test_unresolved_order_blocks(
        self, broker, config, portfolio_service, risk_engine
    ):
        other = Order(
            signal_id="sig-old",
            instrument="BANKNIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=5,
        )
        other.mark_unknown(reason="broker outcome undetermined")
        store = OrderStore()
        store.save(other)
        gate = self._gate(broker, config, portfolio_service, risk_engine, store)
        result = await _check(gate)
        assert result.blocked
        assert any("unresolved order" in r for r in result.reasons)

    async def test_duplicate_signal_in_flight_blocks(
        self, broker, config, portfolio_service, risk_engine
    ):
        decision = _decision(signal_id="sig-dup")
        in_flight = Order(
            signal_id="sig-dup",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
        )
        in_flight.transition(OrderStatus.SUBMITTED)
        store = OrderStore()
        store.save(in_flight)
        gate = self._gate(broker, config, portfolio_service, risk_engine, store)
        result = await _check(gate, decision)
        assert result.blocked
        assert any("duplicate order for signal" in r for r in result.reasons)

    async def test_duplicate_intent_in_flight_blocks(
        self, broker, config, portfolio_service, risk_engine
    ):
        decision = _decision(signal_id="sig-new")
        in_flight = Order(
            signal_id="sig-old",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
            intent_key="trend_v1|NIFTY|BUY|MARKET",
        )
        in_flight.transition(OrderStatus.SUBMITTED)
        store = OrderStore()
        store.save(in_flight)
        gate = self._gate(broker, config, portfolio_service, risk_engine, store)
        order = _order(decision)
        order.intent_key = "trend_v1|NIFTY|BUY|MARKET"
        result = await _check(gate, decision, order, _request(order))
        assert result.blocked
        assert any("duplicate intent" in r for r in result.reasons)

    async def test_conflicting_instrument_order_blocks(
        self, broker, config, portfolio_service, risk_engine
    ):
        decision = _decision(signal_id="sig-new")
        in_flight = Order(
            signal_id="sig-old",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
        )
        in_flight.transition(OrderStatus.SUBMITTED)
        store = OrderStore()
        store.save(in_flight)
        gate = self._gate(broker, config, portfolio_service, risk_engine, store)
        result = await _check(gate, decision)
        assert result.blocked
        assert any("in-flight/unresolved order" in r for r in result.reasons)

    async def test_completed_intent_does_not_block_new_signal(
        self, broker, config, portfolio_service, risk_engine
    ):
        decision = _decision(signal_id="sig-new")
        done = Order(
            signal_id="sig-old",
            instrument="NIFTY",
            side=OrderSide.BUY,
            order_type=OrderType.MARKET,
            quantity=10,
            intent_key="trend_v1|NIFTY|BUY|MARKET",
        )
        done.reject(reason="broker rejected")
        store = OrderStore()
        store.save(done)
        gate = self._gate(broker, config, portfolio_service, risk_engine, store)
        order = _order(decision)
        order.intent_key = "trend_v1|NIFTY|BUY|MARKET"
        result = await _check(gate, decision, order, _request(order))
        assert result.approved
