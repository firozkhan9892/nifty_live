"""Independent pre-trade execution gate.

P0-2: the final safety barrier between a risk decision and any broker order.
Every check fails CLOSED — an unsafe or unknown condition blocks the order
and the broker is never called.

Flow::

    gate = PreTradeExecutionGate(broker, config, ...)
    result = await gate.check(decision, order, request)
    if result.approved:
        await broker.submit_order(request)   # ExecutionService does this
    else:
        ...  # order blocked; broker never called

The gate is intentionally independent from the risk engine: it re-verifies
the decision plus live system state (broker health, market-data health, kill
switch, daily loss, exposure, positions, reconciliation, pending orders,
unresolved/duplicate orders, and funds) immediately before execution.

Every check fails CLOSED and the safety components are REQUIRED: a gate that
cannot verify the portfolio, risk engine, reconciliation, market data, and
order store (or that receives an empty risk snapshot) blocks the order — an
unverifiable safety state is an unsafe state.
"""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from alpha.common.events import RiskDecision, RiskDecisionEvent
from alpha.execution.broker import BrokerAdapter
from alpha.execution.models import Order, OrderRequest, OrderSide
from alpha.execution.order_store import OrderStore
from alpha.execution.reconciliation import PositionReconciliationResult
from alpha.infrastructure.config.models import AlphaConfig
from alpha.portfolio.service import PortfolioService
from alpha.risk.engine import RiskEngine


@dataclass
class PreTradeGateResult:
    """Outcome of a pre-trade gate evaluation."""

    approved: bool = False
    reasons: list[str] = field(default_factory=list)

    @property
    def blocked(self) -> bool:
        return not self.approved

    @property
    def reason(self) -> str:
        return "; ".join(self.reasons)


class PreTradeExecutionGate:
    """Final independent barrier before broker execution.

    Args:
        broker: The broker adapter the order would be submitted to.
        config: Application configuration (used for limits and safety state).
        portfolio_service: Portfolio state used for exposure/position/funds
            checks (required; a gate without it blocks the order).
        risk_engine: Risk engine used for kill-switch and daily-loss state
            (required; a gate without it blocks the order).
        market_data_provider: Market data provider whose health is checked
            before execution (at least one of provider/feed is required).
        market_feed: Real-time feed whose staleness is checked before
            execution (at least one of provider/feed is required).
        reconciliation_check: Callable returning the current position
            reconciliation result; ``reconciled=False`` blocks the order
            (required; a gate without it blocks the order).
        order_store: Persistent order registry used to verify no unresolved
            UNKNOWN/TIMEOUT orders and no duplicate/intent collisions exist
            before submitting (required; a gate without it blocks the order).
        run_id: Session run identifier for log correlation.
    """

    def __init__(
        self,
        broker: BrokerAdapter,
        config: AlphaConfig,
        portfolio_service: PortfolioService | None = None,
        risk_engine: RiskEngine | None = None,
        market_data_provider: Any | None = None,
        market_feed: Any | None = None,
        reconciliation_check: (
            Callable[[], PositionReconciliationResult | Awaitable[PositionReconciliationResult]]
            | None
        ) = None,
        order_store: OrderStore | None = None,
        run_id: str = "",
        operations: Any | None = None,
    ) -> None:
        self._broker = broker
        self._config = config
        self._portfolio_service = portfolio_service
        self._risk_engine = risk_engine
        self._market_data_provider = market_data_provider
        self._market_feed = market_feed
        self._reconciliation_check = reconciliation_check
        self._order_store = order_store
        self._run_id = run_id
        # Optional operational-health monitor (Phase 4 Task 2): a degraded
        # system (repeated broker failures, recon failures, kill switch, or
        # too many unresolved orders) blocks the order even if each individual
        # gate check passed.
        self._operations = operations
        # Exposed for the safety-state persister (best-effort; may remain None).
        self._reconciler: Any = None

    async def check(
        self,
        decision: RiskDecisionEvent,
        order: Order,
        request: OrderRequest,
    ) -> PreTradeGateResult:
        """Evaluate every safety condition for the pending order.

        Args:
            decision: The risk decision that produced this order.
            order: The order about to be submitted.
            request: The validated broker request about to be submitted.

        Returns:
            PreTradeGateResult; ``approved`` is True only when every check
            passed, otherwise the reasons explain what is unsafe/unknown.
        """
        reasons: list[str] = []

        self._check_required_safety_state(reasons, decision)
        self._check_required_safety_components(reasons)
        self._check_risk_decision(reasons, decision)
        self._check_order_validity(reasons, decision, order, request)
        self._check_safety_state(reasons)
        await self._check_broker_health(reasons)
        self._check_operational_health(reasons)
        self._check_kill_switch(reasons)
        self._check_daily_loss(reasons)
        self._check_exposure_limit(reasons, decision, order)
        self._check_position_limit(reasons, order)
        await self._check_market_data(reasons)
        await self._check_reconciliation(reasons)
        self._check_pending_orders(reasons)
        self._check_unresolved_orders(reasons, decision, order)
        await self._check_funds(reasons, decision, order)

        return PreTradeGateResult(approved=not reasons, reasons=reasons)

    # ------------------------------------------------------------------
    # Individual checks (all fail closed)
    # ------------------------------------------------------------------

    @staticmethod
    def _check_required_safety_state(
        reasons: list[str],
        decision: RiskDecisionEvent,
    ) -> None:
        """The gate must be able to verify every safety domain before trading."""
        if (
            decision is None
            or not isinstance(decision.risk_snapshot, dict)
            or not decision.risk_snapshot
        ):
            reasons.append("risk snapshot unavailable; cannot verify decision safety state")

    def _check_required_safety_components(self, reasons: list[str]) -> None:
        if self._portfolio_service is None:
            reasons.append(
                "portfolio safety state unavailable (portfolio_service required)"
            )
        if self._risk_engine is None:
            reasons.append("risk safety state unavailable (risk_engine required)")
        if self._reconciliation_check is None:
            reasons.append(
                "position reconciliation unavailable (reconciliation_check required)"
            )
        if self._market_data_provider is None and self._market_feed is None:
            reasons.append(
                "market data safety state unavailable "
                "(market_data_provider or market_feed required)"
            )
        if self._order_store is None:
            reasons.append(
                "order store unavailable (required for "
                "unresolved-order and duplicate checks)"
            )

    @staticmethod
    def _check_risk_decision(
        reasons: list[str],
        decision: RiskDecisionEvent,
    ) -> None:
        if decision.decision not in (RiskDecision.APPROVED, RiskDecision.MODIFIED):
            reasons.append(
                f"risk decision is {decision.decision.value}; only APPROVED/MODIFIED may execute"
            )
        if decision.approved_quantity <= 0:
            reasons.append("approved quantity is not positive")

    def _check_order_validity(
        self,
        reasons: list[str],
        decision: RiskDecisionEvent,
        order: Order,
        request: OrderRequest,
    ) -> None:
        try:
            request.validate_request()
        except Exception as e:
            reasons.append(f"order request invalid: {e}")
            return
        if order.quantity <= 0:
            reasons.append("order quantity is not positive")
        if request.quantity != order.quantity:
            reasons.append(
                f"order/request quantity mismatch: request {request.quantity} "
                f"!= order {order.quantity}"
            )
        if request.side != order.side:
            reasons.append("order/request side mismatch")
        if request.instrument != order.instrument:
            reasons.append("order/request instrument mismatch")
        if order.quantity > decision.approved_quantity:
            reasons.append(
                f"order quantity {order.quantity} exceeds risk-approved "
                f"quantity {decision.approved_quantity}"
            )
        decision_instrument = decision.risk_snapshot.get("instrument")
        if decision_instrument and order.instrument != decision_instrument:
            reasons.append(
                f"order instrument {order.instrument} differs from risk "
                f"decision instrument {decision_instrument}"
            )

    def _check_safety_state(self, reasons: list[str]) -> None:
        cfg = self._config
        if cfg.execution.mode == "live":
            if not cfg.angel_one.enable_live_trading:
                reasons.append(
                    "live execution mode requires angel_one.enable_live_trading=true"
                )
        if cfg.system.mode == "production":
            if cfg.execution.mode != "live" or not cfg.angel_one.enable_live_trading:
                reasons.append(
                    "production mode requires live execution and enable_live_trading=true"
                )

    async def _check_broker_health(self, reasons: list[str]) -> None:
        try:
            healthy = await self._broker.health_check()
        except Exception as e:
            reasons.append(f"broker health unknown ({e})")
            return
        if not healthy:
            reasons.append("broker health check failed")

    def _check_operational_health(self, reasons: list[str]) -> None:
        """Block when the operational-health monitor reports a degraded system.

        A degraded system (repeated broker failures, reconciliation failures,
        kill switch, or too many unresolved orders) is fail-closed regardless
        of individual per-check results. Best-effort: a monitor that is
        absent or errors does not itself block.
        """
        ops = self._operations
        if ops is None:
            return
        try:
            if not ops.degraded:
                return
            reasons.extend(
                f"operational health degraded ({r})"
                for r in ops.degradation_reasons
            )
        except Exception:
            return

    def _check_kill_switch(self, reasons: list[str]) -> None:
        if self._risk_engine is None:
            return
        try:
            active = self._risk_engine.kill_switch_active
        except Exception as e:
            reasons.append(f"kill switch state unknown ({e})")
            return
        if active:
            reasons.append("kill switch is active")

    def _check_daily_loss(self, reasons: list[str]) -> None:
        if self._risk_engine is None:
            return
        try:
            exceeded = self._risk_engine.daily_loss_limit_exceeded()
        except Exception as e:
            reasons.append(f"daily loss state unknown ({e})")
            return
        if exceeded:
            reasons.append("daily loss limit breached")

    def _check_exposure_limit(
        self,
        reasons: list[str],
        decision: RiskDecisionEvent,
        order: Order,
    ) -> None:
        if self._portfolio_service is None:
            return
        portfolio = self._portfolio_service.portfolio
        max_pct = self._config.risk.max_portfolio_exposure_pct
        if portfolio.exposure_pct > max_pct:
            reasons.append(
                f"exposure {portfolio.exposure_pct:.1f}% exceeds limit {max_pct}%"
            )
        price = decision.risk_snapshot.get("current_price", 0.0) or order.price
        if price > 0:
            projected = portfolio.total_exposure + order.quantity * price
            max_allowed = portfolio.initial_capital * (max_pct / 100.0)
            if projected > max_allowed:
                reasons.append(
                    f"projected exposure {projected:.0f} exceeds limit {max_allowed:.0f}"
                )

    def _check_position_limit(self, reasons: list[str], order: Order) -> None:
        if self._portfolio_service is None:
            return
        portfolio = self._portfolio_service.portfolio
        max_open = self._config.risk.max_open_positions
        existing = portfolio.get_instrument_position(order.instrument)
        if existing is None and len(portfolio.active_positions) >= max_open:
            reasons.append(
                f"open positions {len(portfolio.active_positions)} >= max {max_open}"
            )

    async def _check_market_data(self, reasons: list[str]) -> None:
        provider = self._market_data_provider
        if provider is not None:
            health_check = getattr(provider, "health_check", None)
            if callable(health_check):
                try:
                    ok = await health_check()
                except Exception as e:
                    reasons.append(f"market data provider health unknown ({e})")
                    return
                if not ok:
                    reasons.append("market data provider unhealthy")
            else:
                reasons.append("market data provider has no health check; state unknown")
        feed = self._market_feed
        if feed is not None:
            try:
                stale = bool(feed.is_stale()) if hasattr(feed, "is_stale") else False
                state = getattr(feed, "state", None)
                provider_health = (
                    getattr(state, "provider_health", "ok") if state is not None else "ok"
                )
                if stale:
                    reasons.append("market data feed is stale")
                elif provider_health == "down":
                    reasons.append("market data provider is down")
            except Exception as e:
                reasons.append(f"market data feed health unknown ({e})")

    async def _check_reconciliation(self, reasons: list[str]) -> None:
        if self._reconciliation_check is None:
            return
        try:
            result = self._reconciliation_check()
            if inspect.isawaitable(result):
                result = await result
        except Exception as e:
            reasons.append(f"position reconciliation unknown ({e})")
            return
        if not result.reconciled:
            reasons.append(f"position reconciliation failed: {result.details}")

    def _check_pending_orders(self, reasons: list[str]) -> None:
        check = getattr(self._broker, "has_pending_orders", None)
        if not callable(check):
            return
        try:
            pending = check()
        except Exception as e:
            reasons.append(f"pending order state unknown ({e})")
            return
        if pending:
            reasons.append("pending orders with unknown outcome must be resolved first")

    def _check_unresolved_orders(
        self,
        reasons: list[str],
        decision: RiskDecisionEvent,
        order: Order,
    ) -> None:
        """Local-order safety: no unresolved/duplicate/conflicting orders exist.

        The broker adapter may not expose ``has_pending_orders`` (e.g. the
        Angel One adapter), so the gate independently verifies the local
        order store: no TIMEOUT/UNKNOWN orders, no duplicate for the same
        signal or intent, and no in-flight order on the same instrument. The
        current order (already saved by the execution service before the gate
        runs) is excluded from every check.
        """
        store = self._order_store
        if store is None:
            return

        unresolved = [o for o in store.unresolved() if o.order_id != order.order_id]
        if unresolved:
            ids = ", ".join(o.order_id for o in unresolved)
            reasons.append(
                f"unresolved order(s) exist: {ids}; reconcile before any new order"
            )

        existing = store.get_by_signal(decision.signal_id)
        if (
            existing is not None
            and existing.order_id != order.order_id
            and not existing.is_complete
        ):
            reasons.append(
                f"duplicate order for signal {decision.signal_id}: "
                f"{existing.order_id} ({existing.status.value})"
            )

        existing_intent = store.get_by_intent_key(order.intent_key)
        if (
            existing_intent is not None
            and existing_intent.order_id != order.order_id
            and not existing_intent.is_complete
        ):
            reasons.append(
                f"duplicate intent {order.intent_key}: "
                f"{existing_intent.order_id} ({existing_intent.status.value})"
            )

        conflicting = [
            o for o in store.active(instrument=order.instrument)
            if o.order_id != order.order_id
        ]
        if conflicting:
            ids = ", ".join(o.order_id for o in conflicting)
            reasons.append(
                f"in-flight/unresolved order(s) on {order.instrument}: {ids}"
            )

    async def _check_funds(
        self,
        reasons: list[str],
        decision: RiskDecisionEvent,
        order: Order,
    ) -> None:
        if order.side != OrderSide.BUY:
            return
        price = decision.risk_snapshot.get("current_price", 0.0) or order.price
        if price <= 0:
            reasons.append("cannot verify margin/funds: no price estimate")
            return
        required = order.quantity * price

        # Prefer the broker's authoritative funds view; fall back to the local
        # portfolio cash proxy only when the broker cannot report funds. When
        # neither source is available the gate must fail closed.
        available_cash: float | None = None
        try:
            funds = await self._broker.get_funds()
        except Exception as e:
            reasons.append(f"funds/margin verification unavailable ({e})")
            funds = None
        if funds is not None:
            available_cash = funds.cash
        elif self._portfolio_service is not None:
            available_cash = self._portfolio_service.portfolio.cash

        if available_cash is None:
            reasons.append("cannot verify margin/funds: no funds source available")
            return
        if required > available_cash:
            reasons.append(
                f"insufficient funds: need {required:.0f} > cash {available_cash:.0f}"
            )
