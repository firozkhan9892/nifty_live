"""Position reconciliation for the execution safety path.

P0-2 introduced the reconciliation *hook* consumed by the pre-trade gate.
P0-5 adds a full broker-vs-local position reconciliation: after a restart the
local portfolio state is NOT authoritative on its own — the broker's position
view is compared against local positions before any new order may execute.

Fail-closed model (every divergence blocks new orders through the gate):
    - exact match               -> reconciled, healthy
    - broker-only position      -> mismatch, blocks
    - local-only position       -> mismatch, blocks
    - quantity mismatch         -> mismatch, blocks
    - side mismatch             -> mismatch, blocks
    - avg-price mismatch        -> mismatch, blocks
    - broker feed unavailable   -> cannot verify, blocks
    - malformed broker response -> cannot verify, blocks
    - incomplete reconciliation -> cannot verify, blocks

Mismatched state is NEVER silently overwritten: the reconciler only reports
discrepancies and the gate keeps new orders blocked until the mismatch is
resolved externally. Every pass emits an auditable ``position_reconciliation``
event (timestamp, status, instruments checked, mismatch info, resolution
status).
"""

from __future__ import annotations

import abc
import datetime
import math
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from alpha.common.utils import utc_now
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.portfolio.models import TradeSide

logger = get_logger(__name__)

# Two floats agree when their relative difference is below REL_TOL or their
# absolute difference is below ABS_TOL. Prices are stored to 2 decimals (INR),
# so 1 paisa is always treated as equal while real mismatches are flagged.
_AVG_PRICE_REL_TOL = 1e-6
_AVG_PRICE_ABS_TOL = 0.01


@dataclass
class BrokerPositionSnapshot:
    """A single position exactly as reported by the broker's authoritative feed."""

    instrument: str
    side: TradeSide
    quantity: int
    avg_entry_price: float


class PositionReconciliationStatus(Enum):
    """Overall verdict of a reconciliation pass (monitoring / persistence / alerting)."""

    CONSISTENT = "CONSISTENT"
    CORRECTED = "CORRECTED"
    MISMATCH = "MISMATCH"
    UNRESOLVED = "UNRESOLVED"
    BROKER_UNAVAILABLE = "BROKER_UNAVAILABLE"


@dataclass
class PositionReconciliationResult:
    """Outcome of a position reconciliation pass.

    ``status`` is the overall verdict:
        - CONSISTENT        local and broker agree
        - CORRECTED         mismatches were found AND local was corrected to broker truth
        - MISMATCH          mismatches found but local could not be safely corrected
        - UNRESOLVED        reconciliation could not complete (incomplete inputs)
        - BROKER_UNAVAILABLE broker feed could not be reached (fail closed)
    """

    reconciled: bool = True
    status: PositionReconciliationStatus = PositionReconciliationStatus.CONSISTENT
    details: str = ""
    discrepancies: list[str] = field(default_factory=list)
    instruments_checked: list[str] = field(default_factory=list)
    checked_at: datetime.datetime = field(default_factory=utc_now)
    resolution_status: str = "ok"
    corrected: list[dict[str, Any]] = field(default_factory=list)
    unexpected_positions: list[dict[str, Any]] = field(default_factory=list)
    missing_positions: list[dict[str, Any]] = field(default_factory=list)
    order_mismatches: list[dict[str, Any]] = field(default_factory=list)
    unresolved_orders: list[str] = field(default_factory=list)


class PositionReconciler(abc.ABC):
    """Compares local portfolio state against the broker's authoritative view."""

    @abc.abstractmethod
    async def reconcile(self) -> PositionReconciliationResult:
        """Return whether the local and broker position state match."""


class NullPositionReconciler(PositionReconciler):
    """No-op reconciler used where no broker position feed is expected.

    Treats local state as authoritative so the healthy paper-trading path is
    not blocked. Kept for back-compat with tests and older wiring; production
    bootstrap uses :class:`BrokerPositionReconciler`.
    """

    async def reconcile(self) -> PositionReconciliationResult:
        return PositionReconciliationResult(
            reconciled=True,
            details="No broker position feed configured; local state authoritative",
        )


class BrokerPositionReconciler(PositionReconciler):
    """Compares broker-reported positions against the local portfolio.

    Fails CLOSED on every uncertain condition: an unavailable or malformed
    broker feed, a missing local portfolio, or any position-level divergence
    (broker-only, local-only, quantity/side/avg-price mismatch) marks the
    reconciliation unhealthy so the pre-trade gate blocks new orders.
    Mismatched state is reported, never overwritten.

    Args:
        broker: BrokerAdapter exposing ``get_positions()``.
        portfolio_service: Source of local portfolio state.
        audit_logger: Audit logger; every pass records a
            ``position_reconciliation`` event.
        run_id: Session run identifier for log correlation.
        request_id: Correlation identifier for audit entries.
    """

    def __init__(
        self,
        broker: Any,
        portfolio_service: Any,
        audit_logger: Any = None,
        run_id: str = "",
        request_id: str = "",
    ) -> None:
        self._broker = broker
        self._portfolio_service = portfolio_service
        self._audit = audit_logger
        self._run_id = run_id
        self._request_id = request_id
        # Last reconciliation result, surfaced to persistence/monitoring.
        self.last_result: PositionReconciliationResult | None = None

    async def reconcile(self) -> PositionReconciliationResult:
        # 1. Broker feed must be present and reachable.
        try:
            broker_positions = await self._broker.get_positions()
        except Exception as exc:  # noqa: BLE001 - any failure fails closed
            logger.warning(
                "Broker position feed unavailable during reconciliation",
                error=str(exc),
                run_id=self._run_id,
            )
            result = PositionReconciliationResult(
                reconciled=False,
                details=f"Broker position feed unavailable: {exc}",
                resolution_status="feed_unavailable",
            )
            self._audit_reconciliation(result)
            return result

        if broker_positions is None:
            result = PositionReconciliationResult(
                reconciled=False,
                details="Broker position feed unavailable",
                resolution_status="feed_unavailable",
            )
            self._audit_reconciliation(result)
            return result

        # 2. The broker response must be well-formed.
        try:
            broker_map = self._normalize_broker_positions(broker_positions)
        except Exception as exc:  # noqa: BLE001 - malformed input fails closed
            logger.warning(
                "Malformed broker position response during reconciliation",
                error=str(exc),
                run_id=self._run_id,
            )
            result = PositionReconciliationResult(
                reconciled=False,
                details=f"Malformed broker position response: {exc}",
                resolution_status="malformed",
            )
            self._audit_reconciliation(result)
            return result

        # 3. Local portfolio state must be available for comparison.
        if self._portfolio_service is None:
            result = PositionReconciliationResult(
                reconciled=False,
                status=PositionReconciliationStatus.UNRESOLVED,
                details="Local portfolio state unavailable; reconciliation incomplete",
                resolution_status="incomplete",
            )
            self._audit_reconciliation(result)
            return result

        local_map: dict[str, tuple[TradeSide, int, float]] = {}
        for position in self._portfolio_service.portfolio.active_positions:
            if position.quantity > 0:
                local_map[position.instrument] = (
                    position.side,
                    position.quantity,
                    position.avg_entry_price,
                )

        # 4. Compare the union of instruments (fail closed, never overwrite).
        discrepancies: list[str] = []
        unexpected_positions: list[dict[str, Any]] = []
        missing_positions: list[dict[str, Any]] = []
        instruments = sorted(set(broker_map) | set(local_map))
        for instrument in instruments:
            broker_pos = broker_map.get(instrument)
            local_pos = local_map.get(instrument)
            if broker_pos is None:
                assert local_pos is not None
                missing_positions.append(
                    {
                        "instrument": instrument,
                        "side": local_pos[0].value,
                        "quantity": local_pos[1],
                        "avg_price": local_pos[2],
                    }
                )
                discrepancies.append(
                    f"local-only position {instrument}: local "
                    f"{self._format_pos(local_pos)} but broker has none"
                )
                continue
            if local_pos is None:
                unexpected_positions.append(
                    {
                        "instrument": instrument,
                        "side": broker_pos.side.value,
                        "quantity": broker_pos.quantity,
                        "avg_price": broker_pos.avg_entry_price,
                    }
                )
                discrepancies.append(
                    f"broker-only position {instrument}: broker "
                    f"{self._format_pos(broker_pos)} but local has none"
                )
                continue
            local_side, local_qty, local_avg = local_pos
            if broker_pos.side != local_side:
                discrepancies.append(
                    f"side mismatch {instrument}: broker {broker_pos.side.value} "
                    f"vs local {local_side.value}"
                )
            if broker_pos.quantity != local_qty:
                discrepancies.append(
                    f"quantity mismatch {instrument}: broker {broker_pos.quantity} "
                    f"vs local {local_qty}"
                )
            if not self._prices_match(broker_pos.avg_entry_price, local_avg):
                discrepancies.append(
                    f"avg-price mismatch {instrument}: broker "
                    f"{broker_pos.avg_entry_price:.2f} vs local {local_avg:.2f}"
                )

        reconciled = not discrepancies
        result = PositionReconciliationResult(
            reconciled=reconciled,
            status=(
                PositionReconciliationStatus.CONSISTENT
                if reconciled
                else PositionReconciliationStatus.MISMATCH
            ),
            details="All positions match broker" if reconciled else "; ".join(discrepancies),
            discrepancies=discrepancies,
            instruments_checked=instruments,
            resolution_status="ok" if reconciled else "unresolved",
            unexpected_positions=unexpected_positions,
            missing_positions=missing_positions,
        )
        self.last_result = result
        self._audit_reconciliation(result)
        return result

    async def reconcile_and_correct(self) -> PositionReconciliationResult:
        """Detect AND apply broker-authoritative corrections to local positions.

        Used by restart recovery and periodic reconciliation. Broker state is
        treated as authoritative: every divergence (local-only, broker-only,
        side/quantity/avg-price mismatch) is corrected on the local portfolio,
        the correction is recorded, and the structured result is returned.

        Fails closed on an unavailable/malformed broker feed (no assumption that
        local is correct, no assumption that positions are zero).
        """
        try:
            broker_positions = await self._broker.get_positions()
        except Exception as exc:  # noqa: BLE001 - any failure fails closed
            logger.warning(
                "Broker position feed unavailable during reconciliation",
                error=str(exc),
                run_id=self._run_id,
            )
            result = PositionReconciliationResult(
                reconciled=False,
                status=PositionReconciliationStatus.BROKER_UNAVAILABLE,
                details=f"Broker position feed unavailable: {exc}",
                resolution_status="feed_unavailable",
            )
            self.last_result = result
            self._audit_reconciliation(result)
            return result

        if broker_positions is None:
            result = PositionReconciliationResult(
                reconciled=False,
                status=PositionReconciliationStatus.BROKER_UNAVAILABLE,
                details="Broker position feed unavailable",
                resolution_status="feed_unavailable",
            )
            self.last_result = result
            self._audit_reconciliation(result)
            return result

        try:
            broker_map = self._normalize_broker_positions(broker_positions)
        except Exception as exc:  # noqa: BLE001 - malformed input fails closed
            logger.warning(
                "Malformed broker position response during reconciliation",
                error=str(exc),
                run_id=self._run_id,
            )
            result = PositionReconciliationResult(
                reconciled=False,
                status=PositionReconciliationStatus.UNRESOLVED,
                details=f"Malformed broker position response: {exc}",
                resolution_status="malformed",
            )
            self.last_result = result
            self._audit_reconciliation(result)
            return result

        if self._portfolio_service is None:
            result = PositionReconciliationResult(
                reconciled=False,
                status=PositionReconciliationStatus.UNRESOLVED,
                details="Local portfolio state unavailable; reconciliation incomplete",
                resolution_status="incomplete",
            )
            self.last_result = result
            self._audit_reconciliation(result)
            return result

        local_map: dict[str, tuple[TradeSide, int, float]] = {}
        for position in self._portfolio_service.portfolio.active_positions:
            if position.quantity > 0:
                local_map[position.instrument] = (
                    position.side,
                    position.quantity,
                    position.avg_entry_price,
                )

        discrepancies: list[str] = []
        unexpected_positions: list[dict[str, Any]] = []
        missing_positions: list[dict[str, Any]] = []
        corrected: list[dict[str, Any]] = []
        instruments = sorted(set(broker_map) | set(local_map))
        for instrument in instruments:
            broker_pos = broker_map.get(instrument)
            local_pos = local_map.get(instrument)
            if broker_pos is None:
                # Local-only -> stale; correct local to zero (broker truth).
                assert local_pos is not None
                missing_positions.append(
                    {
                        "instrument": instrument,
                        "side": local_pos[0].value,
                        "quantity": local_pos[1],
                        "avg_price": local_pos[2],
                    }
                )
                discrepancies.append(
                    f"local-only position {instrument}: correcting local to broker (0)"
                )
                self._portfolio_service.reconcile_to_broker(
                    instrument, local_pos[0], 0, local_pos[2]
                )
                corrected.append(
                    {
                        "instrument": instrument,
                        "side": local_pos[0].value,
                        "quantity": 0,
                        "avg_price": local_pos[2],
                    }
                )
                continue
            if local_pos is None:
                # Broker-only -> unexpected; create local position from broker.
                unexpected_positions.append(
                    {
                        "instrument": instrument,
                        "side": broker_pos.side.value,
                        "quantity": broker_pos.quantity,
                        "avg_price": broker_pos.avg_entry_price,
                    }
                )
                discrepancies.append(
                    f"broker-only position {instrument}: correcting local to broker "
                    f"{self._format_pos(broker_pos)}"
                )
                self._portfolio_service.reconcile_to_broker(
                    instrument,
                    broker_pos.side,
                    broker_pos.quantity,
                    broker_pos.avg_entry_price,
                )
                corrected.append(
                    {
                        "instrument": instrument,
                        "side": broker_pos.side.value,
                        "quantity": broker_pos.quantity,
                        "avg_price": broker_pos.avg_entry_price,
                    }
                )
                continue
            local_side, local_qty, local_avg = local_pos
            if (
                broker_pos.side != local_side
                or broker_pos.quantity != local_qty
                or not self._prices_match(broker_pos.avg_entry_price, local_avg)
            ):
                discrepancies.append(
                    f"mismatch {instrument}: correcting local to broker "
                    f"{self._format_pos(broker_pos)} (was "
                    f"{self._format_pos((local_side, local_qty, local_avg))})"
                )
                self._portfolio_service.reconcile_to_broker(
                    instrument,
                    broker_pos.side,
                    broker_pos.quantity,
                    broker_pos.avg_entry_price,
                )
                corrected.append(
                    {
                        "instrument": instrument,
                        "side": broker_pos.side.value,
                        "quantity": broker_pos.quantity,
                        "avg_price": broker_pos.avg_entry_price,
                    }
                )

        reconciled = not discrepancies
        if reconciled:
            status = PositionReconciliationStatus.CONSISTENT
        elif corrected:
            status = PositionReconciliationStatus.CORRECTED
        else:
            status = PositionReconciliationStatus.MISMATCH
        result = PositionReconciliationResult(
            reconciled=reconciled,
            status=status,
            details="All positions match broker" if reconciled else "; ".join(discrepancies),
            discrepancies=discrepancies,
            instruments_checked=instruments,
            resolution_status="ok" if reconciled else "unresolved",
            corrected=corrected,
            unexpected_positions=unexpected_positions,
            missing_positions=missing_positions,
        )
        self.last_result = result
        self._audit_reconciliation(result)
        return result

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _normalize_broker_positions(
        positions: list[Any],
    ) -> dict[str, BrokerPositionSnapshot]:
        """Validate and index the broker position feed.

        Raises:
            ValueError: if the feed is not a list or any entry is malformed.
        """
        if not isinstance(positions, list):
            raise ValueError(
                f"expected a list of positions, got {type(positions).__name__}"
            )
        normalized: dict[str, BrokerPositionSnapshot] = {}
        for idx, entry in enumerate(positions):
            if not isinstance(entry, BrokerPositionSnapshot):
                raise ValueError(
                    f"entry {idx} is not a BrokerPositionSnapshot "
                    f"({type(entry).__name__})"
                )
            if not entry.instrument:
                raise ValueError(f"entry {idx} has an empty instrument")
            if entry.quantity <= 0:
                raise ValueError(
                    f"entry {idx} has non-positive quantity {entry.quantity}"
                )
            if entry.avg_entry_price < 0:
                raise ValueError(
                    f"entry {idx} has negative avg price {entry.avg_entry_price}"
                )
            if not isinstance(entry.side, TradeSide):
                raise ValueError(f"entry {idx} has invalid side {entry.side!r}")
            if entry.instrument in normalized:
                raise ValueError(f"duplicate instrument {entry.instrument}")
            normalized[entry.instrument] = entry
        return normalized

    @staticmethod
    def _prices_match(a: float, b: float) -> bool:
        return math.isclose(
            a,
            b,
            rel_tol=_AVG_PRICE_REL_TOL,
            abs_tol=_AVG_PRICE_ABS_TOL,
        )

    @staticmethod
    def _format_pos(
        pos: tuple[TradeSide, int, float] | BrokerPositionSnapshot,
    ) -> str:
        if isinstance(pos, BrokerPositionSnapshot):
            return f"{pos.side.value} {pos.quantity} @ {pos.avg_entry_price:.2f}"
        side, quantity, avg_price = pos
        return f"{side.value} {quantity} @ {avg_price:.2f}"

    def _audit_reconciliation(self, result: PositionReconciliationResult) -> None:
        try:
            self._audit.record(
                event_type="position_reconciliation",
                request_id=self._request_id,
                run_id=self._run_id,
                status="ok" if result.reconciled else "failed",
                resolution_status=result.resolution_status,
                instruments_checked=list(result.instruments_checked),
                discrepancies=list(result.discrepancies),
                details=result.details,
            )
        except Exception:  # noqa: BLE001 - auditing must never break trading
            logger.exception(
                "Failed to audit position reconciliation",
                run_id=self._run_id,
            )
