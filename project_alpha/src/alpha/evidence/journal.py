"""Evidence journal — records the full lifecycle of every generated signal.

The journal persists one ``SignalRecord`` per signal and advances it
through every measurable stage:

    SIGNAL_CREATED → CONFIDENCE_EVALUATED → ACCEPTED / REJECTED
    → RISK_DECISION → ENTRY → POSITION_OPEN → MTM → EXIT
    → REALIZED_PNL → FINAL_OUTCOME

Reliability guarantees:
    - The journal is strictly additive (JSONL append + update-by-id).
    - Journal methods are exception-safe: a persistence failure is logged
      and never breaks the trading flow (``record()`` returns normally).
    - Restart idempotency: stage recording is deduplicated by
      (signal_id, stage), so replaying a lifecycle after a restart never
      corrupts or duplicates an existing record.
    - Incomplete trades (open with no exit) are finalized as incomplete
      after a configurable timeout.

Observability: every stage is published as a ``SignalLifecycleEvent`` on
the shared event bus and written to the audit log when present.
"""

from __future__ import annotations

from typing import Any

from alpha.analytics.engine import _compute_grade
from alpha.common.events import SignalLifecycleEvent, SignalLifecycleStage
from alpha.common.utils import utc_now
from alpha.evidence.models import (
    EvidenceReport,
    LifecycleEvent,
    MarketRegime,
    RejectionCategory,
    SignalOutcome,
    SignalRecord,
)
from alpha.evidence.regime import IndicatorRegimeDetector, RegimeDetector
from alpha.evidence.storage import EvidenceStore
from alpha.infrastructure.config.models import EvidenceConfig
from alpha.infrastructure.logging.app_logger import get_logger

logger = get_logger(__name__)

_EXACT_REJECTION_CATEGORIES: dict[str, RejectionCategory] = {
    "validation_error": RejectionCategory.VALIDATION_ERROR,
    "neutral_direction": RejectionCategory.VALIDATION_ERROR,
    "zero_quantity": RejectionCategory.VALIDATION_ERROR,
    "confidence_below_threshold": RejectionCategory.CONFIDENCE_BELOW_THRESHOLD,
    "dedup_cooldown": RejectionCategory.DEDUP_COOLDOWN,
}


def categorize_rejection(reason: str | None) -> RejectionCategory:
    """Classify a rejection reason string into a category (record-only)."""
    r = (reason or "").strip().lower()
    if not r:
        return RejectionCategory.UNKNOWN
    exact = _EXACT_REJECTION_CATEGORIES.get(r)
    if exact is not None:
        return exact
    if "confidence" in r:
        return RejectionCategory.CONFIDENCE_BELOW_THRESHOLD
    if "dedup" in r or "cooldown" in r:
        return RejectionCategory.DEDUP_COOLDOWN
    if "validation" in r:
        return RejectionCategory.VALIDATION_ERROR
    if "order" in r or "fill" in r or "broker" in r or "execution" in r:
        return RejectionCategory.EXECUTION_REJECTED
    if (
        "max_" in r or "exposure" in r or "position" in r or "loss" in r
        or "drawdown" in r or "kill" in r or "risk" in r or "cooldown" in r
    ):
        return RejectionCategory.RISK_REJECTED
    if "fail" in r or "error" in r or "exception" in r or "reject" in r:
        return RejectionCategory.SYSTEM_ERROR
    return RejectionCategory.UNKNOWN


def derive_outcome(exit_reason: str, pnl: float) -> SignalOutcome:
    """Derive a signal's final outcome from its exit reason and P&L."""
    reason = (exit_reason or "").lower()
    if "stop_loss" in reason or "stop" in reason:
        return SignalOutcome.LOSS
    if "take_profit" in reason or "target" in reason:
        return SignalOutcome.WIN
    if pnl > 0:
        return SignalOutcome.WIN
    if pnl < 0:
        return SignalOutcome.LOSS
    return SignalOutcome.BREAKEVEN


def calibration_bucket_label(low: float, high: float) -> str:
    """Human label for a confidence bucket [low, high)."""
    if low <= 0:
        return f"Below {int(high)}"
    return f"{int(low)}-{int(high)}"


def assign_calibration_bucket(confidence: float, buckets: list[list[float]]) -> str:
    """Return the calibration bucket label for a confidence value."""
    for low, high in buckets:
        if low <= confidence < high:
            return calibration_bucket_label(low, high)
    if buckets:
        return calibration_bucket_label(buckets[-1][0], buckets[-1][1])
    return ""


class EvidenceJournal:
    """Persists and queries the signal lifecycle evidence journal."""

    def __init__(
        self,
        store: EvidenceStore | None = None,
        event_bus: Any = None,
        audit_logger: Any = None,
        regime_detector: RegimeDetector | None = None,
        config: EvidenceConfig | None = None,
        run_id: str = "",
        request_id: str = "",
        clock: Any = None,
    ) -> None:
        self._config = config or EvidenceConfig()
        self._store = store or EvidenceStore(self._config.journal_dir)
        self._event_bus = event_bus
        self._audit = audit_logger
        self._regime_detector = regime_detector or IndicatorRegimeDetector()
        self._run_id = run_id
        self._request_id = request_id
        self._clock = clock or utc_now

        # In-memory index of open records (outcome still OPEN) — rebuilt at
        # startup so MAE/MFE accumulation survives restarts.
        self._open: dict[str, SignalRecord] = {}
        for rec in self._store.open_records():
            self._open[rec.signal_id] = rec

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def enabled(self) -> bool:
        return bool(self._config.enabled)

    @property
    def store(self) -> EvidenceStore:
        return self._store

    def record_signal_created(
        self,
        signal: Any,
        indicators: dict[str, Any] | None = None,
        timeframe: str = "5m",
        accepted: bool = True,
        rejection_reason: str = "",
    ) -> str:
        """Record SIGNAL_CREATED (+ confidence evaluation and accept/reject).

        Returns the signal_id (the record may be persisted or skipped
        according to config).
        """
        signal_id = getattr(signal, "event_id", "")
        if not self.enabled:
            return signal_id
        if not accepted and not self._config.persist_rejected_signals:
            return signal_id
        try:
            existing = self._store.get(signal_id)
            if existing is not None:
                return signal_id

            confidence = _to_confidence_pct(getattr(signal, "confidence", 0.0))
            now = self._clock()
            record = SignalRecord(
                signal_id=signal_id,
                timestamp=now,
                symbol=getattr(signal, "instrument", ""),
                strategy_id=getattr(signal, "strategy_id", ""),
                action=_action_value(getattr(signal, "action", "")),
                direction=_signal_direction(signal),
                timeframe=timeframe,
                confidence=confidence,
                confidence_grade=_compute_grade(confidence),
                ml_probability=_ml_probability(signal),
                market_regime=self._detect_regime(indicators),
                quantity=getattr(signal, "quantity", 0) or 0,
                calibration_bucket=assign_calibration_bucket(
                    confidence, self._config.calibration_buckets
                ),
                metadata=_flatten_metadata(getattr(signal, "metadata", {})),
            )
            self._add_stage(record, SignalLifecycleStage.SIGNAL_CREATED, {"timeframe": timeframe})
            self._add_stage(
                record,
                SignalLifecycleStage.CONFIDENCE_EVALUATED,
                {"confidence": confidence, "grade": record.confidence_grade},
            )
            if accepted:
                self._add_stage(record, SignalLifecycleStage.ACCEPTED, {})
            else:
                self._apply_rejection(
                    record, rejection_reason or getattr(signal, "rejection_reason", ""),
                    finalize=True,
                )
            self._store.save(record)
            self._open[signal_id] = record
            self._publish_and_audit(record, SignalLifecycleStage.SIGNAL_CREATED)
            return signal_id
        except Exception:
            logger.exception("Evidence journal: failed to record signal creation", signal_id=signal_id)
            return signal_id

    def record_risk_decision(self, signal_id: str, decision: Any) -> None:
        """Record the risk engine decision for an accepted signal."""
        if not self.enabled:
            return
        try:
            record = self._load(signal_id)
            if record is None:
                return
            decision_value = getattr(getattr(decision, "decision", ""), "value", "")
            reason = getattr(decision, "reason", "")
            record.risk_decision = decision_value or str(getattr(decision, "decision", ""))
            record.risk_reason = reason
            self._add_stage(
                record, SignalLifecycleStage.RISK_DECISION,
                {"decision": record.risk_decision, "reason": reason},
            )
            if decision_value == "REJECTED":
                self._apply_rejection(
                    record, reason or "Risk engine rejected signal",
                    category=RejectionCategory.RISK_REJECTED,
                    finalize=True,
                )
            self._persist(record)
            self._publish_and_audit(record, SignalLifecycleStage.RISK_DECISION)
        except Exception:
            logger.exception("Evidence journal: failed to record risk decision", signal_id=signal_id)

    def record_execution_rejected(self, signal_id: str, reason: str = "") -> None:
        """Record that an accepted signal failed to execute (order rejected)."""
        if not self.enabled:
            return
        try:
            record = self._load(signal_id)
            if record is None:
                return
            self._apply_rejection(
                record, reason or "Execution service did not return a fill",
                category=categorize_rejection(reason),
                finalize=True,
            )
            self._persist(record)
            self._publish_and_audit(record, SignalLifecycleStage.REJECTED)
        except Exception:
            logger.exception("Evidence journal: failed to record execution rejection", signal_id=signal_id)

    def record_market_data(self, instrument: str, evidence: dict[str, Any] | None = None) -> None:
        """Record a market-data evidence entry for the EvidenceEngine.

        The entry carries market source, market/received/decision timestamps,
        latency, timeframe, candle completion, and data quality.  Reuses the
        journal store (thread-safe JSONL append) and never touches signal
        lifecycle state.
        """
        if not self.enabled:
            return
        try:
            evidence = dict(evidence or {})
            entry = {
                "kind": "market_data",
                "timestamp": self._clock().isoformat(),
                "instrument": instrument,
                "run_id": self._run_id,
                "request_id": self._request_id,
                **evidence,
            }
            self._store.append_market_data(entry)
        except Exception:
            logger.exception(
                "Evidence journal: failed to record market data evidence",
                instrument=instrument,
            )

    def record_entry(
        self,
        signal_id: str,
        entry_price: float,
        quantity: int,
        stop_loss: float | None = None,
        target1: float | None = None,
        target2: float | None = None,
        target3: float | None = None,
        analytics_trade_id: str = "",
        commission: float = 0.0,
    ) -> None:
        """Record ENTRY + POSITION_OPEN for an executed signal."""
        if not self.enabled:
            return
        try:
            record = self._load(signal_id)
            if record is None or record.entry_time is not None:
                return
            record.entry_price = entry_price
            record.entry_time = self._clock()
            record.stop_loss = stop_loss
            record.target1 = target1
            record.target2 = target2
            record.target3 = target3
            record.quantity = quantity
            record.commission = commission
            record.analytics_trade_id = analytics_trade_id
            self._add_stage(
                record, SignalLifecycleStage.ENTRY,
                {"price": entry_price, "quantity": quantity},
            )
            self._add_stage(record, SignalLifecycleStage.POSITION_OPEN, {})
            self._persist(record)
            self._open[signal_id] = record
            self._publish_and_audit(record, SignalLifecycleStage.ENTRY)
        except Exception:
            logger.exception("Evidence journal: failed to record entry", signal_id=signal_id)

    def record_mtm(self, symbol: str, price: float) -> None:
        """Accumulate MAE/MFE for every open record on the given symbol."""
        if not self.enabled:
            return
        try:
            changed: list[SignalRecord] = []
            for record in self._open.values():
                if record.symbol != symbol or record.entry_price is None or record.exit_time is not None:
                    continue
                if record.outcome != SignalOutcome.OPEN:
                    continue
                entry = record.entry_price
                adverse, favorable = _excursion(record.action, entry, price)
                if adverse > record.mae or favorable > record.mfe:
                    record.mae = round(max(record.mae, adverse), 4)
                    record.mfe = round(max(record.mfe, favorable), 4)
                    if entry > 0:
                        record.mae_pct = round(record.mae / entry * 100.0, 4)
                        record.mfe_pct = round(record.mfe / entry * 100.0, 4)
                    changed.append(record)
            if not changed:
                return
            if self._config.persist_mtm_updates:
                for record in changed:
                    self._add_stage(
                        record, SignalLifecycleStage.MTM,
                        {"price": price, "mae": record.mae, "mfe": record.mfe},
                    )
                    self._persist(record)
            for record in changed:
                self._publish_and_audit(record, SignalLifecycleStage.MTM)
        except Exception:
            logger.exception("Evidence journal: failed to record MTM", symbol=symbol)

    def record_exit(
        self,
        signal_id: str,
        exit_price: float,
        exit_reason: str,
        realized_pnl: float = 0.0,
        commission: float = 0.0,
    ) -> None:
        """Record EXIT + REALIZED_PNL + FINAL_OUTCOME for a closed signal."""
        if not self.enabled:
            return
        try:
            record = self._load(signal_id)
            if record is None or record.exit_time is not None:
                return
            now = self._clock()
            record.exit_price = exit_price
            record.exit_time = now
            record.exit_reason = exit_reason
            record.realized_pnl = round(realized_pnl, 2)
            record.commission = round(record.commission + commission, 2)
            if record.entry_time is not None:
                minutes = (now - record.entry_time).total_seconds() / 60.0
                record.holding_duration_minutes = round(minutes, 2)
            if record.entry_price:
                record.pnl_pct = round(realized_pnl / (record.entry_price * record.quantity) * 100.0, 4) \
                    if record.quantity else 0.0
            record.outcome = derive_outcome(exit_reason, realized_pnl)
            self._add_stage(
                record, SignalLifecycleStage.EXIT,
                {"price": exit_price, "reason": exit_reason},
            )
            self._add_stage(
                record, SignalLifecycleStage.REALIZED_PNL,
                {"pnl": record.realized_pnl, "pnl_pct": record.pnl_pct},
            )
            self._add_stage(record, SignalLifecycleStage.FINAL_OUTCOME, {"outcome": record.outcome.value})
            self._persist(record)
            self._open.pop(signal_id, None)
            self._publish_and_audit(record, SignalLifecycleStage.EXIT)
        except Exception:
            logger.exception("Evidence journal: failed to record exit", signal_id=signal_id)

    def finalize_incomplete(self) -> int:
        """Finalize stale open entries as incomplete (missing exit).

        Returns the number of records finalized.
        """
        if not self.enabled:
            return 0
        count = 0
        try:
            now = self._clock()
            timeout = self._config.incomplete_trade_timeout_minutes
            for signal_id in list(self._open.keys()):
                record = self._open.get(signal_id)
                if record is None or record.entry_time is None or record.exit_time is not None:
                    continue
                if (now - record.entry_time).total_seconds() / 60.0 < timeout:
                    continue
                self._add_stage(
                    record, SignalLifecycleStage.FINAL_OUTCOME,
                    {"outcome": record.outcome.value, "incomplete": True},
                )
                self._persist(record)
                self._open.pop(signal_id, None)
                count += 1
            return count
        except Exception:
            logger.exception("Evidence journal: failed to finalize incomplete trades")
            return count

    # ------------------------------------------------------------------
    # Query
    # ------------------------------------------------------------------

    def get(self, signal_id: str) -> SignalRecord | None:
        return self._store.get(signal_id)

    def find_open_by_symbol(self, symbol: str) -> SignalRecord | None:
        for record in self._open.values():
            if record.symbol == symbol and record.exit_time is None:
                return record
        return None

    def open_signal_ids(self) -> list[str]:
        return list(self._open.keys())

    def query(self, **filters: Any) -> list[SignalRecord]:
        return self._store.list_records(**filters)

    def build_report(self, records: list[SignalRecord] | None = None) -> EvidenceReport:
        from alpha.evidence.engine import EvidenceEngine

        if records is None:
            records = self._store.list_records()
        return EvidenceEngine(self._config).compute(records)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _detect_regime(self, indicators: dict[str, Any] | None) -> MarketRegime:
        try:
            if indicators:
                return self._regime_detector.detect_from_indicators(indicators)
        except Exception:
            logger.exception("Evidence journal: regime detection failed")
        return MarketRegime.UNKNOWN

    def _load(self, signal_id: str) -> SignalRecord | None:
        """Load a record from the in-memory index or persistent store."""
        record = self._open.get(signal_id)
        if record is not None:
            return record
        return self._store.get(signal_id)

    def _persist(self, record: SignalRecord) -> None:
        self._store.update(record.signal_id, record.model_dump(mode="json"))

    def _apply_rejection(
        self,
        record: SignalRecord,
        reason: str,
        category: RejectionCategory | None = None,
        finalize: bool = False,
    ) -> None:
        record.rejection_reason = reason
        record.rejection_category = category or categorize_rejection(reason)
        self._add_stage(
            record, SignalLifecycleStage.REJECTED,
            {"reason": reason, "category": record.rejection_category.value},
        )
        if finalize:
            record.outcome = SignalOutcome.CANCELLED
            self._add_stage(
                record, SignalLifecycleStage.FINAL_OUTCOME,
                {"outcome": record.outcome.value, "rejected": True},
            )

    def _add_stage(
        self,
        record: SignalRecord,
        stage: SignalLifecycleStage,
        details: dict[str, Any],
    ) -> None:
        # Idempotency: never append the same stage twice for the same signal.
        if any(ev.stage == stage for ev in record.lifecycle):
            return
        record.lifecycle.append(
            LifecycleEvent(stage=stage, timestamp=self._clock(), details=details)
        )

    def _publish_and_audit(self, record: SignalRecord, stage: SignalLifecycleStage) -> None:
        event = SignalLifecycleEvent(
            signal_id=record.signal_id,
            stage=stage,
            symbol=record.symbol,
            strategy_id=record.strategy_id,
            details={"outcome": record.outcome.value, "rejection_category": record.rejection_category.value},
            run_id=self._run_id,
            request_id=self._request_id,
        )
        if self._event_bus is not None:
            try:
                self._event_bus.publish(event)
            except Exception:
                logger.exception("Evidence journal: failed to publish lifecycle event")
        if self._audit is not None:
            try:
                self._audit.record(
                    event_type="signal_lifecycle",
                    request_id=self._request_id,
                    signal_id=record.signal_id,
                    stage=stage.value,
                    symbol=record.symbol,
                    strategy_id=record.strategy_id,
                    run_id=self._run_id,
                )
            except Exception:
                logger.exception("Evidence journal: failed to write audit entry")


# ---------------------------------------------------------------------------
# Module-level helpers
# ---------------------------------------------------------------------------


def _to_confidence_pct(confidence: Any) -> float:
    try:
        value = float(confidence)
    except (TypeError, ValueError):
        return 0.0
    return round(value * 100.0, 2) if value <= 1.0 else round(value, 2)


def _action_value(action: Any) -> str:
    if action is None:
        return ""
    return action.value if hasattr(action, "value") else str(action)


def _signal_direction(signal: Any) -> str:
    metadata = getattr(signal, "metadata", {}) or {}
    direction = metadata.get("direction", "")
    return str(direction) if direction else ""


def _ml_probability(signal: Any) -> float | None:
    metadata = getattr(signal, "metadata", {}) or {}
    prob = metadata.get("model_probability", metadata.get("probability"))
    if prob is None:
        return None
    try:
        return float(prob)
    except (TypeError, ValueError):
        return None


def _flatten_metadata(metadata: Any) -> dict[str, Any]:
    """Keep scalar metadata only (lifecycle events already carry the rest)."""
    if not isinstance(metadata, dict):
        return {}
    return {k: v for k, v in metadata.items() if not isinstance(v, (dict, list))}


def _excursion(action: str, entry: float, price: float) -> tuple[float, float]:
    """Return (adverse, favorable) excursion in price points for a price."""
    if action in ("BUY", "buy", "LONG"):
        return round(entry - price, 4), round(price - entry, 4)
    return round(price - entry, 4), round(entry - price, 4)
