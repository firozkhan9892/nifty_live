"""Tests for the evidence statistics engine."""

import datetime

import pytest

from alpha.evidence.engine import EvidenceEngine, render_markdown
from alpha.evidence.models import (
    MarketRegime,
    SignalOutcome,
    SignalRecord,
)
from alpha.infrastructure.config.models import EvidenceConfig


def _record(
    signal_id: str,
    outcome: SignalOutcome = SignalOutcome.OPEN,
    confidence: float = 90.0,
    strategy: str = "ema_crossover",
    symbol: str = "NIFTY",
    direction: str = "BULLISH",
    timeframe: str = "5m",
    regime: MarketRegime = MarketRegime.TRENDING_UP,
    entry_price: float = 24000.0,
    exit_price: float | None = None,
    stop_loss: float | None = None,
    target1: float | None = None,
    realized_pnl: float = 0.0,
    mae: float = 0.0,
    mfe: float = 0.0,
    holding_minutes: float | None = None,
    exit_reason: str = "",
    rejection_reason: str = "",
    timestamp: datetime.datetime | None = None,
) -> SignalRecord:
    entry_time = timestamp or datetime.datetime(2026, 7, 1, 9, 15, tzinfo=datetime.timezone.utc)
    exit_time = None
    if exit_price is not None or holding_minutes is not None:
        exit_time = entry_time + datetime.timedelta(minutes=holding_minutes or 0)
    return SignalRecord(
        signal_id=signal_id,
        timestamp=entry_time,
        symbol=symbol,
        strategy_id=strategy,
        action="BUY",
        direction=direction,
        timeframe=timeframe,
        entry_price=entry_price,
        entry_time=entry_time,
        exit_price=exit_price,
        exit_time=exit_time,
        stop_loss=stop_loss,
        target1=target1,
        confidence=confidence,
        market_regime=regime,
        exit_reason=exit_reason,
        realized_pnl=realized_pnl,
        mae=mae,
        mfe=mfe,
        holding_duration_minutes=holding_minutes,
        outcome=outcome,
        rejection_reason=rejection_reason,
    )


def _sample_closed() -> list[SignalRecord]:
    return [
        _record(
            "SIG-1", outcome=SignalOutcome.WIN, confidence=90.0, realized_pnl=600.0,
            mae=50.0, mfe=600.0, holding_minutes=60.0, exit_price=24600.0,
            stop_loss=23900.0, target1=24600.0, exit_reason="take_profit",
        ),
        _record(
            "SIG-2", outcome=SignalOutcome.LOSS, confidence=80.0, realized_pnl=-200.0,
            mae=200.0, mfe=50.0, holding_minutes=30.0, exit_price=23800.0,
            stop_loss=23800.0, target1=24500.0, exit_reason="stop_loss",
        ),
        _record(
            "SIG-3", outcome=SignalOutcome.WIN, confidence=95.0, realized_pnl=1000.0,
            mae=100.0, mfe=1000.0, holding_minutes=90.0, exit_price=25000.0,
            stop_loss=23800.0, target1=25000.0, exit_reason="take_profit",
        ),
    ]


class TestEngineEmpty:
    def test_empty_report(self) -> None:
        report = EvidenceEngine().compute([])
        assert report.signals_created == 0
        assert report.closed_trades == 0
        assert report.win_rate == 0.0
        assert report.calibration == []

    def test_only_rejected_records(self) -> None:
        records = [
            _record("SIG-R", outcome=SignalOutcome.CANCELLED, confidence=50.0, rejection_reason="confidence_below_threshold")
        ]
        report = EvidenceEngine().compute(records)
        assert report.signals_created == 1
        assert report.signals_rejected == 1
        assert report.closed_trades == 0
        assert report.rejections.total_rejected == 1


class TestEnginePerformance:
    def test_metrics(self) -> None:
        report = EvidenceEngine().compute(_sample_closed())
        assert report.signals_created == 3
        assert report.closed_trades == 3
        assert report.win_rate == pytest.approx(66.7)
        assert report.total_pnl == 1400.0
        assert report.gross_profit == 1600.0
        assert report.gross_loss == 200.0
        assert report.profit_factor == 8.0
        assert report.avg_profit == 800.0
        assert report.avg_loss == 200.0
        assert report.expectancy == pytest.approx(466.93, abs=0.1)
        assert report.payoff_ratio == 4.0
        assert report.max_drawdown == 200.0
        assert report.avg_holding_minutes == 60.0
        assert report.avg_mae == pytest.approx(116.67)
        assert report.avg_mfe == 550.0
        assert report.avg_risk_reward == 4.5

    def test_calibration_buckets(self) -> None:
        report = EvidenceEngine().compute(_sample_closed())
        by_label = {b.label: b for b in report.calibration}
        assert by_label["95-100"].count == 1
        assert by_label["95-100"].win_rate == 100.0
        assert by_label["95-100"].avg_confidence == 95.0
        assert by_label["90-95"].count == 1
        assert by_label["90-95"].avg_pnl == 600.0
        assert by_label["80-85"].count == 1
        assert by_label["80-85"].win_rate == 0.0
        assert by_label["80-85"].avg_pnl == -200.0

    def test_breakdowns(self) -> None:
        report = EvidenceEngine().compute(_sample_closed())
        assert report.strategy_breakdown[0].count == 3
        assert report.symbol_breakdown[0].key == "NIFTY"
        assert report.direction_breakdown[0].key == "BULLISH"
        assert report.timeframe_breakdown[0].key == "5m"
        assert report.regime_breakdown[0].key == "trending_up"

    def test_rejections_analytics(self) -> None:
        records = _sample_closed() + [
            _record(
                "SIG-R", outcome=SignalOutcome.CANCELLED, confidence=50.0,
                rejection_reason="confidence_below_threshold",
                timestamp=datetime.datetime(2026, 7, 1, 9, 30, tzinfo=datetime.timezone.utc),
            )
        ]
        report = EvidenceEngine().compute(records)
        assert report.signals_rejected == 1
        assert report.signals_accepted == 3
        assert report.rejections.total_rejected == 1
        assert report.rejections.by_category[0].category == "confidence_below_threshold"
        assert report.rejections.top_reasons[0].reason == "confidence_below_threshold"

    def test_attribution(self) -> None:
        report = EvidenceEngine().compute(_sample_closed())
        assert len(report.attribution) == 1
        stats = report.attribution[0]
        assert stats.strategy_id == "ema_crossover"
        assert stats.signals == 3
        assert stats.accepted == 3
        assert stats.closed == 3
        assert stats.total_pnl == 1400.0

    def test_markdown_render(self) -> None:
        report = EvidenceEngine().compute(_sample_closed())
        md = render_markdown(report)
        assert "# PROJECT ALPHA" in md
        assert "Win rate" in md
        assert "Confidence Calibration" in md

    def test_max_drawdown_zero_when_peak_zero(self) -> None:
        records = [
            _record("SIG-L", outcome=SignalOutcome.LOSS, confidence=70.0, realized_pnl=-100.0,
                    mae=0.0, mfe=0.0, holding_minutes=10.0, exit_price=23900.0, exit_reason="stop_loss")
        ]
        report = EvidenceEngine().compute(records)
        assert report.max_drawdown == 100.0
        assert report.max_drawdown_pct == 0.0
