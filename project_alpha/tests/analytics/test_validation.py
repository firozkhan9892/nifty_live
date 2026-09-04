"""Tests for validation pipeline, report generator, and data cache."""

import datetime
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest

from alpha.backtest.models import BacktestConfig, BacktestMode, BacktestStatistics
from alpha.intelligence.market_data.models import Candle, TimeFrame
from alpha.validation.report_generator import generate_report
from alpha.validation.validation import (
    ThresholdResult,
    ValidationPipeline,
    ValidationReport,
    _compute_composite_score,
)


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------


def _make_candle(
    instrument: str = "NIFTY",
    ts: datetime.datetime | None = None,
    close: float = 100.0,
    volume: int = 10000,
) -> Candle:
    ts = ts or datetime.datetime(2024, 1, 1, 10, 0)
    return Candle(
        instrument=instrument,
        interval=TimeFrame.D1,
        open=close - 1.0,
        high=close + 1.0,
        low=close - 2.0,
        close=close,
        volume=volume,
        timestamp=ts,
        is_complete=True,
    )


def _make_candles(n: int = 60, start: datetime.date | None = None) -> list[Candle]:
    if start is None:
        start = datetime.date(2024, 1, 1)
    candles = []
    for i in range(n):
        ts = datetime.datetime.combine(start + datetime.timedelta(days=i), datetime.time(10, 0))
        candles.append(_make_candle(ts=ts, close=100.0 + i * 0.5))
    return candles


def _make_stats(
    sharpe: float = 1.0,
    pf: float = 1.5,
    win_rate: float = 0.55,
    max_dd_pct: float = 5.0,
    total_trades: int = 20,
    **kwargs,
) -> BacktestStatistics:
    defaults = dict(
        total_return=0.15,
        total_return_pct=15.0,
        cagr=0.10,
        annualized_volatility=0.12,
        sharpe_ratio=sharpe,
        sortino_ratio=1.5,
        calmar_ratio=2.0,
        max_drawdown=50000.0,
        max_drawdown_pct=max_dd_pct,
        total_trades=total_trades,
        winners=int(total_trades * win_rate),
        losers=total_trades - int(total_trades * win_rate),
        win_rate=win_rate,
        profit_factor=pf,
        expectancy=500.0,
        avg_win=2000.0,
        avg_loss=-1000.0,
        largest_win=10000.0,
        largest_loss=-5000.0,
        consecutive_wins=5,
        consecutive_losses=3,
        avg_holding_bars=3.0,
        exposure_pct=40.0,
        avg_mae=200.0,
        avg_mfe=800.0,
        final_capital=1_150_000.0,
        total_commission=0.0,
    )
    defaults.update(kwargs)
    return BacktestStatistics(**defaults)


# ------------------------------------------------------------------
# Composite score
# ------------------------------------------------------------------


class TestCompositeScore:
    def test_perfect_score(self) -> None:
        stats = _make_stats(sharpe=4.0, pf=5.0, win_rate=1.0, max_dd_pct=0.0)
        score = _compute_composite_score(stats)
        # 0.4*1.0 + 0.3*1.0 + 0.2*1.0 - 0.1*1.0 = 0.8
        assert score == pytest.approx(0.8, abs=0.01)

    def test_zero_score(self) -> None:
        stats = _make_stats(sharpe=-2.0, pf=0.0, win_rate=0.0, max_dd_pct=100.0)
        score = _compute_composite_score(stats)
        assert score < 0.1

    def test_good_strategy_beats_bad(self) -> None:
        good = _make_stats(sharpe=2.0, pf=2.5, win_rate=0.65, max_dd_pct=3.0)
        bad = _make_stats(sharpe=0.2, pf=0.8, win_rate=0.40, max_dd_pct=25.0)
        assert _compute_composite_score(good) > _compute_composite_score(bad)

    def test_weighted_correctly(self) -> None:
        s1 = _make_stats(sharpe=4.0, pf=5.0, win_rate=1.0, max_dd_pct=0.0)
        s2 = _make_stats(sharpe=-2.0, pf=0.0, win_rate=0.0, max_dd_pct=100.0)
        score1 = _compute_composite_score(s1)
        score2 = _compute_composite_score(s2)
        # s1 should have significantly higher composite than s2
        assert score1 > score2


# ------------------------------------------------------------------
# ThresholdResult / ValidationReport dataclasses
# ------------------------------------------------------------------


class TestDataclasses:
    def test_threshold_result_creation(self) -> None:
        tr = ThresholdResult(
            strategy_id="test",
            threshold=85.0,
            period_label="2024-2024",
            result=MagicMock(),
            composite_score=0.75,
        )
        assert tr.strategy_id == "test"
        assert tr.threshold == 85.0

    def test_validation_report_creation(self) -> None:
        report = ValidationReport(
            periods=[("2024-01-01", "2024-12-31")],
            threshold_levels=[80.0, 85.0, 90.0],
            recommended_threshold=85.0,
            recommended_reason="Best overall",
        )
        assert len(report.periods) == 1
        assert report.recommended_threshold == 85.0


# ------------------------------------------------------------------
# Report generator
# ------------------------------------------------------------------


class TestReportGenerator:
    def _make_report(self) -> ValidationReport:
        return ValidationReport(
            periods=[("2018-01-01", "2022-12-31"), ("2023-01-01", "2026-12-31")],
            threshold_levels=[75.0, 80.0, 85.0, 90.0, 95.0],
            strategy_validations=[],
            recommended_threshold=85.0,
            recommended_reason="Highest composite score",
            run_timestamp="2026-07-16T12:00:00",
        )

    def test_markdown_generation(self) -> None:
        report = self._make_report()
        md = generate_report(report, fmt="markdown")
        assert "Alpha Validation Report" in md
        assert "85%" in md
        assert "Recommended Threshold" in md

    def test_html_generation(self) -> None:
        report = self._make_report()
        html_content = generate_report(report, fmt="html")
        assert "<!DOCTYPE html>" in html_content
        assert "Alpha Validation Report" in html_content
        assert "<style>" in html_content

    def test_markdown_with_threshold_results(self) -> None:
        report = self._make_report()
        tr = ThresholdResult(
            strategy_id="ema_crossover_v1",
            threshold=85.0,
            period_label="2018-2022",
            result=MagicMock(statistics=_make_stats()),
            composite_score=0.72,
        )
        sv = MagicMock(strategy_id="ema_crossover_v1", best_threshold=85.0, best_composite_score=0.72, threshold_results=[tr])
        report.strategy_validations = [sv]
        md = generate_report(report, fmt="markdown")
        assert "ema_crossover_v1" in md
        assert "Threshold Sweep" in md

    def test_markdown_with_combined(self) -> None:
        report = self._make_report()
        sv = MagicMock(strategy_id="combined", best_threshold=80.0, best_composite_score=0.65, threshold_results=[])
        report.combined_validation = sv
        md = generate_report(report, fmt="markdown")
        assert "Combined" in md

    def test_html_with_data_rows(self) -> None:
        report = self._make_report()
        tr = ThresholdResult(
            strategy_id="rsi_mean_reversion_v1",
            threshold=85.0,
            period_label="2018-2022",
            result=MagicMock(statistics=_make_stats(sharpe=1.2, pf=1.8, win_rate=0.58)),
            composite_score=0.68,
        )
        sv = MagicMock(strategy_id="rsi_mean_reversion_v1", best_threshold=85.0, best_composite_score=0.68, threshold_results=[tr])
        report.strategy_validations = [sv]
        html_content = generate_report(report, fmt="html")
        assert "rsi_mean_reversion_v1" in html_content


# ------------------------------------------------------------------
# ValidationPipeline (unit tests with mocked backtest)
# ------------------------------------------------------------------


class TestValidationPipeline:
    """Test the pipeline orchestration logic using mocks."""

    def test_recommend_threshold_basic(self) -> None:
        pipeline = ValidationPipeline()
        report = ValidationReport(
            periods=[("2018-01-01", "2022-12-31")],
            threshold_levels=[80.0, 85.0, 90.0],
            strategy_validations=[],
        )
        threshold, reason = pipeline._recommend_threshold(report)
        assert threshold == 85.0
        assert "default" in reason.lower() or "no valid" in reason.lower()

    def test_recommend_threshold_with_data(self) -> None:
        pipeline = ValidationPipeline()
        sv = MagicMock(
            strategy_id="test",
            best_threshold=80.0,
            best_composite_score=0.75,
        )
        report = ValidationReport(
            periods=[("2018-01-01", "2022-12-31")],
            threshold_levels=[80.0, 85.0],
            strategy_validations=[sv],
        )
        threshold, reason = pipeline._recommend_threshold(report)
        assert threshold == 80.0
        assert "test" in reason.lower() or "composite" in reason.lower()

    def test_recommend_threshold_clamped_min(self) -> None:
        pipeline = ValidationPipeline()
        sv = MagicMock(
            strategy_id="test",
            best_threshold=50.0,
            best_composite_score=0.80,
        )
        report = ValidationReport(
            periods=[("2018-01-01", "2022-12-31")],
            threshold_levels=[50.0, 80.0],
            strategy_validations=[sv],
        )
        threshold, _ = pipeline._recommend_threshold(report)
        assert threshold >= 80.0

    def test_recommend_threshold_clamped_max(self) -> None:
        pipeline = ValidationPipeline()
        sv = MagicMock(
            strategy_id="test",
            best_threshold=99.0,
            best_composite_score=0.80,
        )
        report = ValidationReport(
            periods=[("2018-01-01", "2022-12-31")],
            threshold_levels=[95.0, 99.0],
            strategy_validations=[sv],
        )
        threshold, _ = pipeline._recommend_threshold(report)
        assert threshold <= 95.0

    def test_recommend_prefers_combined(self) -> None:
        pipeline = ValidationPipeline()
        sv_ind = MagicMock(
            strategy_id="indicator_alignment_v1",
            best_threshold=85.0,
            best_composite_score=0.60,
        )
        cv = MagicMock(
            strategy_id="combined",
            best_threshold=80.0,
            best_composite_score=0.85,
        )
        report = ValidationReport(
            periods=[("2018-01-01", "2022-12-31")],
            threshold_levels=[80.0, 85.0],
            strategy_validations=[sv_ind],
            combined_validation=cv,
        )
        threshold, _ = pipeline._recommend_threshold(report)
        assert threshold == 80.0


# ------------------------------------------------------------------
# Data cache (unit tests with mocked yfinance)
# ------------------------------------------------------------------


class TestDataCache:
    def test_cache_creation(self) -> None:
        from alpha.validation.data_cache import NiftyDataCache
        cache = NiftyDataCache(csv_path="/tmp/test_cache.csv")
        assert cache.csv_path == Path("/tmp/test_cache.csv")

    def test_cache_age_none_when_missing(self) -> None:
        from alpha.validation.data_cache import NiftyDataCache
        cache = NiftyDataCache(csv_path="/tmp/nonexistent_cache_xyz.csv")
        assert cache.get_cache_age_hours() is None

    def test_filter_dates(self) -> None:
        from alpha.validation.data_cache import NiftyDataCache
        cache = NiftyDataCache()
        candles = [
            _make_candle(ts=datetime.datetime(2024, 1, 1, 10, 0)),
            _make_candle(ts=datetime.datetime(2024, 6, 15, 10, 0)),
            _make_candle(ts=datetime.datetime(2025, 1, 1, 10, 0)),
        ]
        filtered = cache._filter_dates(candles, datetime.date(2024, 3, 1), datetime.date(2024, 12, 31))
        assert len(filtered) == 1
        assert filtered[0].timestamp.month == 6

    def test_to_candles(self) -> None:
        from alpha.validation.data_cache import NiftyDataCache
        import pandas as pd
        cache = NiftyDataCache(symbol="NIFTY")
        df = pd.DataFrame({
            "timestamp": ["2024-01-01", "2024-01-02"],
            "open": [99.0, 100.0],
            "high": [101.0, 102.0],
            "low": [98.0, 99.0],
            "close": [100.0, 101.0],
            "volume": [10000, 12000],
        })
        candles = cache._to_candles(df)
        assert len(candles) == 2
        assert candles[0].instrument == "NIFTY"
        assert candles[1].close == 101.0

    def test_validate_df_removes_duplicates(self) -> None:
        from alpha.validation.data_cache import NiftyDataCache
        import pandas as pd
        cache = NiftyDataCache()
        df = pd.DataFrame({
            "timestamp": ["2024-01-01", "2024-01-01", "2024-01-02"],
            "open": [99.0, 99.0, 100.0],
            "high": [101.0, 101.0, 102.0],
            "low": [98.0, 98.0, 99.0],
            "close": [100.0, 100.0, 101.0],
            "volume": [10000, 10000, 12000],
        })
        validated = cache._validate_df(df)
        assert len(validated) == 2
