from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from typing import Any

from alpha.common.events import ExecutionEvent, RiskDecision, RiskDecisionEvent, SignalAction
from alpha.common.events import OrderStatus as EventOrderStatus
from alpha.execution.broker import BrokerAdapter
from alpha.execution.gate import PreTradeExecutionGate
from alpha.execution.models import (
    ExecutionReport,
    Fill,
    Order,
    OrderRequest,
    OrderResult,
    OrderSide,
    OrderStatus,
    OrderType,
)
from alpha.execution.order_store import OrderStore
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus

logger = get_logger(__name__)

def _log_task_error(task: asyncio.Task[Any]) -> None:
    """Log any exception from a fire-and-forget task."""
    try:
        exc = task.exception()
        if exc:
            logger.error("Async task failed", error=str(exc), exc_info=exc)
    except asyncio.CancelledError:
        pass


_SIDE_TO_ACTION = {
    OrderSide.BUY: SignalAction.BUY,
    OrderSide.SELL: SignalAction.SELL,
}

_STATUS_MAP = {
    OrderStatus.CREATED: EventOrderStatus.PENDING,
    OrderStatus.VALIDATED: EventOrderStatus.PENDING,
    OrderStatus.SUBMITTING: EventOrderStatus.PENDING,
    OrderStatus.SUBMITTED: EventOrderStatus.SUBMITTED,
    OrderStatus.OPEN: EventOrderStatus.PENDING,
    OrderStatus.PARTIALLY_FILLED: EventOrderStatus.PARTIALLY_FILLED,
    OrderStatus.FILLED: EventOrderStatus.FILLED,
    OrderStatus.REJECTED: EventOrderStatus.REJECTED,
    OrderStatus.CANCELLED: EventOrderStatus.CANCELLED,
    OrderStatus.TIMEOUT: EventOrderStatus.TIMEOUT,
    OrderStatus.UNKNOWN: EventOrderStatus.UNKNOWN,
    OrderStatus.EXPIRED: EventOrderStatus.EXPIRED,
    OrderStatus.FAILED: EventOrderStatus.REJECTED,
}


class ExecutionService:
    """Executes approved risk decisions through a broker adapter.

    Flow::

        service = ExecutionService(broker, event_bus, audit_logger, config)
        event = await service.execute(decision)  # returns ExecutionEvent or None
        # or wire via event bus subscription
        service.subscribe_to(event_bus)
    """

    def __init__(
        self,
        broker: BrokerAdapter,
        event_bus: EventBus,
        audit_logger: AuditLogger,
        config: AlphaConfig,
        gate: PreTradeExecutionGate | None = None,
        order_store: OrderStore | None = None,
        run_id: str = "",
        request_id: str = "",
    ) -> None:
        self._broker = broker
        self._event_bus = event_bus
        self._audit = audit_logger
        self._config = config
        self._gate = gate
        self._order_store = order_store or OrderStore()
        self._run_id = run_id
        self._request_id = request_id
        self._exec_lock = asyncio.Lock()
        # Optional operational-health observer (Phase 4 Task 2). Assigned after
        # construction; purely observational, never changes order lifecycle.
        self._health_monitor: Any | None = None

    @property
    def health_monitor(self) -> Any | None:
        return self._health_monitor

    @health_monitor.setter
    def health_monitor(self, monitor: Any | None) -> None:
        self._health_monitor = monitor

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    async def execute(self, decision: RiskDecisionEvent) -> ExecutionEvent | None:
        """Execute an approved risk decision.

        Args:
            decision: The RiskDecisionEvent (must be APPROVED or MODIFIED).

        Returns:
            ExecutionEvent if the order was processed, None for rejected decisions.
        """
        if decision.decision == RiskDecision.REJECTED:
            logger.info(
                "Skipping rejected risk decision",
                signal_id=decision.signal_id,
                reason=decision.reason,
                run_id=self._run_id,
                request_id=decision.request_id,
            )
            return None

        rid = decision.request_id or self._request_id
        logger.info(
            "Executing approved decision",
            signal_id=decision.signal_id,
            approved_qty=decision.approved_quantity,
            run_id=self._run_id,
            request_id=rid,
        )

        # Duplicate protection (P0-4) and the pre-trade gate are a single
        # atomic critical section: the asyncio.Lock serializes the
        # check→save→gate→submit sequence so two concurrent executions of the
        # same intent cannot both pass the duplicate checks and reach the
        # broker.
        async with self._exec_lock:
            return await self._execute_locked(decision, rid)

    async def _execute_locked(
        self, decision: RiskDecisionEvent, rid: str
    ) -> ExecutionEvent | None:
        """Process a single decision while holding the execution lock."""
        order = self._build_order(decision)
        request = self._build_request(order)

        # Idempotency (P0-4): duplicate protection keyed on a deterministic
        # intent identity — strategy|instrument|side|order_type — never on a
        # per-attempt UUID. The same trading intent must not submit the same
        # order twice across retries, restarts, duplicate signals, duplicate
        # Telegram/manual commands, duplicate worker executions, network
        # timeouts, or UNKNOWN states. (INTENT orders are rolled back on gate
        # blocks, so gate-blocked signals stay retryable.)

        # Same signal replayed while its order is still in flight/unresolved.
        existing = self._order_store.get_by_signal(decision.signal_id)
        if existing is not None and not existing.is_complete:
            logger.warning(
                "Duplicate order submission prevented",
                signal_id=decision.signal_id,
                existing_order_id=existing.order_id,
                existing_status=existing.status.value,
                run_id=self._run_id,
                request_id=rid,
            )
            self._audit_blocked_order(
                event_type="duplicate_order_blocked",
                order=order,
                request_id=rid,
                reason=(
                    f"signal {decision.signal_id} already has in-flight/unresolved "
                    f"order {existing.order_id} ({existing.status.value})"
                ),
            )
            return None

        # Same trading intent detected via the deterministic intent key.
        existing_intent = self._order_store.get_by_intent_key(order.intent_key)
        if existing_intent is not None:
            if not existing_intent.is_complete:
                # The intent is still live (OPEN, PARTIALLY_FILLED,
                # SUBMITTED, TIMEOUT, UNKNOWN): never submit a duplicate. Covers
                # duplicate signals, duplicate Telegram/manual requests, and
                # duplicate worker executions.
                logger.warning(
                    "Duplicate intent blocked (order still live)",
                    signal_id=decision.signal_id,
                    intent_key=order.intent_key,
                    existing_order_id=existing_intent.order_id,
                    existing_status=existing_intent.status.value,
                    run_id=self._run_id,
                    request_id=rid,
                )
                self._audit_blocked_order(
                    event_type="duplicate_intent_blocked",
                    order=order,
                    request_id=rid,
                    reason=(
                        f"intent {order.intent_key} already has live order "
                        f"{existing_intent.order_id} ({existing_intent.status.value}); "
                        "wait for a definitive outcome or reconcile first"
                    ),
                )
                return None
            if existing_intent.signal_id == decision.signal_id:
                # Same signal replayed after a terminal outcome (FILLED,
                # REJECTED, CANCELLED): the same intent must not submit again.
                logger.warning(
                    "Duplicate order submission prevented (completed)",
                    signal_id=decision.signal_id,
                    intent_key=order.intent_key,
                    existing_order_id=existing_intent.order_id,
                    existing_status=existing_intent.status.value,
                    run_id=self._run_id,
                    request_id=rid,
                )
                self._audit_blocked_order(
                    event_type="duplicate_order_blocked",
                    order=order,
                    request_id=rid,
                    reason=(
                        f"signal {decision.signal_id} already completed as "
                        f"{existing_intent.status.value} (order {existing_intent.order_id}); "
                        "a new order requires a genuinely new signal"
                    ),
                )
                return None
            # A genuinely new signal (distinct signal_id) sharing the intent
            # content is allowed once the prior intent reached a definitive
            # outcome.

        # Conflicting orders: an in-flight or unresolved order on the same
        # instrument blocks new orders until its outcome is confirmed.
        conflicting = self._order_store.active(instrument=order.instrument)
        if conflicting:
            order_ids = ", ".join(c.order_id for c in conflicting)
            logger.warning(
                "Order blocked by unresolved/in-flight order on same instrument",
                signal_id=decision.signal_id,
                instrument=order.instrument,
                order_ids=order_ids,
                run_id=self._run_id,
                request_id=rid,
            )
            self._audit_blocked_order(
                event_type="order_unresolved_blocked",
                order=order,
                request_id=rid,
                reason=(
                    f"instrument {order.instrument} has in-flight/unresolved "
                    f"order(s): {order_ids}"
                ),
            )
            return None

        self._order_store.save(order)

        if self._gate is not None:
            try:
                gate_result = await self._gate.check(decision, order, request)
            except Exception as e:
                # A gate that raises is an UNSAFE gate: fail closed, roll the
                # intent order back, audit, and never contact the broker.
                logger.exception(
                    "Pre-trade gate check failed closed",
                    signal_id=decision.signal_id,
                    instrument=order.instrument,
                    side=order.side.value,
                    quantity=order.quantity,
                    error=str(e),
                    run_id=self._run_id,
                    request_id=rid,
                )
                self._order_store.remove(order.order_id)
                try:
                    self._audit.record(
                        event_type="pre_trade_gate_blocked",
                        request_id=rid,
                        signal_id=decision.signal_id,
                        instrument=order.instrument,
                        side=order.side.value,
                        quantity=order.quantity,
                        reason=f"pre-trade gate check failed closed: {e}",
                        run_id=self._run_id,
                    )
                except Exception:
                    logger.exception(
                        "Failed to audit blocked pre-trade order",
                        run_id=self._run_id,
                    )
                return None
            if gate_result.blocked:
                logger.warning(
                    "Pre-trade execution gate blocked order",
                    signal_id=decision.signal_id,
                    instrument=order.instrument,
                    side=order.side.value,
                    quantity=order.quantity,
                    reasons=gate_result.reason,
                    run_id=self._run_id,
                    request_id=rid,
                )
                self._order_store.remove(order.order_id)
                try:
                    self._audit.record(
                        event_type="pre_trade_gate_blocked",
                        request_id=rid,
                        signal_id=decision.signal_id,
                        instrument=order.instrument,
                        side=order.side.value,
                        quantity=order.quantity,
                        reason=gate_result.reason,
                        run_id=self._run_id,
                    )
                except Exception:
                    logger.exception(
                        "Failed to audit blocked pre-trade order",
                        run_id=self._run_id,
                    )
                return None

        # The order has cleared the pre-trade gate: it is now validated and may
        # be submitted.  VALIDATED is a real, audited lifecycle state so a
        # crash between gate approval and submission is observable (and is
        # safely recovered as FAILED on restart — it never left our process).
        order.transition(OrderStatus.VALIDATED)
        _submit_start = time.monotonic()
        report = await self._submit_with_retries(order, request)
        _submit_latency_ms = (time.monotonic() - _submit_start) * 1000.0
        self._order_store.save(order)
        self._notify_health_monitor(order, report, _submit_latency_ms)

        event = self._build_execution_event(order, report)
        try:
            self._event_bus.publish(event)
        except Exception:
            logger.exception(
                "Failed to publish execution event",
                order_id=order.order_id,
                run_id=self._run_id,
            )
        self._audit_execution(order, report)

        logger.info(
            "Order execution complete",
            order_id=order.order_id,
            signal_id=order.signal_id,
            intent_key=order.intent_key,
            instrument=order.instrument,
            side=order.side.value,
            quantity=order.quantity,
            status=order.status.value,
            filled_qty=order.filled_quantity,
            avg_price=order.avg_fill_price,
            slippage=report.slippage,
            run_id=self._run_id,
            request_id=rid,
        )
        return event

    # ------------------------------------------------------------------
    # Event bus wiring
    # ------------------------------------------------------------------

    def subscribe_to(self, event_bus: EventBus) -> None:
        """Subscribe to RiskDecisionEvent on the event bus."""
        event_bus.subscribe(RiskDecisionEvent, self._on_decision_event)

    def _on_decision_event(self, event: object) -> None:
        import asyncio
        if isinstance(event, RiskDecisionEvent):
            task = asyncio.ensure_future(self.execute(event))
            task.add_done_callback(_log_task_error)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _compute_intent_key(
        instrument: str,
        strategy_id: str,
        side: OrderSide,
        order_type: OrderType,
    ) -> str:
        """Deterministic idempotency key derived from the trading intent.

        The same intent — same strategy, instrument, direction, and order
        type — always yields the same key, regardless of the signal/event that
        carried it, retries, or process/worker restarts. Per-attempt UUIDs are
        never part of the key (P0-4).
        """
        return "|".join(
            [
                strategy_id or "unspecified",
                instrument or "NIFTY",
                side.value,
                order_type.value,
            ]
        )

    @staticmethod
    def _build_order(decision: RiskDecisionEvent) -> Order:
        instrument = decision.risk_snapshot.get("instrument", "")
        strategy_id = decision.risk_snapshot.get("strategy_id", "")

        from alpha.common.events import SignalAction
        side = OrderSide.BUY if decision.signal_action == SignalAction.BUY else OrderSide.SELL
        order_type = OrderType.MARKET

        return Order(
            signal_id=decision.signal_id,
            instrument=instrument or "NIFTY",
            side=side,
            order_type=order_type,
            quantity=decision.approved_quantity,
            strategy_id=strategy_id,
            intent_key=ExecutionService._compute_intent_key(
                instrument=instrument or "NIFTY",
                strategy_id=strategy_id,
                side=side,
                order_type=order_type,
            ),
        )

    @staticmethod
    def _build_request(order: Order) -> OrderRequest:
        request = OrderRequest(
            client_order_id=order.order_id,
            instrument=order.instrument,
            side=order.side,
            order_type=order.order_type,
            quantity=order.quantity,
            price=order.price,
            stop_price=order.stop_price,
            time_in_force=order.time_in_force,
        )
        request.validate_request()
        return request

    async def _submit_with_retries(self, order: Order, request: OrderRequest) -> ExecutionReport:
        order.transition(OrderStatus.SUBMITTING)

        max_retries = self._config.execution.max_retries
        delay_ms = self._config.execution.retry_delay_ms
        last_error: Exception | None = None

        for attempt in range(1, max_retries + 2):
            try:
                result = await self._broker.submit_order(request)
                return self._process_result(order, result)
            except Exception as e:
                last_error = e
                logger.warning(
                    "Order submission attempt failed",
                    attempt=attempt,
                    max_retries=max_retries,
                    error=str(e),
                    order_id=order.order_id,
                    run_id=self._run_id,
                )
                if attempt <= max_retries:
                    import asyncio
                    await asyncio.sleep(delay_ms / 1000.0)

        # The broker outcome cannot be determined (timeout, connection failure,
        # or otherwise unverifiable submission). This MUST NOT become REJECTED:
        # the broker may still have executed the order. Mark UNKNOWN so the
        # order is persisted/audited, blocks conflicting new orders, and is
        # only resolved after reconciliation.
        order.mark_unknown(
            reason=f"Submission outcome undetermined after {max_retries + 1} attempts: {last_error}"
        )
        result = OrderResult(
            client_order_id=order.order_id,
            status=OrderStatus.UNKNOWN,
            reject_reason=order.unknown_reason,
        )
        return ExecutionReport(order=order, result=result, slippage=0.0)

    @staticmethod
    def _process_result(
        order: Order, result: OrderResult, reconciled: bool = False
    ) -> ExecutionReport:
        if result.status == OrderStatus.REJECTED:
            order.reject(reason=result.reject_reason)
            return ExecutionReport(order=order, result=result, slippage=0.0)
        if result.status == OrderStatus.TIMEOUT:
            order.mark_timeout(reason=result.reject_reason or "Broker reported timeout")
            return ExecutionReport(order=order, result=result, slippage=0.0)
        if result.status == OrderStatus.UNKNOWN:
            order.mark_unknown(reason=result.reject_reason or "Broker reported unknown status")
            return ExecutionReport(order=order, result=result, slippage=0.0)
        if result.status == OrderStatus.CANCELLED:
            order.cancel()
            return ExecutionReport(order=order, result=result, slippage=0.0)
        if result.status == OrderStatus.EXPIRED:
            # Broker reports the order expired (e.g. DAY time-in-force ended
            # without executing). EXPIRED is terminal - the order must never be
            # treated as still-open (OPEN).
            order.transition(OrderStatus.EXPIRED)
            return ExecutionReport(order=order, result=result, slippage=0.0)

        if result.broker_order_id and not order.broker_order_id:
            order.broker_order_id = result.broker_order_id

        if reconciled:
            # The broker reports the ORDER'S CURRENT definitive state. This is
            # NOT a new submission, so we must REPLACE local fill tracking with
            # the broker's cumulative numbers rather than ADD to them (adding
            # would double-count a partial position that later fully fills).
            order.filled_quantity = result.filled_quantity
            order.avg_fill_price = round(result.avg_fill_price, 2)
            order.fills = list(result.fills)
            if result.status == OrderStatus.FILLED:
                order.transition(OrderStatus.FILLED)
            elif result.status == OrderStatus.PARTIALLY_FILLED:
                order.transition(OrderStatus.PARTIALLY_FILLED)
            else:
                order.transition(OrderStatus.OPEN)
            return ExecutionReport(order=order, result=result, slippage=0.0)

        order.transition(OrderStatus.OPEN)
        expected_price = order.price if order.price > 0 else 100.0

        fills = list(result.fills)
        if not fills and result.filled_quantity > 0 and result.avg_fill_price > 0:
            fills = [
                Fill(
                    order_id=result.client_order_id,
                    quantity=result.filled_quantity,
                    price=round(result.avg_fill_price, 2),
                )
            ]

        for fill in fills:
            order.add_fill(fill)

        slippage = 0.0
        if order.filled_quantity > 0:
            if order.side == OrderSide.BUY:
                slippage = round(order.avg_fill_price - expected_price, 2)
            else:
                slippage = round(expected_price - order.avg_fill_price, 2)

        return ExecutionReport(order=order, result=result, slippage=slippage)

    def _notify_health_monitor(
        self, order: Order, report: ExecutionReport, latency_ms: float
    ) -> None:
        """Observational hook into the operational-health monitor (Task 2).

        Never alters order lifecycle; only feeds counters used for alerting.
        """
        monitor = self._health_monitor
        if monitor is None:
            return
        try:
            if report.result.status in (OrderStatus.REJECTED,):
                monitor.record_rejected_order()
            elif report.result.status in (OrderStatus.TIMEOUT,):
                monitor.record_timeout()
                monitor.record_broker_failure()
            elif report.result.status == OrderStatus.UNKNOWN:
                monitor.record_broker_failure()
            monitor.record_execution_latency_ms(latency_ms)
        except Exception:
            logger.exception(
                "Operational health-monitor observation failed",
                order_id=order.order_id,
                run_id=self._run_id,
            )

    def _build_execution_event(self, order: Order, report: ExecutionReport) -> ExecutionEvent:
        return ExecutionEvent(
            order_id=order.order_id,
            signal_id=order.signal_id,
            instrument=order.instrument,
            side=_SIDE_TO_ACTION.get(order.side, SignalAction.BUY),
            requested_quantity=order.quantity,
            filled_quantity=order.filled_quantity,
            avg_price=order.avg_fill_price,
            status=_STATUS_MAP.get(order.status, EventOrderStatus.PENDING),
            slippage=report.slippage,
            reason=order.reject_reason,
            broker_order_id=report.result.broker_order_id,
            run_id=self._run_id,
            request_id=self._request_id,
        )

    def _audit_execution(self, order: Order, report: ExecutionReport) -> None:
        if order.status == OrderStatus.REJECTED:
            event_type = "order_rejected"
        elif order.status == OrderStatus.FILLED:
            event_type = "order_filled"
        elif order.status == OrderStatus.PARTIALLY_FILLED:
            event_type = "order_partially_filled"
        elif order.status == OrderStatus.TIMEOUT:
            event_type = "order_timeout"
        elif order.status == OrderStatus.UNKNOWN:
            event_type = "order_unknown"
        elif order.status == OrderStatus.CANCELLED:
            event_type = "order_cancelled"
        elif order.status == OrderStatus.EXPIRED:
            event_type = "order_expired"
        else:
            event_type = "order_submitted"

        self._audit.record(
            event_type=event_type,
            request_id=self._request_id,
            order_id=order.order_id,
            signal_id=order.signal_id,
            intent_key=order.intent_key,
            instrument=order.instrument,
            side=order.side.value,
            order_type=order.order_type.value,
            requested_quantity=order.quantity,
            filled_quantity=order.filled_quantity,
            avg_fill_price=order.avg_fill_price,
            status=order.status.value,
            broker_order_id=report.result.broker_order_id,
            reject_reason=order.reject_reason,
            unknown_reason=order.unknown_reason,
            slippage=report.slippage,
            strategy_id=order.strategy_id,
        )

    def _audit_blocked_order(
        self,
        event_type: str,
        order: Order,
        request_id: str,
        reason: str,
    ) -> None:
        try:
            self._audit.record(
                event_type=event_type,
                request_id=request_id,
                order_id=order.order_id,
                signal_id=order.signal_id,
                intent_key=order.intent_key,
                instrument=order.instrument,
                side=order.side.value,
                quantity=order.quantity,
                reason=reason,
                run_id=self._run_id,
            )
        except Exception:
            logger.exception(
                "Failed to audit blocked order",
                order_id=order.order_id,
                run_id=self._run_id,
            )

    # ------------------------------------------------------------------
    # Order reconciliation
    # ------------------------------------------------------------------

    async def reconcile_orders(
        self, on_resolved: Callable[[Order, ExecutionReport], None] | None = None
    ) -> list[Order]:
        """Reconcile all non-terminal orders against the broker's authority.

        The broker is the source of truth.  Every order that is not already in
        a terminal state is recovered:

        1. Orders that never left our process (CREATED / VALIDATED) are marked
           FAILED — definitively not at the broker, never blindly resubmitted.
           SUBMITTING is ambiguous and is converted to UNKNOWN first.
        2. Active orders (SUBMITTED / OPEN / PARTIALLY_FILLED) and
           UNKNOWN / TIMEOUT orders are reconciled against the broker.  This
           also recovers missed WebSocket fills (e.g. a locally OPEN order whose
           broker outcome is FILLED).  Corrections use the idempotent
           ``reconciled=True`` path, so cumulative fills replace rather than
           accumulate.
        3. If the broker also cannot determine the outcome (TIMEOUT / UNKNOWN
           returned, or query error), the order stays unresolved and is never
           blindly resubmitted.

        Args:
            on_resolved: Optional callback invoked as
                ``on_resolved(order, report)`` whenever an order is resolved to
                a definitive state (e.g. to (re)book fills into the portfolio).
                It is only called for orders whose outcome actually changed.

        Returns:
            The orders that were resolved to a definitive state.
        """
        resolved: list[Order] = []

        for order in list(self._order_store.all()):
            if order.is_complete:
                # Terminal orders (FILLED/REJECTED/CANCELLED/EXPIRED/FAILED) are
                # already definitive; nothing to reconcile.
                continue
            before = order.status.value

            if order.status in (OrderStatus.CREATED, OrderStatus.VALIDATED):
                # These states are known to have never left our process (the
                # code only transitions to SUBMITTING synchronously, immediately
                # before the broker call), so they are definitively NOT at the
                # broker.  Mark FAILED — never blindly resubmit.
                order.transition(OrderStatus.FAILED)
                self._order_store.save(order)
                self._audit_order_reconciled(order, before)
                resolved.append(order)
                logger.info(
                    "Pre-submission order recovered as FAILED (never reached broker)",
                    order_id=order.order_id,
                    previous_status=before,
                    run_id=self._run_id,
                )
                continue

            if order.status == OrderStatus.SUBMITTING:
                # Ambiguous: the submit may or may not have landed.  Convert to
                # UNKNOWN and fall through to the broker lookup below.
                order.mark_unknown(
                    reason="Order stuck in SUBMITTING at startup; outcome undetermined"
                )
                self._order_store.save(order)
                self._audit_order_reconciled(order, before)
                logger.info(
                    "Mid-submission order recovered as UNKNOWN",
                    order_id=order.order_id,
                    previous_status=before,
                    run_id=self._run_id,
                )

            # Every other non-terminal order (SUBMITTED / OPEN / PARTIALLY_FILLED
            # / UNKNOWN / TIMEOUT) is reconciled against the broker's
            # authoritative state.  This also catches missed WebSocket fills:
            # a locally still-OPEN order whose broker outcome is FILLED is
            # corrected here (idempotently — the reconciled branch REPLACES the
            # cumulative fill, never adds to it).
            try:
                result = await self._broker.get_order_status(order.order_id)
            except Exception as e:
                logger.warning(
                    "Order status query failed during reconciliation",
                    order_id=order.order_id,
                    error=str(e),
                    run_id=self._run_id,
                )
                continue
            if result is None:
                logger.info(
                    "Order outcome still undetermined during reconciliation",
                    order_id=order.order_id,
                    run_id=self._run_id,
                )
                continue
            if result.status in (OrderStatus.TIMEOUT, OrderStatus.UNKNOWN):
                # Broker also cannot determine the outcome -> remain safely
                # unresolved.  NEVER convert to FAILED on a mere timeout, and
                # NEVER resubmit.
                continue

            report = self._process_result(order, result, reconciled=True)
            self._order_store.save(order)
            self._audit_order_reconciled(order, before)
            resolved.append(order)
            if on_resolved is not None:
                try:
                    on_resolved(order, report)
                except Exception as exc:
                    logger.exception(
                        "on_resolved callback failed during reconciliation",
                        order_id=order.order_id,
                        error=str(exc),
                        run_id=self._run_id,
                    )
            logger.info(
                "Order reconciled to definitive state",
                order_id=order.order_id,
                previous_status=before,
                status=order.status.value,
                run_id=self._run_id,
            )
        return resolved

    async def reconcile_unresolved_orders(
        self, on_resolved: Callable[[Order, ExecutionReport], None] | None = None
    ) -> list[Order]:
        """Backwards-compatible alias for :meth:`reconcile_orders`."""
        return await self.reconcile_orders(on_resolved=on_resolved)

    def _audit_order_reconciled(self, order: Order, previous_status: str) -> None:
        try:
            self._audit.record(
                event_type="order_reconciled",
                request_id=self._request_id,
                order_id=order.order_id,
                signal_id=order.signal_id,
                intent_key=order.intent_key,
                instrument=order.instrument,
                previous_status=previous_status,
                status=order.status.value,
                broker_order_id=order.broker_order_id,
                reject_reason=order.reject_reason,
                unknown_reason=order.unknown_reason,
            )
        except Exception:
            logger.exception(
                "Failed to audit reconciled order",
                order_id=order.order_id,
                run_id=self._run_id,
            )
