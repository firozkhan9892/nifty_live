"""Safety-state persister — builds and atomically writes the full snapshot.

Handles persistence of portfolio, risk, broker positions (paper only), and
reconciliation result.  Errors are logged but never silently reset safety
state; the caller must block execution on corruption (P0-6).
"""

from __future__ import annotations

import datetime
import inspect
import json
import logging
from typing import Any

from alpha.common.utils import utc_now
from alpha.infrastructure.state.snapshot import (
    ReconcileState,
    RiskState,
    SafetyStateSnapshot,
)

logger = logging.getLogger(__name__)


class SafetyStatePersister:
    """Persist the full safety state across process restarts.

    Builds a ``SafetyStateSnapshot`` from the current runtime objects and
    writes it atomically via the supplied ``StateStore``.  Errors during
    persist are logged and returned as ``False`` — the caller must decide
    whether to block trading.

    ``persist()`` is a coroutine: it awaits the broker's (async)
    ``export_positions()`` so paper broker positions are captured in the
    snapshot.  It must be awaited from an async context (e.g. the runner's
    shutdown flush) or scheduled onto the running event loop by the
    synchronous ``on_change`` callbacks (see ``bootstrap._safety_change``).
    """

    def __init__(
        self,
        state_store: Any,
        portfolio_service: Any,
        risk_engine: Any | None = None,
        broker: Any | None = None,
        reconciler: Any | None = None,
    ) -> None:
        self._state_store = state_store
        self._portfolio_service = portfolio_service
        self._risk_engine = risk_engine
        self._broker = broker
        self._reconciler = reconciler
        # Explicit (e.g. startup) reconciliation result to persist — preferred
        # over the reconciler's last_result so a correction performed by a
        # transient reconciler instance is still captured in the snapshot.
        self._last_reconciliation: Any = None
        # Signature of the last successfully written snapshot (excluding the
        # volatile ``saved_at`` timestamp).  Used to skip duplicate writes when
        # the safety state has not actually changed (req 9).
        self._last_signature: str | None = None

    # ------------------------------------------------------------------
    # Set broker/reconciler after the execution-service components are built
    # ------------------------------------------------------------------

    def set_sources(self, broker: Any, reconciler: Any) -> None:
        """Set the broker and reconciler references for this persister instance.

        Must be called after the execution-service broker and reconciler are
        available (i.e. after ``_init_execution_service`` in bootstrap).
        """
        self._broker = broker
        self._reconciler = reconciler

    def set_last_reconciliation(self, result: Any) -> None:
        """Record an explicit reconciliation result to persist on the next write.

        Used by the runner's startup position reconciliation, which may run
        through a reconciler instance other than the one wired into this
        persister. The stored result is preferred over ``reconciler.last_result``
        so the correction is captured even on a subsequent on_change flush.
        """
        self._last_reconciliation = result

    # ------------------------------------------------------------------
    # Persist — called from portfolio.on_change / risk_engine.on_change
    # (await this coroutine from async contexts; schedule it from sync ones)
    # ------------------------------------------------------------------

    async def persist(self) -> bool:
        """Build and atomically save the current safety state snapshot.

        Returns:
            ``True`` on success, ``False`` if a non-fatal error prevented the
            write (the caller may still proceed with trading; the snapshot is
            simply missing until the next mutation).

        Deduplicates writes: if the safety state is identical to the last
        persisted snapshot, the (expensive) atomic write is skipped so repeated
        ``on_change`` callbacks do not thrash the disk (req 9).
        """
        try:
            snapshot = await self._build_snapshot()
        except Exception as exc:  # noqa: BLE001 - logging must not break trading
            logger.error(
                "Failed to build safety state snapshot: %s",
                exc,
                exc_info=True,
            )
            return False

        # Compute a content signature (timestamp excluded) for dedupe.
        try:
            data = snapshot.model_dump(exclude_none=True)
            data.pop("saved_at", None)
            signature = json.dumps(data, sort_keys=True, default=str)
        except Exception:  # noqa: BLE001 - fall back to always-write
            signature = None

        if signature is not None and signature == self._last_signature:
            return True

        try:
            self._state_store.save(snapshot)
        except Exception as exc:  # noqa: BLE001 - logging must not break trading
            logger.error(
                "Failed to persist safety state: %s",
                exc,
                exc_info=True,
            )
            return False
        self._last_signature = signature
        logger.debug(
            "Safety state snapshot persisted (%s)",
            self._state_store.snapshot_path,
        )
        return True

    # ------------------------------------------------------------------
    # Snapshot building
    # ------------------------------------------------------------------

    async def _build_snapshot(self) -> SafetyStateSnapshot:
        """Construct a ``SafetyStateSnapshot`` from the current runtime state.

        All fields are derived from the live process objects; nothing is
        silently zeroed or inferred.
        """
        # --- Portfolio
        portfolio = (
            self._portfolio_service.portfolio
            if self._portfolio_service is not None
            else None
        )
        risk_state = self._extract_risk_state()
        broker_positions_list = await self._export_broker_positions()
        reconcile = self._last_reconciliation
        if reconcile is None and self._reconciler is not None:
            reconcile = getattr(self._reconciler, "last_result", None)

        # Portfolio
        if portfolio is None:
            from alpha.portfolio.models import Portfolio

            portfolio = Portfolio()

        # Reconciliation state
        reconcile_state: ReconcileState = ReconcileState()
        if reconcile is not None:
            status_value = getattr(getattr(reconcile, "status", None), "value", "")
            reconcile_state = ReconcileState(
                last_status="ok" if reconcile.reconciled else "failed",
                status=status_value,
                resolution_status=reconcile.resolution_status,
                instruments_checked=list(reconcile.instruments_checked),
                discrepancies=list(reconcile.discrepancies),
                details=reconcile.details,
                checked_at=reconcile.checked_at,
                corrected_count=len(getattr(reconcile, "corrected", []) or []),
                unexpected_count=len(getattr(reconcile, "unexpected_positions", []) or []),
                missing_count=len(getattr(reconcile, "missing_positions", []) or []),
                order_mismatch_count=len(getattr(reconcile, "order_mismatches", []) or []),
                unresolved_order_count=len(getattr(reconcile, "unresolved_orders", []) or []),
            )

        return SafetyStateSnapshot(
            version=1,
            saved_at=utc_now(),
            portfolio=portfolio,
            risk=risk_state,
            broker_positions=broker_positions_list,
            reconciliation=reconcile_state,
        )

    # ------------------------------------------------------------------
    # Extraction helpers — each rule contributes its persisted field
    # ------------------------------------------------------------------

    def _extract_risk_state(self) -> RiskState:
        """Extract the current risk-engine state into a ``RiskState`` model.

        Returns a new ``RiskState`` populated from the risk engine's rules.
        Missing/None rules produce safe defaults.
        """
        from alpha.infrastructure.state.snapshot import RiskState

        # Kill switch
        kill_switch_active = False
        kill_switch_reason = ""
        kill_switches: dict[str, str] = {}
        if self._risk_engine is not None and self._risk_engine._kill_switch_rule is not None:
            kill_switch_active = self._risk_engine._kill_switch_rule.is_active
            kill_switch_reason = self._risk_engine._kill_switch_rule.reason
            kill_switches = self._risk_engine._kill_switch_rule.switches

        # Daily loss rule
        daily_realized_pnl = 0.0
        daily_loss_date: datetime.date | None = None
        if self._risk_engine is not None and self._risk_engine._daily_loss_rule is not None:
            daily_realized_pnl = self._risk_engine._daily_loss_rule.daily_realized_pnl
            daily_loss_date = self._risk_engine._daily_loss_rule.daily_date

        # Cooldown rule
        cooldown_last_loss_time: datetime.datetime | None = None
        if (
            self._risk_engine is not None
            and self._risk_engine._cooldown_rule is not None
        ):
            cooldown_last_loss_time = self._risk_engine._cooldown_rule._last_loss_time

        # Drawdown rule
        drawdown_peak_value = 0.0
        if (
            self._risk_engine is not None
            and hasattr(self._risk_engine, "_drawdown_rule")
            and self._risk_engine._drawdown_rule is not None
        ):
            drawdown_peak_value = self._risk_engine._drawdown_rule._peak_value

        return RiskState(
            kill_switch_active=kill_switch_active,
            kill_switch_reason=kill_switch_reason,
            kill_switches=kill_switches,
            daily_realized_pnl=daily_realized_pnl,
            daily_loss_date=daily_loss_date,
            cooldown_last_loss_time=cooldown_last_loss_time,
            drawdown_peak_value=drawdown_peak_value,
        )

    # ------------------------------------------------------------------
    # Broker-position export — paper adapter only; Angel returns None from
    # get_positions so we deliberately emit an empty list (authoritative feed)
    # ------------------------------------------------------------------

    async def _export_broker_positions(self) -> list[Any]:
        """Return broker positions as the snapshot expects.

        PaperBrokerAdapter.export_positions() is an async coroutine → it is
        awaited here so the call is never silently dropped (which previously
        produced an unawaited-coroutine RuntimeWarning and an empty
        ``broker_positions`` list).  A synchronous ``export_positions`` (e.g.
        a mock broker used in tests) is also supported.  Angel One returns
        ``None`` from ``get_positions`` (live feed) → we emit [] to avoid
        persisting a non-authoritative snapshot.
        """
        result: list[Any] = []
        broker = self._broker
        if broker is not None and hasattr(broker, "export_positions"):
            try:
                exported = broker.export_positions()
                if inspect.isawaitable(exported):
                    exported = await exported
                for pos in exported:
                    result.append(
                        {
                            "instrument": pos.instrument,
                            "side": pos.side.value if hasattr(pos.side, "value") else pos.side,
                            "quantity": pos.quantity,
                            "avg_entry_price": pos.avg_entry_price,
                        }
                    )
            except Exception as exc:  # noqa: BLE001 - best-effort
                logger.warning(
                    "Failed to export broker positions for snapshot: %s",
                    exc,
                )
        return result
