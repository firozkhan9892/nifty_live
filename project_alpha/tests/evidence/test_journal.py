"""Tests for the evidence journal lifecycle."""

import datetime
from pathlib import Path
from unittest.mock import MagicMock

from alpha.common.events import (
    RiskDecision,
    RiskDecisionEvent,
    SignalAction,
    SignalEvent,
    SignalLifecycleEvent,
    SignalLifecycleStage,
)
from alpha.evidence.journal import (
    EvidenceJournal,
    assign_calibration_bucket,
    categorize_rejection,
    derive_outcome,
)
from alpha.evidence.models import RejectionCategory, SignalOutcome
from alpha.evidence.storage import EvidenceStore
from alpha.infrastructure.config.models import EvidenceConfig


class FakeClock:
    """Mutable clock for deterministic lifecycle timestamps."""

    def __init__(self, start: datetime.datetime | None = None) -> None:
        self.now = start or datetime.datetime(
            2026, 7, 1, 9, 15, tzinfo=datetime.timezone.utc
        )

    def __call__(self) -> datetime.datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += datetime.timedelta(**kwargs)


def _make_signal(signal_id: str = "SIG-1", confidence: float = 0.9) -> SignalEvent:
    return SignalEvent(
        strategy_id="ema_crossover",
        instrument="NIFTY",
        action=SignalAction.BUY,
        confidence=confidence,
        quantity=50,
        reason="Test signal",
        metadata={"direction": "BULLISH", "confidence_adjustments": []},
    )


def _make_decision(signal_id: str, decision: RiskDecision, reason: str = "") -> RiskDecisionEvent:
    return RiskDecisionEvent(
        signal_id=signal_id,
        decision=decision,
        approved_quantity=50 if decision == RiskDecision.APPROVED else 0,
        reason=reason,
        signal_action=SignalAction.BUY,
        risk_snapshot={"daily_pnl_pct": 0.5, "drawdown_pct": 5.0},
    )


def _make_journal(tmp_path: Path, clock: FakeClock | None = None, **config_kw) -> EvidenceJournal:
    config = EvidenceConfig(**config_kw)
    store = EvidenceStore(str(tmp_path / "evidence"))
    return EvidenceJournal(
        store=store,
        config=config,
        event_bus=MagicMock(),
        audit_logger=MagicMock(),
        clock=clock or FakeClock(),
    )


class TestSignalCreated:
    def test_accepted_signal_lifecycle(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path)
        signal = _make_signal()
        signal_id = journal.record_signal_created(signal, indicators={"ADX": 30.0, "VWAP_Dev": 0.5})

        assert signal_id == signal.event_id
        record = journal.get(signal_id)
        assert record is not None
        assert record.symbol == "NIFTY"
        assert record.strategy_id == "ema_crossover"
        assert record.action == "BUY"
        assert record.direction == "BULLISH"
        assert record.confidence == 90.0
        assert record.confidence_grade == "A+"
        assert record.market_regime.value == "trending_up"
        assert record.outcome == SignalOutcome.OPEN
        stages = [e.stage for e in record.lifecycle]
        assert SignalLifecycleStage.SIGNAL_CREATED in stages
        assert SignalLifecycleStage.CONFIDENCE_EVALUATED in stages
        assert SignalLifecycleStage.ACCEPTED in stages
        assert SignalLifecycleStage.REJECTED not in stages

    def test_rejected_signal_finalized(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path)
        signal = _make_signal()
        journal.record_signal_created(
            signal,
            accepted=False,
            rejection_reason="confidence_below_threshold",
        )
        record = journal.get(signal.event_id)
        assert record is not None
        assert record.rejection_reason == "confidence_below_threshold"
        assert record.rejection_category == RejectionCategory.CONFIDENCE_BELOW_THRESHOLD
        assert record.outcome == SignalOutcome.CANCELLED
        assert any(e.stage == SignalLifecycleStage.FINAL_OUTCOME for e in record.lifecycle)

    def test_disabled_journal_skips_persistence(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path, enabled=False)
        signal = _make_signal()
        signal_id = journal.record_signal_created(signal)
        assert journal.get(signal_id) is None
        assert signal_id == signal.event_id

    def test_rejected_signals_not_persisted_when_configured(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path, persist_rejected_signals=False)
        signal = _make_signal()
        journal.record_signal_created(signal, accepted=False, rejection_reason="neutral_direction")
        assert journal.get(signal.event_id) is None

    def test_dedup_same_signal_not_recreated(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path)
        signal = _make_signal()
        journal.record_signal_created(signal)
        journal.record_signal_created(signal)
        store = EvidenceStore(str(tmp_path / "evidence"))
        assert store.count() == 1

    def test_publishes_lifecycle_event(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path)
        signal = _make_signal()
        journal.record_signal_created(signal)
        published = [c.args[0] for c in journal._event_bus.publish.call_args_list]
        assert any(
            isinstance(e, SignalLifecycleEvent) and e.signal_id == signal.event_id
            for e in published
        )
        journal._audit.record.assert_called()


class TestRiskDecision:
    def test_approved_recorded(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path)
        signal = _make_signal()
        journal.record_signal_created(signal)
        journal.record_risk_decision(signal.event_id, _make_decision(signal.event_id, RiskDecision.APPROVED))
        record = journal.get(signal.event_id)
        assert record is not None
        assert record.risk_decision == "APPROVED"
        assert record.outcome == SignalOutcome.OPEN
        assert any(e.stage == SignalLifecycleStage.RISK_DECISION for e in record.lifecycle)

    def test_rejected_finalizes_record(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path)
        signal = _make_signal()
        journal.record_signal_created(signal)
        journal.record_risk_decision(
            signal.event_id,
            _make_decision(signal.event_id, RiskDecision.REJECTED, reason="max_daily_loss_exceeded"),
        )
        record = journal.get(signal.event_id)
        assert record is not None
        assert record.risk_decision == "REJECTED"
        assert record.rejection_category == RejectionCategory.RISK_REJECTED
        assert record.outcome == SignalOutcome.CANCELLED

    def test_unknown_signal_ignored(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path)
        journal.record_risk_decision("NOPE", _make_decision("NOPE", RiskDecision.APPROVED))


class TestEntryAndExit:
    def test_full_win_lifecycle(self, tmp_path: Path) -> None:
        clock = FakeClock()
        journal = _make_journal(tmp_path, clock=clock)
        signal = _make_signal()
        journal.record_signal_created(signal)
        journal.record_risk_decision(signal.event_id, _make_decision(signal.event_id, RiskDecision.APPROVED))
        journal.record_entry(
            signal.event_id,
            entry_price=24500.0,
            quantity=50,
            stop_loss=24300.0,
            target1=24900.0,
            analytics_trade_id="TRD-1",
        )
        clock.advance(minutes=45)
        journal.record_exit(signal.event_id, exit_price=24900.0, exit_reason="take_profit", realized_pnl=20000.0)

        record = journal.get(signal.event_id)
        assert record is not None
        assert record.entry_price == 24500.0
        assert record.analytics_trade_id == "TRD-1"
        assert record.exit_reason == "take_profit"
        assert record.holding_duration_minutes == 45.0
        assert record.realized_pnl == 20000.0
        assert record.outcome == SignalOutcome.WIN
        stages = [e.stage for e in record.lifecycle]
        assert stages[-3:] == [
            SignalLifecycleStage.EXIT,
            SignalLifecycleStage.REALIZED_PNL,
            SignalLifecycleStage.FINAL_OUTCOME,
        ]
        assert signal.event_id not in journal.open_signal_ids()

    def test_stop_loss_outcome(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path)
        signal = _make_signal()
        journal.record_signal_created(signal)
        journal.record_entry(signal.event_id, entry_price=24500.0, quantity=50)
        journal.record_exit(signal.event_id, exit_price=24300.0, exit_reason="stop_loss", realized_pnl=-10000.0)
        assert journal.get(signal.event_id).outcome == SignalOutcome.LOSS

    def test_exit_idempotent(self, tmp_path: Path) -> None:
        clock = FakeClock()
        journal = _make_journal(tmp_path, clock=clock)
        signal = _make_signal()
        journal.record_signal_created(signal)
        journal.record_entry(signal.event_id, entry_price=24500.0, quantity=50)
        journal.record_exit(signal.event_id, exit_price=24900.0, exit_reason="take_profit", realized_pnl=20000.0)
        journal.record_exit(signal.event_id, exit_price=25000.0, exit_reason="take_profit", realized_pnl=25000.0)
        record = journal.get(signal.event_id)
        assert record.realized_pnl == 20000.0
        assert record.exit_price == 24900.0

    def test_holding_duration_and_pnl_pct(self, tmp_path: Path) -> None:
        clock = FakeClock()
        journal = _make_journal(tmp_path, clock=clock)
        signal = _make_signal()
        journal.record_signal_created(signal)
        journal.record_entry(signal.event_id, entry_price=24000.0, quantity=50)
        clock.advance(minutes=30)
        journal.record_exit(signal.event_id, exit_price=24120.0, exit_reason="manual", realized_pnl=6000.0)
        record = journal.get(signal.event_id)
        assert record.holding_duration_minutes == 30.0
        assert record.pnl_pct == 0.5


class TestMtm:
    def test_mae_mfe_accumulation(self, tmp_path: Path) -> None:
        clock = FakeClock()
        journal = _make_journal(tmp_path, clock=clock)
        signal = _make_signal()
        journal.record_signal_created(signal)
        journal.record_entry(signal.event_id, entry_price=24500.0, quantity=50)

        journal.record_mtm("NIFTY", 24400.0)
        journal.record_mtm("NIFTY", 24600.0)
        journal.record_mtm("NIFTY", 24550.0)

        record = journal.get(signal.event_id)
        assert record.mae == 100.0
        assert record.mfe == 100.0
        assert record.mae_pct == round(100.0 / 24500.0 * 100.0, 4)
        assert record.mfe_pct == round(100.0 / 24500.0 * 100.0, 4)
        assert any(e.stage == SignalLifecycleStage.MTM for e in record.lifecycle)

    def test_mtm_ignores_closed_records(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path)
        signal = _make_signal()
        journal.record_signal_created(signal)
        journal.record_entry(signal.event_id, entry_price=24500.0, quantity=50)
        journal.record_exit(signal.event_id, exit_price=24900.0, exit_reason="take_profit", realized_pnl=20000.0)
        journal.record_mtm("NIFTY", 100.0)
        record = journal.get(signal.event_id)
        assert record.mae == 0.0

    def test_mtm_short_signal(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path)
        signal = _make_signal()
        signal.action = SignalAction.SELL
        journal.record_signal_created(signal)
        journal.record_entry(signal.event_id, entry_price=24500.0, quantity=50)
        journal.record_mtm("NIFTY", 24600.0)  # adverse for short
        record = journal.get(signal.event_id)
        assert record.mae == 100.0
        assert record.mfe == 0.0


class TestExecutionRejected:
    def test_execution_rejected_finalizes(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path)
        signal = _make_signal()
        journal.record_signal_created(signal)
        journal.record_execution_rejected(signal.event_id, "execution_service_returned_no_fill")
        record = journal.get(signal.event_id)
        assert record is not None
        assert record.outcome == SignalOutcome.CANCELLED
        assert record.rejection_category == RejectionCategory.EXECUTION_REJECTED


class TestFinalizeIncomplete:
    def test_stale_entries_finalized(self, tmp_path: Path) -> None:
        clock = FakeClock()
        journal = _make_journal(tmp_path, clock=clock, incomplete_trade_timeout_minutes=60)
        signal = _make_signal()
        journal.record_signal_created(signal)
        journal.record_entry(signal.event_id, entry_price=24500.0, quantity=50)
        clock.advance(minutes=61)
        count = journal.finalize_incomplete()
        assert count == 1
        assert signal.event_id not in journal.open_signal_ids()
        record = journal.get(signal.event_id)
        assert any(e.stage == SignalLifecycleStage.FINAL_OUTCOME for e in record.lifecycle)

    def test_fresh_entries_not_finalized(self, tmp_path: Path) -> None:
        clock = FakeClock()
        journal = _make_journal(tmp_path, clock=clock, incomplete_trade_timeout_minutes=60)
        signal = _make_signal()
        journal.record_signal_created(signal)
        journal.record_entry(signal.event_id, entry_price=24500.0, quantity=50)
        assert journal.finalize_incomplete() == 0
        assert signal.event_id in journal.open_signal_ids()


class TestRestartRecovery:
    def test_open_index_rebuilt_on_restart(self, tmp_path: Path) -> None:
        path = str(tmp_path / "evidence")
        store = EvidenceStore(path)
        clock = FakeClock()
        journal1 = EvidenceJournal(store=store, config=EvidenceConfig(), clock=clock)
        signal = _make_signal()
        journal1.record_signal_created(signal)
        journal1.record_entry(signal.event_id, entry_price=24500.0, quantity=50)
        journal1.record_mtm("NIFTY", 24400.0)

        clock.advance(minutes=10)
        journal2 = EvidenceJournal(store=EvidenceStore(path), config=EvidenceConfig(), clock=clock)
        assert signal.event_id in journal2.open_signal_ids()
        journal2.record_mtm("NIFTY", 24400.0)
        record = journal2.get(signal.event_id)
        assert record.mae == 100.0

        journal2.record_exit(signal.event_id, exit_price=24350.0, exit_reason="stop_loss", realized_pnl=-7500.0)
        assert signal.event_id not in journal2.open_signal_ids()


class TestQueryAndReport:
    def test_query_filters(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path)
        sig1 = _make_signal("SIG-A", confidence=0.8)
        sig2 = _make_signal("SIG-B", confidence=0.9)
        sig2.instrument = "BANKNIFTY"
        journal.record_signal_created(sig1)
        journal.record_signal_created(sig2)
        assert len(journal.query(strategy="ema_crossover")) == 2
        assert len(journal.query(symbol="BANKNIFTY")) == 1

    def test_build_report_empty(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path)
        report = journal.build_report([])
        assert report.signals_created == 0


class TestHelpers:
    def test_categorize_rejection(self) -> None:
        assert categorize_rejection("confidence_below_threshold") == RejectionCategory.CONFIDENCE_BELOW_THRESHOLD
        assert categorize_rejection("neutral_direction") == RejectionCategory.VALIDATION_ERROR
        assert categorize_rejection("dedup_cooldown") == RejectionCategory.DEDUP_COOLDOWN
        assert categorize_rejection("") == RejectionCategory.UNKNOWN
        assert categorize_rejection(None) == RejectionCategory.UNKNOWN
        assert categorize_rejection("max_daily_loss_exceeded") == RejectionCategory.RISK_REJECTED
        assert categorize_rejection("broker order rejected") == RejectionCategory.EXECUTION_REJECTED

    def test_derive_outcome(self) -> None:
        assert derive_outcome("take_profit", 100) == SignalOutcome.WIN
        assert derive_outcome("stop_loss", 100) == SignalOutcome.LOSS
        assert derive_outcome("stop_loss", -100) == SignalOutcome.LOSS
        assert derive_outcome("manual", 50) == SignalOutcome.WIN
        assert derive_outcome("manual", -50) == SignalOutcome.LOSS
        assert derive_outcome("manual", 0) == SignalOutcome.BREAKEVEN

    def test_assign_calibration_bucket(self) -> None:
        buckets = [[95, 100], [90, 95], [85, 90], [80, 85], [75, 80], [0, 75]]
        assert assign_calibration_bucket(92.0, buckets) == "90-95"
        assert assign_calibration_bucket(70.0, buckets) == "Below 75"
        assert assign_calibration_bucket(97.0, buckets) == "95-100"
        assert assign_calibration_bucket(92.0, []) == ""

class TestMarketDataEvidence:
    def _evidence(self) -> dict:
        return {
            "market_source": "FakeProvider",
            "market_timestamp": "2026-07-01T09:15:00+00:00",
            "received_timestamp": "2026-07-01T09:15:00+00:00",
            "decision_timestamp": "2026-07-01T09:15:01+00:00",
            "latency_ms": 12.0,
            "timeframe": "5m",
            "candle_completion": True,
            "data_quality": {"healthy": True, "stale": False},
        }

    def test_record_market_data_persists_entry(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path)
        journal.record_market_data("NIFTY", self._evidence())
        entries = journal.store.list_market_data()
        assert len(entries) == 1
        entry = entries[0]
        assert entry["kind"] == "market_data"
        assert entry["instrument"] == "NIFTY"
        assert entry["timeframe"] == "5m"
        assert entry["candle_completion"] is True
        assert entry["latency_ms"] == 12.0
        assert entry["market_source"] == "FakeProvider"

    def test_record_market_data_signal_records_untouched(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path)
        journal.record_market_data("NIFTY", self._evidence())
        assert len(journal.store.list_records()) == 0

    def test_record_market_data_disabled_journal_noop(self, tmp_path: Path) -> None:
        journal = _make_journal(tmp_path, enabled=False)
        journal.record_market_data("NIFTY", self._evidence())
        assert len(journal.store.list_market_data()) == 0
