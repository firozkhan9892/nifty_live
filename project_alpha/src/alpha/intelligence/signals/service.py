"""Signal service — orchestrates strategy execution, validation, and event publishing.

Flow:
    1. Receive candles (via ``evaluate``)
    2. For each enabled strategy, call ``generate_signal``
    3. Validate the returned ``ScoredSignal``
    4. Reject weak signals (confidence below threshold)
    5. Convert valid signals to ``SignalEvent`` and publish on the event bus
    6. Write an audit log entry for every generated signal
"""

from __future__ import annotations

import datetime as _dt

from alpha.common.events import SignalAction, SignalEvent
from alpha.common.utils import utc_now
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.intelligence.market_data.models import Candle
from alpha.intelligence.signals.base import SignalStrategy, StrategyMeta
from alpha.intelligence.signals.exceptions import (
    SignalValidationError,
    StrategyConfigError,
)
from alpha.intelligence.signals.confidence import ConfidenceScoringEngine
from alpha.intelligence.signals.scoring import (
    ScoredSignal,
    SignalDirection,
    get_rejection_reason,
    should_reject,
)

logger = get_logger(__name__)


# Map signal direction to the SignalAction used in the core SignalEvent
_DIRECTION_TO_ACTION: dict[SignalDirection, SignalAction] = {
    SignalDirection.BULLISH: SignalAction.BUY,
    SignalDirection.BEARISH: SignalAction.SELL,
    SignalDirection.NEUTRAL: SignalAction.HOLD,
}


class SignalService:
    """Orchestrates strategy execution and signal publishing.

    Typical usage::

        service = SignalService(
            strategies=[ema_cross, rsi_reversion],
            event_bus=bus,
            audit_logger=audit,
            run_id="run_001",
        )
        await service.evaluate(candles, "NIFTY", "1d", request_id="req_001")
    """

    def __init__(
        self,
        strategies: list[SignalStrategy],
        event_bus: EventBus,
        audit_logger: AuditLogger,
        run_id: str = "",
        request_id: str = "",
        min_confidence: float = 85.0,
        dedup_cooldown_minutes: int = 60,
    ) -> None:
        if not strategies:
            raise StrategyConfigError("At least one strategy must be provided")

        self._strategies = {s.meta.strategy_id: s for s in strategies}
        self._event_bus = event_bus
        self._audit = audit_logger
        self._run_id = run_id
        self._request_id = request_id
        self._min_confidence = min_confidence
        self._dedup_cooldown_minutes = max(0, int(dedup_cooldown_minutes))
        self._confidence_engine = ConfidenceScoringEngine()
        # Last accepted direction per (strategy_id, instrument) for dedup.
        self._last_accepted: dict[tuple[str, str], tuple[SignalDirection, _dt.datetime]] = {}

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def enabled_strategies(self) -> dict[str, StrategyMeta]:
        """Return metadata for all registered strategies."""
        return {sid: s.meta for sid, s in self._strategies.items()}

    async def evaluate(
        self,
        candles: list[Candle],
        instrument: str,
        timeframe: str,
        request_id: str = "",
        strategy_ids: set[str] | None = None,
    ) -> list[SignalEvent]:
        """Run strategies against the provided candle series.

        Args:
            candles: Ordered list of candles (oldest first).
            instrument: Instrument symbol (e.g. ``"NIFTY"``).
            timeframe: Candle interval (e.g. ``"1d"``, ``"1h"``).
            request_id: Trace identifier for correlation.
            strategy_ids: Optional subset of strategy IDs to evaluate.
                When ``None``, all registered strategies run.

        Returns:
            List of published ``SignalEvent`` objects (only those that
            passed validation and were not rejected).
        """
        rid = request_id or self._request_id
        generated: list[SignalEvent] = []

        strategies = (
            list(self._strategies.values())
            if strategy_ids is None
            else [s for sid, s in self._strategies.items() if sid in strategy_ids]
        )

        logger.info(
            "Evaluating signals",
            instrument=instrument,
            timeframe=timeframe,
            candle_count=len(candles),
            strategy_count=len(strategies),
            run_id=self._run_id,
            request_id=rid,
        )

        for strategy in strategies:
            try:
                scored = await strategy.generate_signal(
                    candles=candles,
                    run_id=self._run_id,
                    request_id=rid,
                )
            except Exception as e:
                logger.error(
                    "Strategy execution error",
                    strategy_id=strategy.meta.strategy_id,
                    error=str(e),
                    run_id=self._run_id,
                    request_id=rid,
                )
                continue

            if scored is None:
                continue

            # Re-score confidence based on market context
            confidence_result = self._confidence_engine.score(scored, candles)
            scored = scored.model_copy(update={
                "confidence": confidence_result.confidence,
                "metadata": {
                    **scored.metadata,
                    "confidence_components": confidence_result.components,
                    "confidence_adjustments": confidence_result.adjustments,
                },
            })

            # Validate and reject weak signals
            rejection_reason = ""
            try:
                self._validate_scored(scored)
                rejection_reason = get_rejection_reason(scored, min_confidence=self._min_confidence)
                if rejection_reason:
                    logger.info(
                        "Signal rejected (weak)",
                        strategy_id=scored.strategy_id,
                        confidence=scored.confidence,
                        direction=scored.direction.value,
                        rejection_reason=rejection_reason,
                        run_id=self._run_id,
                        request_id=rid,
                    )
            except SignalValidationError as e:
                rejection_reason = "validation_error"
                logger.warning(
                    "Signal validation failed",
                    strategy_id=scored.strategy_id,
                    error=str(e),
                    run_id=self._run_id,
                    request_id=rid,
                )

            # Convert to SignalEvent and publish (preserving rejected signals)
            if rejection_reason:
                event = self._build_event(scored, rid, rejection_reason=rejection_reason)
            elif self._is_duplicate(scored):
                # Identical signal re-fired within the cooldown window — suppress.
                rejection_reason = "dedup_cooldown"
                event = self._build_event(scored, rid, rejection_reason=rejection_reason)
            else:
                event = self._build_event(scored, rid, rejection_reason=rejection_reason)
                self._last_accepted[(scored.strategy_id, scored.instrument)] = (
                    scored.direction,
                    utc_now(),
                )

            self._event_bus.publish(event)
            generated.append(event)

            # Write audit log
            self._audit.record(
                event_type="signal_generated",
                request_id=rid,
                signal_id=event.event_id,
                strategy_id=scored.strategy_id,
                instrument=scored.instrument,
                direction=scored.direction.value,
                confidence=scored.confidence,
                reason_code=scored.reason_code.value,
                reason=scored.reason,
            )

        logger.info(
            "Signal evaluation complete",
            instrument=instrument,
            signals_generated=sum(1 for e in generated if not e.rejected),
            run_id=self._run_id,
            request_id=rid,
        )
        return generated

    # ------------------------------------------------------------------
    # Strategy management
    # ------------------------------------------------------------------

    def enable_strategy(self, strategy_id: str) -> None:
        """No-op; strategies are always enabled once registered.

        In future, this method will support dynamic enable/disable
        based on config or market regime.
        """

    def disable_strategy(self, strategy_id: str) -> None:
        """Remove a strategy from the active set."""
        self._strategies.pop(strategy_id, None)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _validate_scored(signal: ScoredSignal) -> None:
        """Raise ``SignalValidationError`` if the signal is malformed."""
        if signal.confidence < 0.0 or signal.confidence > 100.0:
            raise SignalValidationError(f"Confidence {signal.confidence} out of [0, 100]")
        if not signal.strategy_id:
            raise SignalValidationError("Signal missing strategy_id")
        if not signal.instrument:
            raise SignalValidationError("Signal missing instrument")

    def _is_duplicate(self, signal: ScoredSignal) -> bool:
        """Return True when the same strategy/instrument re-fires the same
        direction within the configured cooldown window.

        A direction flip or a fresh HOLD resets the tracker so the next
        actionable signal is treated as new.
        """
        if self._dedup_cooldown_minutes <= 0:
            return False
        if signal.direction == SignalDirection.NEUTRAL:
            self._last_accepted.pop((signal.strategy_id, signal.instrument), None)
            return False

        key = (signal.strategy_id, signal.instrument)
        previous = self._last_accepted.get(key)
        if previous is None:
            return False

        last_direction, last_time = previous
        if last_direction != signal.direction:
            return False

        elapsed = (utc_now() - last_time).total_seconds() / 60.0
        if elapsed < self._dedup_cooldown_minutes:
            logger.info(
                "Signal suppressed (dedup cooldown)",
                strategy_id=signal.strategy_id,
                instrument=signal.instrument,
                direction=signal.direction.value,
                elapsed_minutes=round(elapsed, 2),
                cooldown_minutes=self._dedup_cooldown_minutes,
                run_id=self._run_id,
            )
            return True

        return False

    def reset_dedup(self) -> None:
        """Clear dedup state (e.g. at start of a new trading day)."""
        self._last_accepted.clear()

    def _build_event(self, scored: ScoredSignal, request_id: str, rejection_reason: str = "") -> SignalEvent:
        """Convert a ``ScoredSignal`` into a ``SignalEvent``."""
        action = _DIRECTION_TO_ACTION.get(scored.direction, SignalAction.HOLD)
        is_rejected = bool(rejection_reason)
        return SignalEvent(
            strategy_id=scored.strategy_id,
            instrument=scored.instrument,
            action=action,
            confidence=round(scored.confidence / 100.0, 4),
            quantity=scored.quantity,
            reason=scored.reason,
            run_id=self._run_id,
            request_id=request_id,
            metadata={
                "reason_code": scored.reason_code.value,
                "direction": scored.direction.value,
                "raw_confidence": scored.confidence,
                **scored.metadata,
            },
            rejected=is_rejected,
            rejection_reason=rejection_reason,
        )

    def add_strategy(self, strategy: SignalStrategy) -> None:
        """Register an additional strategy at runtime."""
        self._strategies[strategy.meta.strategy_id] = strategy
