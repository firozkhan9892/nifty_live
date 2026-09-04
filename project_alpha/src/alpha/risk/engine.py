"""Risk engine — evaluates signals against configurable rules.

Flow::

    engine = RiskEngine(portfolio_service, config, event_bus, audit_logger)
    decision = engine.evaluate(signal_event)  # returns RiskDecisionEvent
    # or wire via event bus subscription
    engine.subscribe_to(event_bus)
"""

from __future__ import annotations

import datetime
from typing import Any

from alpha.common.events import (
    BaseEvent,
    KillSeverity,
    KillSwitchEvent,
    RiskDecision,
    RiskDecisionEvent,
    SignalEvent,
)
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.infrastructure.state.snapshot import RiskState
from alpha.portfolio.models import Portfolio
from alpha.portfolio.service import PortfolioService
from alpha.risk.exceptions import KillSwitchActiveError
from alpha.risk.rules import (
    CircuitBreakerRule,
    ConsecutiveLossRule,
    CooldownRule,
    KillSwitchDomain,
    KillSwitchRule,
    MaxDailyLossRule,
    MaxDrawdownRule,
    MaxExposureRule,
    MaxOpenPositionsRule,
    MaxPositionSizeRule,
    MaxTradesPerDayRule,
    PerStrategyLimitRule,
    PerTradeRiskRule,
    RiskRule,
)

logger = get_logger(__name__)

# Deliberate-recovery token required to lift an active kill switch. The token
# is an explicit operator gesture (no stored secret, nothing to leak); the
# engine refuses to silently resume after a restart or accidental call.
KILL_SWITCH_RESET_TOKEN = "RESUME_TRADING"


class RiskEngine:
    """Risk engine — evaluates signals against configurable rules.

    Flow::

        engine = RiskEngine(portfolio_service, config, event_bus, audit_logger)
        decision = engine.evaluate(signal_event)  # returns RiskDecisionEvent
        # or wire via event bus subscription
        engine.subscribe_to(event_bus)
    """

    def __init__(
        self,
        portfolio_service: PortfolioService,
        config: AlphaConfig,
        event_bus: EventBus,
        audit_logger: AuditLogger,
        on_change: Any = None,
        on_alert: Any = None,
        rules: list[RiskRule] | None = None,
        run_id: str = "",
        request_id: str = "",
    ) -> None:
        self._portfolio_service = portfolio_service
        self._config = config
        self._event_bus = event_bus
        self._audit = audit_logger
        self._on_change = on_change
        self._on_alert = on_alert
        self._run_id = run_id
        self._request_id = request_id

        rc = config.risk
        self._rules = rules or [
            KillSwitchRule(),
            MaxPositionSizeRule(rc),
            MaxOpenPositionsRule(rc),
            MaxExposureRule(rc),
            MaxDailyLossRule(rc),
            MaxDrawdownRule(rc),
            PerTradeRiskRule(rc),
            CooldownRule(rc),
            MaxTradesPerDayRule(rc),
            ConsecutiveLossRule(rc),
            PerStrategyLimitRule(rc),
            CircuitBreakerRule(rc),
        ]

        self._kill_switch_rule: KillSwitchRule | None = None
        self._daily_loss_rule: MaxDailyLossRule | None = None
        self._cooldown_rule: CooldownRule | None = None
        self._drawdown_rule: MaxDrawdownRule | None = None
        self._max_trades_rule: MaxTradesPerDayRule | None = None
        self._consecutive_loss_rule: ConsecutiveLossRule | None = None
        self._per_strategy_limit_rule: PerStrategyLimitRule | None = None
        self._circuit_breaker_rule: CircuitBreakerRule | None = None
        for r in self._rules:
            if isinstance(r, KillSwitchRule):
                self._kill_switch_rule = r
            if isinstance(r, MaxDailyLossRule):
                self._daily_loss_rule = r
            if isinstance(r, CooldownRule):
                self._cooldown_rule = r
            if isinstance(r, MaxDrawdownRule):
                self._drawdown_rule = r
            if isinstance(r, MaxTradesPerDayRule):
                self._max_trades_rule = r
            if isinstance(r, ConsecutiveLossRule):
                self._consecutive_loss_rule = r
            if isinstance(r, PerStrategyLimitRule):
                self._per_strategy_limit_rule = r
            if isinstance(r, CircuitBreakerRule):
                self._circuit_breaker_rule = r

    @property
    def portfolio(self) -> Portfolio:
        return self._portfolio_service.portfolio

    # ------------------------------------------------------------------
    # Evaluation
    # ------------------------------------------------------------------

    def evaluate(
        self,
        signal: SignalEvent,
        now: datetime.datetime | None = None,
    ) -> RiskDecisionEvent:
        """Evaluate a signal against all risk rules.

        Args:
            signal: The SignalEvent to evaluate.
            now: Optional timestamp for backtesting (overrides datetime.now()).

        Returns:
            A RiskDecisionEvent with the decision.
        """
        portfolio = self._portfolio_service.portfolio

        if portfolio is None:
            # Runtime guard: the property is typed non-optional, but portfolio state
            # can still be unavailable; the engine must fail closed.
            return self._fail_closed(signal, None, "portfolio not available")  # type: ignore[unreachable]

        state_error = self._validate_risk_state(portfolio)
        if state_error is not None:
            return self._fail_closed(signal, portfolio, state_error)

        try:
            risk_snapshot = self._build_risk_snapshot(portfolio)
        except Exception as e:
            logger.error(
                "Risk snapshot build failed; rejecting signal",
                error=str(e),
                run_id=self._run_id,
            )
            return self._fail_closed(signal, portfolio, f"risk snapshot build failed: {e}")

        approved_quantity = signal.quantity
        reject_reasons: list[str] = []
        rule_failures: list[str] = []

        for rule in self._rules:
            try:
                if now is not None:
                    verdict = rule.check(signal, portfolio, now=now)  # type: ignore[call-arg]
                else:
                    verdict = rule.check(signal, portfolio)
            except TypeError:
                # Rules that don't accept now= parameter
                verdict = rule.check(signal, portfolio)
            except Exception as e:
                logger.error(
                    "Risk rule check failed; rejecting signal (fail-closed)",
                    rule=rule.__class__.__name__,
                    error=str(e),
                    run_id=self._run_id,
                )
                rule_failures.append(f"{rule.__class__.__name__}: {e}")
                continue
            if not verdict.approved:
                reject_reasons.append(verdict.reason)
                if verdict.approved_quantity is not None:
                    approved_quantity = min(approved_quantity, verdict.approved_quantity)

        if rule_failures:
            # FAIL CLOSED: any rule exception or error rejects the signal. A rule
            # failure must never be allowed to fall through to approval.
            decision = RiskDecision.REJECTED
            reason = "Risk engine fail-closed: " + "; ".join(rule_failures)
            approved_quantity = 0
        elif reject_reasons:
            decision = RiskDecision.REJECTED
            reason = "; ".join(reject_reasons)
            if approved_quantity > 0 and approved_quantity < signal.quantity:
                decision = RiskDecision.MODIFIED
                reason = f"Quantity reduced from {signal.quantity} to {approved_quantity}: {reason}"
            approved_quantity = approved_quantity if decision != RiskDecision.REJECTED else 0
        else:
            decision = RiskDecision.APPROVED
            reason = "All risk checks passed"

        # Fail-closed auto-kill: a circuit-breaker breach latches the existing
        # MARKET_DATA kill-switch domain so trading halts until a deliberate
        # operator resume (idempotent — the switch stays latched once tripped).
        self._auto_activate_circuit_breaker_kill()

        decision_event = RiskDecisionEvent(
            signal_id=signal.event_id,
            decision=decision,
            approved_quantity=approved_quantity,
            reason=reason,
            signal_action=signal.action,
            risk_snapshot=risk_snapshot,
            run_id=self._run_id,
            request_id=signal.request_id or self._request_id,
        )

        self._event_bus.publish(decision_event)
        self._audit_decision(signal, decision_event, portfolio)

        logger.info(
            "Risk decision rendered",
            signal_id=signal.event_id,
            strategy_id=signal.strategy_id,
            instrument=signal.instrument,
            decision=decision.value,
            approved_qty=approved_quantity,
            reason=reason,
            run_id=self._run_id,
            request_id=signal.request_id,
        )
        return decision_event

    def _fail_closed(
        self,
        signal: SignalEvent,
        portfolio: Portfolio | None,
        reason: str,
    ) -> RiskDecisionEvent:
        """Reject a signal (fail-closed) and publish the decision."""
        decision_event = RiskDecisionEvent(
            signal_id=signal.event_id,
            decision=RiskDecision.REJECTED,
            approved_quantity=0,
            reason=reason,
            signal_action=signal.action,
            risk_snapshot=self._safe_risk_snapshot(portfolio),
            run_id=self._run_id,
            request_id=signal.request_id or self._request_id,
        )
        self._event_bus.publish(decision_event)
        if portfolio is not None:
            self._audit_decision(signal, decision_event, portfolio)

        logger.warning(
            "Risk engine fail-closed",
            signal_id=signal.event_id,
            strategy_id=signal.strategy_id,
            instrument=signal.instrument,
            reason=reason,
            run_id=self._run_id,
            request_id=signal.request_id,
        )
        return decision_event

    def _validate_risk_state(self, portfolio: Portfolio) -> str | None:
        """Return an error string if the portfolio risk state is unusable.

        Fail-closed: any missing or invalid risk inputs must reject the signal
        rather than letting it through with a corrupted snapshot.
        """
        total_value = getattr(portfolio, "total_value", None)
        if total_value is None:
            return "Risk engine fail-closed: portfolio total_value is unavailable"
        try:
            if float(total_value) < 0:
                return "Risk engine fail-closed: portfolio total_value is invalid (negative)"
        except (TypeError, ValueError):
            return "Risk engine fail-closed: portfolio total_value is invalid"
        return None

    def _safe_risk_snapshot(self, portfolio: Portfolio | None) -> dict[str, Any]:
        if portfolio is None:
            return {"kill_switch_active": self.kill_switch_active}
        try:
            return self._build_risk_snapshot(portfolio)
        except Exception:
            return {"kill_switch_active": self.kill_switch_active}

    # ------------------------------------------------------------------
    # Kill switch
    # ------------------------------------------------------------------

    @property
    def on_alert(self) -> Any:
        """Callback invoked with a ``KillSwitchEvent`` when the switch trips."""
        return self._on_alert

    @on_alert.setter
    def on_alert(self, handler: Any) -> None:
        self._on_alert = handler

    @property
    def kill_switch_active(self) -> bool:
        if self._kill_switch_rule is None:
            return False
        return self._kill_switch_rule.is_active

    @property
    def active_kill_switches(self) -> set[str]:
        """Set of currently tripped kill-switch domains (empty when clear)."""
        if self._kill_switch_rule is None:
            return set()
        return self._kill_switch_rule.active_domains

    @property
    def kill_switch_reason(self) -> str:
        """Combined human-readable reason for any active kill switch."""
        if self._kill_switch_rule is None:
            return ""
        return self._kill_switch_rule.reason

    def daily_loss_limit_exceeded(self) -> bool:
        """Return True if the daily realized loss has breached the configured limit."""
        if self._daily_loss_rule is None:
            return False
        portfolio = self._portfolio_service.portfolio
        if portfolio is None:
            return False  # type: ignore[unreachable]
        daily_loss_limit = portfolio.initial_capital * (
            self._config.risk.max_daily_loss_pct / 100.0
        )
        return self._daily_loss_rule.daily_realized_pnl <= -daily_loss_limit

    def activate_kill_switch(
        self,
        reason: str = "Manual activation",
        severity: KillSeverity = KillSeverity.HIGH,
        components: list[str] | None = None,
    ) -> None:
        """Trip the kill switch for one or more independent domains.

        ``components`` selects which domains are halted (defaults to
        ``manual``, i.e. a whole-system halt). Unknown domains are rejected
        rather than silently ignored (fail-closed).
        """
        if self._kill_switch_rule is None:
            raise KillSwitchActiveError("Kill switch rule not configured")

        domains = components if components is not None else [KillSwitchDomain.MANUAL]
        unknown = [d for d in domains if d not in KillSwitchDomain.KNOWN]
        if unknown:
            raise KillSwitchActiveError(f"Unknown kill switch domain: {', '.join(unknown)}")
        for domain in domains:
            self._kill_switch_rule.activate_domain(domain, reason)

        event = KillSwitchEvent(
            trigger_source="risk_engine",
            reason=reason,
            severity=severity,
            affected_components=list(domains),
            action_taken="All new entries paused",
            run_id=self._run_id,
            request_id=self._request_id,
        )
        self._event_bus.publish(event)

        self._audit.record(
            event_type="kill_switch_activated",
            request_id=self._request_id,
            reason=reason,
            severity=severity.value,
            components=",".join(domains),
        )

        logger.critical(
            "Kill switch activated",
            reason=reason,
            severity=severity.value,
            components=",".join(domains),
            run_id=self._run_id,
        )

        self._dispatch_alert(event)

        if self._on_change is not None:
            self._on_change()

    def deactivate_kill_switch(
        self,
        components: list[str] | None = None,
        confirmation: str = "",
        reason: str = "",
    ) -> None:
        """Deliberately lift one kill-switch domain, or all when ``components`` is None.

        Recovery requires the explicit ``KILL_SWITCH_RESET_TOKEN`` confirmation;
        without it the switch stays active (fail-closed) so a restart or stray
        call can never silently resume trading.
        """
        if self._kill_switch_rule is None:
            raise KillSwitchActiveError("Kill switch rule not configured")
        if confirmation != KILL_SWITCH_RESET_TOKEN:
            raise KillSwitchActiveError(
                "Kill switch deactivation refused: confirmation token required "
                f"('{KILL_SWITCH_RESET_TOKEN}')"
            )
        if not self._kill_switch_rule.is_active:
            return

        if KillSwitchDomain.DAILY_LOSS in (
            components or list(self._kill_switch_rule.active_domains)
        ) and self.daily_loss_limit_exceeded():
            raise KillSwitchActiveError(
                "Cannot clear daily_loss kill switch: daily loss limit is still breached"
            )

        if (
            KillSwitchDomain.MARKET_DATA in (
                components or list(self._kill_switch_rule.active_domains)
            )
            and self._circuit_breaker_rule is not None
            and self._circuit_breaker_rule.tripped
        ):
            raise KillSwitchActiveError(
                "Cannot clear market_data kill switch: circuit breaker breach is still active"
            )

        if components:
            unknown = [d for d in components if d not in KillSwitchDomain.KNOWN]
            if unknown:
                raise KillSwitchActiveError(f"Unknown kill switch domain: {', '.join(unknown)}")
            for domain in components:
                self._kill_switch_rule.deactivate(domain=domain)
        else:
            self._kill_switch_rule.deactivate(domain=None)

        if self._on_change is not None:
            self._on_change()

        self._audit.record(
            event_type="kill_switch_deactivated",
            request_id=self._request_id,
            reason=reason,
            components=",".join(components) if components else "all",
        )

        logger.info(
            "Kill switch deactivated",
            reason=reason,
            components=",".join(components) if components else "all",
            run_id=self._run_id,
        )

    def _auto_activate_daily_loss_kill(self) -> None:
        """Fail-closed auto-kill: halt trading when the daily loss limit is breached.

        Idempotent: once the ``daily_loss`` domain is tripped it stays tripped
        (even if PnL later recovers) until an operator deliberately resumes.
        """
        if self._kill_switch_rule is None or self._daily_loss_rule is None:
            return
        if KillSwitchDomain.DAILY_LOSS in self._kill_switch_rule.active_domains:
            return
        if not self.daily_loss_limit_exceeded():
            return
        self.activate_kill_switch(
            reason=(
                "DAILY_LOSS_KILL auto-activated: daily realized loss "
                f"{self._daily_loss_rule.daily_realized_pnl:.0f} exceeds configured "
                f"limit ({self._config.risk.max_daily_loss_pct}%)"
            ),
            severity=KillSeverity.HIGH,
            components=[KillSwitchDomain.DAILY_LOSS],
        )

    def _auto_activate_circuit_breaker_kill(self) -> None:
        """Fail-closed auto-kill: latch the MARKET_DATA domain on a breaker breach.

        Idempotent: once the ``market_data`` domain is tripped it stays tripped
        (even if price recovers) until an operator deliberately resumes.
        """
        if self._kill_switch_rule is None or self._circuit_breaker_rule is None:
            return
        if KillSwitchDomain.MARKET_DATA in self._kill_switch_rule.active_domains:
            return
        if not self._circuit_breaker_rule.tripped:
            return
        self.activate_kill_switch(
            reason=(
                "CIRCUIT_BREAKER_KILL auto-activated: "
                f"price fell >= {self._config.risk.circuit_breaker_drop_pct}% below "
                f"session open ({self._circuit_breaker_rule.tripped_reason})"
            ),
            severity=KillSeverity.HIGH,
            components=[KillSwitchDomain.MARKET_DATA],
        )

    def update_circuit_breaker_reference(
        self,
        instrument: str,
        session_date: datetime.date,
        open_price: float,
    ) -> None:
        """Arm/refresh the session-open baseline used by the circuit breaker.

        Called by the runtime once per session from the intraday candles it
        already fetches (the first intraday candle's open). Re-arming with a
        new session date resets the detector for that instrument.
        """
        if self._circuit_breaker_rule is not None:
            self._circuit_breaker_rule.set_session_open(instrument, session_date, open_price)

    def _dispatch_alert(self, event: KillSwitchEvent) -> None:
        """Route a kill-switch alert to the configured callback, never blocking the kill."""
        if self._on_alert is None:
            return
        try:
            self._on_alert(event)
        except Exception:
            logger.exception(
                "Kill switch alert handler failed (kill state unchanged)",
                run_id=self._run_id,
            )

    # ------------------------------------------------------------------
    # Event bus wiring
    # ------------------------------------------------------------------

    def subscribe_to(self, event_bus: EventBus) -> None:
        """Subscribe to SignalEvent on the event bus."""
        event_bus.subscribe(SignalEvent, self._on_signal_event)

    def _on_signal_event(self, event: BaseEvent) -> None:
        if isinstance(event, SignalEvent):
            self.evaluate(event)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def export_state(self) -> RiskState:
        """Export the current risk-engine state as a ``RiskState`` model for persistence.

        Returns a snapshot of kill-switch, daily-loss, cooldown, and drawdown
        state that can be restored on a process restart.
        """
        # Kill switch
        kill_switch_active = False
        kill_switch_reason = ""
        kill_switches: dict[str, str] = {}
        if self._kill_switch_rule is not None:
            kill_switch_active = self._kill_switch_rule.is_active
            kill_switch_reason = self._kill_switch_rule.reason
            kill_switches = self._kill_switch_rule.switches

        # Daily loss rule
        daily_realized_pnl = 0.0
        daily_loss_date: datetime.date | None = None
        if self._daily_loss_rule is not None:
            daily_realized_pnl = self._daily_loss_rule.daily_realized_pnl
            daily_loss_date = self._daily_loss_rule.daily_date

        # Cooldown rule
        cooldown_last_loss_time: datetime.datetime | None = None
        if self._cooldown_rule is not None:
            cooldown_last_loss_time = self._cooldown_rule.last_loss_time

        # Drawdown rule
        drawdown_peak_value = 0.0
        if self._drawdown_rule is not None:
            drawdown_peak_value = self._drawdown_rule.peak_value

        # Circuit breaker rule
        circuit_breaker_tripped = False
        circuit_breaker_reason = ""
        circuit_breaker_session_date: datetime.date | None = None
        if self._circuit_breaker_rule is not None:
            circuit_breaker_tripped = self._circuit_breaker_rule.tripped
            circuit_breaker_reason = self._circuit_breaker_rule.tripped_reason
            circuit_breaker_session_date = self._circuit_breaker_rule.tripped_session

        return RiskState(
            kill_switch_active=kill_switch_active,
            kill_switch_reason=kill_switch_reason,
            kill_switches=kill_switches,
            daily_realized_pnl=daily_realized_pnl,
            daily_loss_date=daily_loss_date,
            cooldown_last_loss_time=cooldown_last_loss_time,
            drawdown_peak_value=drawdown_peak_value,
            circuit_breaker_tripped=circuit_breaker_tripped,
            circuit_breaker_reason=circuit_breaker_reason,
            circuit_breaker_session_date=circuit_breaker_session_date,
        )

    def load_state(self, state: RiskState) -> None:
        """Restore the risk-engine state from a ``RiskState`` model.

        This is called after a process restart to recover kill-switch,
        daily-loss, cooldown, and drawdown state so that safety checks
        are not silently lost.
        """
        # Kill switch
        if self._kill_switch_rule is not None:
            self._kill_switch_rule.restore(
                state.kill_switch_active,
                state.kill_switch_reason,
                switches=state.kill_switches,
            )

        # Daily loss rule
        if self._daily_loss_rule is not None:
            self._daily_loss_rule.restore(state.daily_realized_pnl, state.daily_loss_date)

        # Cooldown rule
        if self._cooldown_rule is not None:
            self._cooldown_rule.restore(state.cooldown_last_loss_time)

        # Drawdown rule
        if self._drawdown_rule is not None:
            self._drawdown_rule.restore(state.drawdown_peak_value)

        # Circuit breaker rule
        if self._circuit_breaker_rule is not None:
            self._circuit_breaker_rule.restore(
                state.circuit_breaker_tripped,
                state.circuit_breaker_reason,
                state.circuit_breaker_session_date,
            )

        # Fail-closed: if the persisted daily-loss breach was never auto-killed,
        # trip the daily_loss kill switch now so trading cannot silently resume.
        self._auto_activate_daily_loss_kill()

        # Fail-closed: if the persisted circuit-breaker breach is still tripped
        # but the MARKET_DATA kill switch is not active, re-latch it now.
        self._auto_activate_circuit_breaker_kill()

        if self._on_change is not None:
            self._on_change()

    def _build_risk_snapshot(self, portfolio: Portfolio) -> dict[str, Any]:
        return {
            "total_value": portfolio.total_value,
            "cash": portfolio.cash,
            "total_exposure": portfolio.total_exposure,
            "exposure_pct": portfolio.exposure_pct,
            "total_realized_pnl": portfolio.total_realized_pnl,
            "total_unrealized_pnl": portfolio.total_unrealized_pnl,
            "total_pnl": portfolio.total_pnl,
            "return_pct": portfolio.return_pct,
            "open_positions": len(portfolio.active_positions),
            "kill_switch_active": self.kill_switch_active,
            "kill_switch_reason": self.kill_switch_reason,
            "active_kill_switches": sorted(self.active_kill_switches),
        }

    def record_trade_result(
        self,
        realized_pnl: float,
        timestamp: datetime.datetime | None = None,
    ) -> None:
        """Record a realized PnL so daily-loss and cooldown rules apply live."""
        self._record_trade_result(realized_pnl, timestamp=timestamp)

    def _record_trade_result(
        self,
        realized_pnl: float,
        timestamp: datetime.datetime | None = None,
    ) -> None:
        if self._daily_loss_rule is not None:
            self._daily_loss_rule.record_realized_pnl(realized_pnl)
        if self._consecutive_loss_rule is not None:
            self._consecutive_loss_rule.record_trade_result(realized_pnl)
        if self._max_trades_rule is not None:
            self._max_trades_rule.record_trade(timestamp=timestamp)
        if self._cooldown_rule is not None and realized_pnl < 0:
            self._cooldown_rule.record_loss(timestamp=timestamp)
        self._auto_activate_daily_loss_kill()
        if self._on_change is not None:
            self._on_change()

    def _audit_decision(
        self,
        signal: SignalEvent,
        decision: RiskDecisionEvent,
        portfolio: Portfolio,
    ) -> None:
        self._audit.record(
            event_type="risk_decision",
            request_id=signal.request_id or self._request_id,
            signal_id=signal.event_id,
            strategy_id=signal.strategy_id,
            instrument=signal.instrument,
            signal_action=signal.action.value,
            signal_confidence=signal.confidence,
            signal_quantity=signal.quantity,
            decision=decision.decision.value,
            approved_quantity=decision.approved_quantity,
            reason=decision.reason,
            total_value=portfolio.total_value,
            total_exposure=portfolio.total_exposure,
            drawdown_pct=portfolio.return_pct,
        )
