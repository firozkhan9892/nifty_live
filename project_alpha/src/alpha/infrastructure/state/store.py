"""Persistent safety state store for P0-6 — atomic writes + fail-closed load."""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from alpha.infrastructure.state.errors import StateCorruptionError
from alpha.infrastructure.state.snapshot import (
    BrokerPositionState,
    SafetyStateSnapshot,
    utc_now_dt,
)


def atomic_write_text(path: Path, text: str) -> None:
    """Write *text* to *path* atomically via temp-file + rename + fsync.

    The temp file is created in the same directory as *path* so that
    ``os.replace`` is atomic on the filesystem.  If anything fails the temp
    file is cleaned up and the exception propagates.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=path.name + ".", suffix=".tmp"
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, path)
    except BaseException:
        # Best-effort cleanup of the temp file; don't let cleanup failures
        # mask the original error.
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


class StateStore:
    """Load / save / validate the safety state snapshot across process restarts.

    The snapshot contains portfolio state, risk-counter state, broker positions
    (paper only), and the last reconciliation result.  A missing or corrupt
    snapshot causes ``load()`` to raise ``StateCorruptionError`` — the caller
    must block execution rather than silently reset state.

    Args:
        state_dir: Directory under which ``safety_state.json`` is stored.
            Defaults to ``"data/state"``.
    """

    def __init__(self, state_dir: str = "data/state") -> None:
        self._state_dir = Path(state_dir)
        self._snapshot_path = self._state_dir / "safety_state.json"

    # ------------------------------------------------------------------
    # Path helpers
    # ------------------------------------------------------------------

    @property
    def snapshot_path(self) -> Path:
        return self._snapshot_path

    def exists(self) -> bool:
        return self._snapshot_path.exists()

    # ------------------------------------------------------------------
    # Load / validate — raises StateCorruptionError on any issue
    # ------------------------------------------------------------------

    def load(self) -> SafetyStateSnapshot:
        """Load and validate the safety state snapshot.

        Returns:
            A validated ``SafetyStateSnapshot``.

        Raises:
            StateCorruptionError: If the file is missing, not valid JSON, has
                an unsupported schema version, or is missing required sections.
        """
        if not self._snapshot_path.exists():
            # No prior snapshot — the process starts fresh.  Return a
            # minimal valid snapshot rather than raising, so that the
            # caller can decide whether to start with empty state.
            # (The bootstrap code explicitly checks ``load()`` return and
            # handles ``None`` / ``StateCorruptionError`` itself.)
            raise StateCorruptionError(
                f"Safety state snapshot not found at {self._snapshot_path}; "
                "no prior state to recover from. "
                "Use a fresh start or restore from backup."
            )

        try:
            text = self._snapshot_path.read_text(encoding="utf-8")
        except OSError as exc:
            raise StateCorruptionError(
                f"cannot read safety state file {self._snapshot_path}: {exc}"
            ) from exc

        try:
            data = json.loads(text)
        except ValueError as exc:
            raise StateCorruptionError(
                f"{self._snapshot_path}: is not valid JSON: {exc}"
            ) from exc

        if not isinstance(data, dict):
            raise StateCorruptionError(
                f"{self._snapshot_path}: top-level value must be an object, "
                f"got {data!r}"
            )

        # Schema version guard — future-proofing: only version==1 is accepted.
        version = data.get("version")
        if version != 1:
            raise StateCorruptionError(
                f"{self._snapshot_path}: unsupported snapshot version "
                f"{version!r}; expected 1"
            )

        # Required sections must be present.
        for section in ("portfolio", "risk"):
            if section not in data:
                raise StateCorruptionError(
                    f"{self._snapshot_path}: missing required section '{section}'"
                )

        # Validate / coerce via the pydantic model; any ValidationError is
        # treated as corruption because the snapshot structure cannot be trusted.
        try:
            return SafetyStateSnapshot.model_validate(data)  # type: ignore[arg-type]
        except Exception as exc:
            raise StateCorruptionError(
                f"{self._snapshot_path}: invalid snapshot payload: {exc}"
            ) from exc

    # ------------------------------------------------------------------
    # Atomic save — always writes a complete, valid snapshot
    # ------------------------------------------------------------------

    def save(self, snapshot: SafetyStateSnapshot) -> None:
        """Atomically persist the given safety state snapshot.

        The write uses a temp file + ``os.replace`` so that a power loss or
        signal never leaves a partially-written or corrupt file.

        Args:
            snapshot: The ``SafetyStateSnapshot`` to persist.
        """
        text = snapshot.model_dump_json(indent=2, exclude_none=True)
        atomic_write_text(self._snapshot_path, text)

    # ------------------------------------------------------------------
    # Ordered fields — also used by the persister to build a snapshot
    # ------------------------------------------------------------------

    @staticmethod
    def _portfolio_to_snapshot(portfolio: Any) -> dict[str, Any]:
        """Extract portfolio-relevant fields for the snapshot."""
        if portfolio is None:
            from alpha.portfolio.models import Portfolio

            portfolio = Portfolio()
        return {
            "initial_capital": portfolio.initial_capital,
            "cash": portfolio.cash,
            "positions": {
                pid: {
                    "instrument": p.instrument,
                    "side": p.side.value,
                    "quantity": p.quantity,
                    "avg_entry_price": p.avg_entry_price,
                    "status": p.status.value,
                    "trades": [
                        {
                            "trade_id": t.trade_id,
                            "instrument": t.instrument,
                            "side": t.side.value,
                            "quantity": t.quantity,
                            "price": t.price,
                            "timestamp": t.timestamp.isoformat()
                            if hasattr(t, "timestamp") and t.timestamp is not None
                            else "",
                            "strategy_id": t.strategy_id,
                            "commission": t.commission,
                            "metadata": t.metadata,
                        }
                        for t in p.trades
                    ],
                    "strategy_id": p.strategy_id,
                    "opened_at": p.opened_at.isoformat()
                    if hasattr(p, "opened_at") and p.opened_at is not None
                    else "",
                    "closed_at": p.closed_at.isoformat()
                    if hasattr(p, "closed_at") and p.closed_at is not None
                    else "",
                }
                for pid, p in portfolio.positions.items()
            },
            "strategy_positions": {
                sid: [pid for pid in pids if pid in portfolio.positions]
                for sid, pids in portfolio.strategy_positions.items()
            },
        }

    @staticmethod
    def _broker_positions_to_snapshot(
        broker_positions: list[BrokerPositionState],
    ) -> list[dict[str, Any]]:
        """Convert BrokerPositionState entries to serialisable dicts."""
        return [
            {
                "instrument": pos.instrument,
                "side": pos.side.value,
                "quantity": pos.quantity,
                "avg_entry_price": pos.avg_entry_price,
            }
            for pos in broker_positions
        ]

    @staticmethod
    def _risk_state_to_snapshot(risk: Any) -> dict[str, Any]:
        """Extract risk-relevant fields for the snapshot."""
        if risk is None:
            from alpha.infrastructure.state.snapshot import RiskState

            risk = RiskState()
        return {
            "kill_switch_active": risk.kill_switch_active,
            "kill_switch_reason": risk.kill_switch_reason,
            "kill_switches": dict(getattr(risk, "kill_switches", {}) or {}),
            "daily_realized_pnl": risk.daily_realized_pnl,
            "daily_loss_date": risk.daily_loss_date.isoformat()
            if risk.daily_loss_date is not None
            else None,
            "cooldown_last_loss_time": (
                risk.cooldown_last_loss_time.isoformat()
                if risk.cooldown_last_loss_time is not None
                else None
            ),
            "drawdown_peak_value": risk.drawdown_peak_value,
        }

    @staticmethod
    def _reconcile_state_to_snapshot(
        reconcile: Any,
    ) -> dict[str, Any]:
        """Extract reconcile-relevant fields for the snapshot."""
        if reconcile is None:
            from alpha.infrastructure.state.snapshot import ReconcileState

            reconcile = ReconcileState()
        return {
            "last_status": reconcile.last_status,
            "resolution_status": reconcile.resolution_status,
            "instruments_checked": list(reconcile.instruments_checked),
            "discrepancies": list(reconcile.discrepancies),
            "details": reconcile.details,
            "checked_at": (
                reconcile.checked_at.isoformat() if reconcile.checked_at else None
            ),
        }

    def build_snapshot_from_components(
        self,
        portfolio: Any,
        risk: Any,
        broker_positions: list[Any] | None = None,
        reconcile: Any | None = None,
    ) -> SafetyStateSnapshot:
        """Convenience: build a ``SafetyStateSnapshot`` from runtime objects.

        Used by ``SafetyStatePersister``.  All arguments are the live objects
        from the currently running process; the resulting snapshot is ready for
        ``self.save()``.
        """
        from alpha.infrastructure.state.snapshot import (
            BrokerPositionState,
            ReconcileState,
            RiskState,
            SafetyStateSnapshot,
        )
        from alpha.portfolio.models import Portfolio

        # Portfolio
        portfolio_dict = self._portfolio_to_snapshot(portfolio)
        # We need a Portfolio model instance; model_validate reconstructs.
        portfolio_model = Portfolio.model_validate(portfolio_dict)

        # Risk state
        risk_dict = self._risk_state_to_snapshot(risk)
        risk_model = RiskState.model_validate(risk_dict)

        # Broker positions
        bp_list: list[BrokerPositionState] = []
        if broker_positions is not None:
            for bp in broker_positions:
                bp_list.append(
                    BrokerPositionState(
                        instrument=bp.instrument,
                        side=bp.side,
                        quantity=bp.quantity,
                        avg_entry_price=bp.avg_entry_price,
                    )
                )

        # Reconcile state
        recon_dict = self._reconcile_state_to_snapshot(reconcile)
        reconcile_model = ReconcileState.model_validate(recon_dict)

        return SafetyStateSnapshot(
            version=1,
            saved_at=utc_now_dt(),
            portfolio=portfolio_model,
            risk=risk_model,
            broker_positions=bp_list,
            reconciliation=reconcile_model,
        )
