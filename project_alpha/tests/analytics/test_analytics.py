"""Tests for analytics engine, storage, and exporters."""

import datetime
import json
import os
import tempfile
from pathlib import Path

import pytest

from alpha.analytics.engine import PerformanceEngine, _compute_grade
from alpha.analytics.models import (
    BucketStats,
    ConfidenceStats,
    EquityPoint,
    MonthlyStats,
    PerformanceReport,
    StrategyStats,
    TimeBucketStats,
    TradeRecord,
    TradeResult,
)
from alpha.analytics.storage import TradeStorage
from alpha.analytics.exporters import (
    export_csv,
    export_excel,
    export_json,
    export_markdown,
)


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _make_trade(
    trade_id: str = "T1",
    symbol: str = "NIFTY",
    side: str = "BUY",
    confidence: float = 88.0,
    result: TradeResult = TradeResult.WIN,
    pnl: float = 150.0,
    pnl_pct: float = 0.5,
    strategy: str = "indicator_alignment",
    adx: float | None = 25.0,
    rsi: float | None = 55.0,
    volume_status: str = "High",
    risk_reward: float | None = 2.0,
    entry_time: datetime.datetime | None = None,
    exit_time: datetime.datetime | None = None,
    entry_price: float = 24500.0,
    exit_price: float | None = 24650.0,
    stop_loss: float | None = 24400.0,
    target1: float | None = 24650.0,
    target2: float | None = 24800.0,
    quantity: int = 1,
) -> TradeRecord:
    now = entry_time or datetime.datetime(2025, 7, 15, 10, 0, 0)
    exit_dt = exit_time or (now + datetime.timedelta(minutes=45))
    return TradeRecord(
        trade_id=trade_id,
        symbol=symbol,
        strategy=strategy,
        side=side,
        entry_price=entry_price,
        entry_time=now,
        exit_price=exit_price,
        exit_time=exit_dt,
        duration_minutes=round((exit_dt - now).total_seconds() / 60, 1),
        stop_loss=stop_loss,
        target1=target1,
        target2=target2,
        confidence=confidence,
        grade=_compute_grade(confidence),
        rsi=rsi,
        adx=adx,
        volume_status=volume_status,
        htf_trend="Bullish" if side == "BUY" else "Bearish",
        vwap_status="Above" if side == "BUY" else "Below",
        risk_reward=risk_reward,
        result=result,
        pnl=pnl,
        pnl_pct=pnl_pct,
        quantity=quantity,
    )


# ------------------------------------------------------------------
# Grade mapping
# ------------------------------------------------------------------

class TestGradeMapping:
    def test_elite(self):
        assert _compute_grade(96) == "Elite"
        assert _compute_grade(100) == "Elite"

    def test_a_plus(self):
        assert _compute_grade(91) == "A+"
        assert _compute_grade(94.9) == "A+"

    def test_a(self):
        assert _compute_grade(85) == "A"
        assert _compute_grade(89.9) == "A"

    def test_b(self):
        assert _compute_grade(75) == "B"
        assert _compute_grade(84.9) == "B"

    def test_c(self):
        assert _compute_grade(65) == "C"
        assert _compute_grade(74.9) == "C"

    def test_d(self):
        assert _compute_grade(50) == "D"
        assert _compute_grade(0) == "D"


# ------------------------------------------------------------------
# Engine: empty trades
# ------------------------------------------------------------------

class TestEngineEmpty:
    def test_empty_trades_returns_empty_report(self):
        engine = PerformanceEngine()
        report = engine.compute([])
        assert report.total_records == 0
        assert report.executed_trades == 0
        assert report.win_rate == 0.0
        assert report.trades == []


# ------------------------------------------------------------------
# Engine: basic stats
# ------------------------------------------------------------------

class TestEngineBasic:
    def test_win_rate(self):
        trades = [
            _make_trade("W1", result=TradeResult.WIN, pnl=100),
            _make_trade("W2", result=TradeResult.WIN, pnl=150),
            _make_trade("L1", result=TradeResult.LOSS, pnl=-80),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert report.executed_trades == 3
        assert report.wins == 2
        assert report.losses == 1
        assert report.win_rate == pytest.approx(66.7, abs=0.1)

    def test_total_pnl(self):
        trades = [
            _make_trade("W1", pnl=200),
            _make_trade("L1", result=TradeResult.LOSS, pnl=-100),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert report.total_pnl == 100.0

    def test_profit_factor(self):
        trades = [
            _make_trade("W1", pnl=300),
            _make_trade("L1", result=TradeResult.LOSS, pnl=-100),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert report.profit_factor == 3.0

    def test_profit_factor_no_losses(self):
        trades = [_make_trade("W1", pnl=100)]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert report.profit_factor == float("inf")

    def test_profit_factor_no_wins(self):
        trades = [_make_trade("L1", result=TradeResult.LOSS, pnl=-100)]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert report.profit_factor == 0.0

    def test_expectancy(self):
        trades = [
            _make_trade("W1", pnl=100, pnl_pct=1.0),
            _make_trade("W2", pnl=200, pnl_pct=2.0),
            _make_trade("L1", result=TradeResult.LOSS, pnl=-100, pnl_pct=-1.0),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        # Win rate = 2/3 ≈ 66.7%, Loss rate = 1/3 ≈ 33.3%
        # avg_profit = 150, avg_loss = 100
        # expectancy = 0.667 * 150 - 0.333 * 100 = 100 - 33.3 = 66.7
        assert report.expectancy == pytest.approx(66.7, abs=0.5)

    def test_avg_trade_duration(self):
        trades = [
            _make_trade("D1", entry_time=datetime.datetime(2025, 1, 1, 10, 0), exit_time=datetime.datetime(2025, 1, 1, 10, 30)),
            _make_trade("D2", entry_time=datetime.datetime(2025, 1, 1, 11, 0), exit_time=datetime.datetime(2025, 1, 1, 12, 0)),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert report.avg_trade_duration == 45.0

    def test_buy_sell_counts(self):
        trades = [
            _make_trade("B1", side="BUY"),
            _make_trade("B2", side="BUY"),
            _make_trade("S1", side="SELL"),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert report.buy_count == 2
        assert report.sell_count == 1

    def test_cancelled_count(self):
        trades = [
            _make_trade("W1", result=TradeResult.WIN, pnl=100),
            _make_trade("C1", result=TradeResult.CANCELLED),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert report.executed_trades == 1
        assert report.cancelled_trades == 1


# ------------------------------------------------------------------
# Engine: drawdown
# ------------------------------------------------------------------

class TestDrawdown:
    def test_no_drawdown(self):
        trades = [_make_trade("W1", pnl=100)]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert report.max_drawdown == 0.0

    def test_drawdown(self):
        trades = [
            _make_trade("W1", pnl=200),
            _make_trade("L1", pnl=-300),
            _make_trade("W2", pnl=100),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        # equity: 0→200 (peak=200) → -100 (dd=300) → 0 (dd still 300)
        assert report.max_drawdown == 300.0


# ------------------------------------------------------------------
# Engine: confidence analytics
# ------------------------------------------------------------------

class TestConfidenceAnalytics:
    def test_confidence_stats(self):
        trades = [
            _make_trade("C1", confidence=90),
            _make_trade("C2", confidence=85),
            _make_trade("C3", confidence=95),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        cs = report.confidence_stats
        assert cs.average == 90.0
        assert cs.highest == 95.0
        assert cs.lowest == 85.0
        assert cs.median == 90.0

    def test_confidence_distribution(self):
        trades = [
            _make_trade("E1", confidence=96, result=TradeResult.WIN, pnl=100),
            _make_trade("E2", confidence=91, result=TradeResult.WIN, pnl=150),
            _make_trade("A1", confidence=87, result=TradeResult.LOSS, pnl=-50),
            _make_trade("B1", confidence=76, result=TradeResult.WIN, pnl=80),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert len(report.confidence_stats.distribution) == 6
        elite_bucket = report.confidence_stats.distribution[0]
        assert elite_bucket.label == "95-100"
        assert elite_bucket.count == 1


# ------------------------------------------------------------------
# Engine: grade distribution
# ------------------------------------------------------------------

class TestGradeDistribution:
    def test_grades(self):
        trades = [
            _make_trade("E1", confidence=96, result=TradeResult.WIN, pnl=100),
            _make_trade("A1", confidence=87, result=TradeResult.WIN, pnl=150),
            _make_trade("B1", confidence=78, result=TradeResult.LOSS, pnl=-50),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert len(report.grade_distribution) == 6
        labels = [g.label for g in report.grade_distribution]
        assert labels == ["Elite", "A+", "A", "B", "C", "D"]
        elite = report.grade_distribution[0]
        assert elite.count == 1


# ------------------------------------------------------------------
# Engine: strategy performance
# ------------------------------------------------------------------

class TestStrategyPerformance:
    def test_strategies(self):
        trades = [
            _make_trade("S1", strategy="ema_cross", result=TradeResult.WIN, pnl=100, confidence=88),
            _make_trade("S2", strategy="ema_cross", result=TradeResult.LOSS, pnl=-50, confidence=82),
            _make_trade("S3", strategy="rsi_reversion", result=TradeResult.WIN, pnl=200, confidence=92),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert len(report.strategy_performance) == 2
        # rsi_reversion has higher total_pnl (200 vs 50), should be first
        assert report.strategy_performance[0].strategy_id == "rsi_reversion"
        assert report.strategy_performance[0].total_pnl == 200.0


# ------------------------------------------------------------------
# Engine: time analysis
# ------------------------------------------------------------------

class TestTimeAnalysis:
    def test_hourly_stats(self):
        trades = [
            _make_trade("H1", entry_time=datetime.datetime(2025, 1, 1, 10, 30), result=TradeResult.WIN, pnl=100),
            _make_trade("H2", entry_time=datetime.datetime(2025, 1, 1, 10, 45), result=TradeResult.LOSS, pnl=-50),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert len(report.hourly_stats) == 1
        assert report.hourly_stats[0].count == 2
        assert report.hourly_stats[0].win_rate == 50.0

    def test_daily_stats(self):
        trades = [
            _make_trade("D1", entry_time=datetime.datetime(2025, 1, 6, 10, 0), result=TradeResult.WIN, pnl=100),  # Monday
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert len(report.daily_stats) == 1
        assert report.daily_stats[0].label == "Monday"


# ------------------------------------------------------------------
# Engine: indicator analytics
# ------------------------------------------------------------------

class TestIndicatorAnalytics:
    def test_adx_buckets(self):
        trades = [
            _make_trade("A1", adx=15, result=TradeResult.WIN, pnl=100),
            _make_trade("A2", adx=22, result=TradeResult.LOSS, pnl=-50),
            _make_trade("A3", adx=28, result=TradeResult.WIN, pnl=150),
            _make_trade("A4", adx=35, result=TradeResult.WIN, pnl=200),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert len(report.adx_buckets) == 4
        assert report.adx_buckets[0].label == "ADX <20"
        assert report.adx_buckets[0].count == 1

    def test_volume_buckets(self):
        trades = [
            _make_trade("V1", volume_status="High", result=TradeResult.WIN, pnl=100),
            _make_trade("V2", volume_status="Low", result=TradeResult.LOSS, pnl=-50),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        vol_labels = [b.label for b in report.volume_buckets]
        assert "High" in vol_labels
        assert "Low" in vol_labels

    def test_vwap_buckets(self):
        trades = [
            _make_trade("V1"),
            _make_trade("V2"),
        ]
        # Manually override vwap_status
        trades[0] = trades[0].model_copy(update={"vwap_status": "Above"})
        trades[1] = trades[1].model_copy(update={"vwap_status": "Below"})
        engine = PerformanceEngine()
        report = engine.compute(trades)
        vwap_labels = [b.label for b in report.vwap_buckets]
        assert "Above" in vwap_labels
        assert "Below" in vwap_labels


# ------------------------------------------------------------------
# Engine: equity curve
# ------------------------------------------------------------------

class TestEquityCurve:
    def test_equity_curve(self):
        trades = [
            _make_trade("E1", pnl=100),
            _make_trade("E2", pnl=-50),
            _make_trade("E3", pnl=75),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert len(report.equity_curve) == 3
        assert report.equity_curve[0].equity == 100.0
        assert report.equity_curve[1].equity == 50.0
        assert report.equity_curve[2].equity == 125.0


# ------------------------------------------------------------------
# Engine: monthly
# ------------------------------------------------------------------

class TestMonthly:
    def test_monthly_stats(self):
        trades = [
            _make_trade("M1", entry_time=datetime.datetime(2025, 1, 15, 10, 0), exit_time=datetime.datetime(2025, 1, 15, 10, 30), pnl=100, result=TradeResult.WIN),
            _make_trade("M2", entry_time=datetime.datetime(2025, 1, 20, 10, 0), exit_time=datetime.datetime(2025, 1, 20, 10, 30), pnl=-50, result=TradeResult.LOSS),
            _make_trade("M3", entry_time=datetime.datetime(2025, 2, 5, 10, 0), exit_time=datetime.datetime(2025, 2, 5, 10, 30), pnl=200, result=TradeResult.WIN),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)
        assert len(report.monthly_stats) == 2
        assert report.monthly_stats[0].month == "2025-01"
        assert report.monthly_stats[0].trades == 2
        assert report.monthly_stats[1].month == "2025-02"
        assert report.monthly_stats[1].total_pnl == 200.0


# ------------------------------------------------------------------
# Storage
# ------------------------------------------------------------------

class TestTradeStorage:
    def test_save_and_list(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            storage = TradeStorage(trade_dir=tmpdir)
            trade = _make_trade("S1", entry_time=datetime.datetime(2025, 7, 15, 10, 0), exit_time=datetime.datetime(2025, 7, 15, 11, 0))
            storage.save_trade(trade)
            trades = storage.list_trades()
            assert len(trades) == 1
            assert trades[0].trade_id == "S1"

    def test_filter_by_date(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            storage = TradeStorage(trade_dir=tmpdir)
            t1 = _make_trade("T1", entry_time=datetime.datetime(2025, 7, 14, 10, 0), exit_time=datetime.datetime(2025, 7, 14, 11, 0))
            t2 = _make_trade("T2", entry_time=datetime.datetime(2025, 7, 15, 10, 0), exit_time=datetime.datetime(2025, 7, 15, 11, 0))
            storage.save_trade(t1)
            storage.save_trade(t2)
            trades = storage.list_trades(start=datetime.datetime(2025, 7, 15, 0, 0))
            assert len(trades) == 1
            assert trades[0].trade_id == "T2"

    def test_filter_by_strategy(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            storage = TradeStorage(trade_dir=tmpdir)
            t1 = _make_trade("S1", strategy="ema_cross")
            t2 = _make_trade("S2", strategy="rsi_reversion")
            storage.save_trade(t1)
            storage.save_trade(t2)
            trades = storage.list_trades(strategy="ema_cross")
            assert len(trades) == 1
            assert trades[0].trade_id == "S1"

    def test_empty_storage(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            storage = TradeStorage(trade_dir=tmpdir)
            trades = storage.list_trades()
            assert trades == []


# ------------------------------------------------------------------
# Exporters
# ------------------------------------------------------------------

class TestExporters:
    def _report(self) -> PerformanceReport:
        trades = [
            _make_trade("W1", result=TradeResult.WIN, pnl=100, confidence=92),
            _make_trade("L1", result=TradeResult.LOSS, pnl=-50, confidence=78),
        ]
        engine = PerformanceEngine()
        return engine.compute(trades)

    def test_export_json(self):
        report = self._report()
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "report.json")
            result = export_json(report, path)
            assert os.path.exists(result)
            with open(result) as f:
                data = json.load(f)
            assert data["total_records"] == 2
            assert data["win_rate"] == 50.0

    def test_export_csv(self):
        report = self._report()
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "report.csv")
            result = export_csv(report, path)
            assert os.path.exists(result)
            # Check summary CSV too
            summary_path = path.replace(".csv", "_summary.csv")
            assert os.path.exists(summary_path)

    def test_export_markdown(self):
        report = self._report()
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "report.md")
            result = export_markdown(report, path)
            assert os.path.exists(result)
            content = Path(result).read_text()
            assert "PROJECT ALPHA" in content
            assert "Win Rate" in content

    def test_export_excel(self):
        report = self._report()
        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "report.xlsx")
            result = export_excel(report, path)
            assert os.path.exists(result)


# ------------------------------------------------------------------
# Integration: full pipeline
# ------------------------------------------------------------------

class TestFullPipeline:
    def test_compute_and_export_json(self):
        trades = [
            _make_trade("P1", confidence=96, result=TradeResult.WIN, pnl=200, strategy="indicator_alignment"),
            _make_trade("P2", confidence=87, result=TradeResult.WIN, pnl=150, strategy="ema_cross"),
            _make_trade("P3", confidence=78, result=TradeResult.LOSS, pnl=-80, strategy="ema_cross"),
            _make_trade("P4", confidence=92, result=TradeResult.WIN, pnl=180, strategy="indicator_alignment"),
            _make_trade("P5", confidence=65, result=TradeResult.LOSS, pnl=-60, strategy="rsi_reversion"),
        ]
        engine = PerformanceEngine()
        report = engine.compute(trades)

        assert report.executed_trades == 5
        assert report.win_rate == 60.0
        assert report.total_pnl == 390.0
        assert report.confidence_stats.average == pytest.approx(83.6, abs=0.1)

        with tempfile.TemporaryDirectory() as tmpdir:
            path = os.path.join(tmpdir, "full_report.json")
            export_json(report, path)
            with open(path) as f:
                data = json.load(f)
            assert data["executed_trades"] == 5
            assert len(data["equity_curve"]) == 5
            assert len(data["strategy_performance"]) == 3
