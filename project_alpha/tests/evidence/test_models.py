"""Tests for evidence data models."""

import datetime

from alpha.common.events import SignalLifecycleStage
from alpha.evidence.models import (
    MarketRegime,
    RejectionCategory,
    SignalOutcome,
    SignalRecord,
)


class TestSignalRecord:
    def test_defaults(self) -> None:
        record = SignalRecord(signal_id="SIG-1", symbol="NIFTY")
        assert record.outcome == SignalOutcome.OPEN
        assert record.market_regime == MarketRegime.UNKNOWN
        assert record.rejection_category == RejectionCategory.UNKNOWN
        assert record.confidence == 0.0
        assert record.confidence_grade == "D"
        assert record.entry_price is None
        assert record.exit_price is None
        assert record.lifecycle == []
        assert record.metadata == {}

    def test_full_roundtrip(self) -> None:
        now = datetime.datetime(2026, 1, 2, 3, 4, 5, tzinfo=datetime.timezone.utc)
        record = SignalRecord(
            signal_id="SIG-1",
            timestamp=now,
            symbol="NIFTY",
            strategy_id="ema_crossover",
            action="BUY",
            direction="BULLISH",
            confidence=91.5,
            confidence_grade="A+",
            entry_price=24500.0,
            entry_time=now,
            stop_loss=24300.0,
            target1=24900.0,
            realized_pnl=800.0,
            outcome=SignalOutcome.WIN,
            market_regime=MarketRegime.TRENDING_UP,
            exit_time=now + datetime.timedelta(hours=1),
            exit_reason="take_profit",
        )
        data = record.model_dump(mode="json")
        restored = SignalRecord.model_validate(data)
        assert restored.signal_id == "SIG-1"
        assert restored.outcome == SignalOutcome.WIN
        assert restored.market_regime == MarketRegime.TRENDING_UP
        assert restored.exit_time is not None
        assert restored.realized_pnl == 800.0

    def test_json_serializable(self) -> None:
        record = SignalRecord(signal_id="SIG-1", symbol="NIFTY")
        import json

        payload = record.model_dump(mode="json")
        assert json.dumps(payload, default=str) is not None


class TestEnums:
    def test_rejection_categories(self) -> None:
        assert RejectionCategory.RISK_REJECTED.value == "risk_rejected"
        assert RejectionCategory.CONFIDENCE_BELOW_THRESHOLD.value == "confidence_below_threshold"
        assert RejectionCategory.DEDUP_COOLDOWN.value == "dedup_cooldown"

    def test_market_regime_values(self) -> None:
        assert MarketRegime.TRENDING_UP.value == "trending_up"
        assert MarketRegime.TRENDING_DOWN.value == "trending_down"
        assert MarketRegime.RANGING.value == "ranging"
        assert MarketRegime.VOLATILE.value == "volatile"

    def test_signal_outcomes(self) -> None:
        assert SignalOutcome.WIN.value == "win"
        assert SignalOutcome.LOSS.value == "loss"
        assert SignalOutcome.BREAKEVEN.value == "breakeven"
        assert SignalOutcome.CANCELLED.value == "cancelled"

    def test_lifecycle_stages(self) -> None:
        stages = [s.value for s in SignalLifecycleStage]
        assert stages == [
            "signal_created",
            "confidence_evaluated",
            "accepted",
            "rejected",
            "risk_decision",
            "entry",
            "position_open",
            "mtm",
            "exit",
            "realized_pnl",
            "final_outcome",
        ]
