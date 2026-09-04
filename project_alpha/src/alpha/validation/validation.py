"""Historical validation pipeline for Project Alpha.

Runs BacktestEngine across multiple strategies, periods, and threshold
levels to assess signal quality and recommend optimal min_confidence.

Usage::

    from alpha.validation.validation import ValidationPipeline

    pipeline = ValidationPipeline()
    report = await pipeline.run(
        periods=[("2018-01-01", "2022-12-31"), ("2023-01-01", "2026-12-31")],
        threshold_levels=[75, 80, 85, 90, 95],
    )
"""

from __future__ import annotations

import asyncio
import datetime
import logging
from dataclasses import dataclass, field
from typing import Any

from alpha.backtest.engine import BacktestEngine
from alpha.backtest.models import BacktestConfig, BacktestMode, BacktestResult, BacktestStatistics
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.intelligence.market_data.models import Candle, TimeFrame
from alpha.intelligence.signals.service import SignalService
from alpha.portfolio.service import PortfolioService
from alpha.risk.engine import RiskEngine
from alpha.execution.paper_broker import PaperBrokerAdapter
from alpha.execution.service import ExecutionService

logger = logging.getLogger(__name__)


@dataclass
class ThresholdResult:
    """Backtest result for a specific strategy + threshold combination."""
    strategy_id: str
    threshold: float
    period_label: str
    result: BacktestResult
    composite_score: float = 0.0


@dataclass
class StrategyValidation:
    """Aggregated validation results for a single strategy."""
    strategy_id: str
    threshold_results: list[ThresholdResult] = field(default_factory=list)
    best_threshold: float = 0.0
    best_composite_score: float = 0.0


@dataclass
class ValidationReport:
    """Complete validation report across all strategies and periods."""
    periods: list[tuple[str, str]]
    threshold_levels: list[float]
    strategy_validations: list[StrategyValidation] = field(default_factory=list)
    combined_validation: StrategyValidation | None = None
    recommended_threshold: float = 0.0
    recommended_reason: str = ""
    run_timestamp: str = ""


def _compute_composite_score(stats: BacktestStatistics) -> float:
    """Compute composite score for ranking: 0.4*Sharpe + 0.3*PF + 0.2*WinRate - 0.1*MaxDD.
    
    All metrics are normalized to [0, 1] range before weighting.
    """
    # Sharpe: typical range [-2, 4], clamp to [0, 1]
    sharpe_norm = max(0.0, min(1.0, (stats.sharpe_ratio + 2) / 6.0))
    
    # Profit factor: [0, 5], clamp to [0, 1]
    pf_norm = max(0.0, min(1.0, stats.profit_factor / 5.0))
    
    # Win rate: already [0, 1]
    win_rate_norm = stats.win_rate
    
    # Max drawdown: 0% = best (1.0), 100% = worst (0.0)
    dd_norm = max(0.0, 1.0 - stats.max_drawdown_pct / 100.0)
    
    return 0.4 * sharpe_norm + 0.3 * pf_norm + 0.2 * win_rate_norm - 0.1 * dd_norm


def _build_backtest_services(
    strategy_ids: list[str],
    alpha_config: AlphaConfig,
    min_confidence: float = 85.0,
) -> tuple[SignalService, RiskEngine, ExecutionService, PortfolioService]:
    """Build fresh services for a single backtest run."""
    event_bus = EventBus()
    audit_logger = AuditLogger()

    # Import all available strategies
    from alpha.intelligence.signals.strategies import (
        BreakoutStrategy,
        EmaCrossoverStrategy,
        RsiMeanReversionStrategy,
        VwapTrendStrategy,
    )
    from alpha.intelligence.signals.strategies.indicator_alignment import IndicatorAlignmentStrategy

    strategy_map = {
        "ema_crossover_v1": EmaCrossoverStrategy,
        "rsi_mean_reversion_v1": RsiMeanReversionStrategy,
        "breakout_v1": BreakoutStrategy,
        "vwap_trend_v1": VwapTrendStrategy,
        "indicator_alignment_v1": IndicatorAlignmentStrategy,
    }

    strategy_instances = []
    for sid in strategy_ids:
        cls = strategy_map.get(sid)
        if cls is not None:
            strategy_instances.append(cls())

    signal_svc = SignalService(
        strategies=strategy_instances,
        event_bus=event_bus,
        audit_logger=audit_logger,
        min_confidence=min_confidence,
        dedup_cooldown_minutes=0,
    )

    alpha_config_copy = alpha_config.model_copy(deep=True)
    alpha_config_copy.signals.min_confidence = min_confidence
    # Increase exposure limit for backtest: NIFTY lot (75 × ~10K = ~750K) needs >50% of 1M capital
    alpha_config_copy.risk.max_portfolio_exposure_pct = 90.0

    portfolio_svc = PortfolioService(
        event_bus=event_bus,
        audit_logger=audit_logger,
        config=alpha_config_copy,
    )
    risk_engine = RiskEngine(
        portfolio_service=portfolio_svc,
        config=alpha_config_copy,
        event_bus=event_bus,
        audit_logger=audit_logger,
    )
    exec_svc = ExecutionService(
        broker=PaperBrokerAdapter(),
        event_bus=event_bus,
        audit_logger=audit_logger,
        config=alpha_config_copy,
    )

    return signal_svc, risk_engine, exec_svc, portfolio_svc


class ValidationPipeline:
    """Orchestrates historical validation across strategies and thresholds."""

    def __init__(
        self,
        alpha_config: AlphaConfig | None = None,
        symbol: str = "NIFTY",
    ) -> None:
        self._alpha_config = alpha_config or AlphaConfig()
        self._symbol = symbol

    async def run(
        self,
        candles: list[Candle],
        periods: list[tuple[str, str]] | None = None,
        threshold_levels: list[float] | None = None,
        strategy_ids: list[str] | None = None,
        include_combined: bool = True,
    ) -> ValidationReport:
        """Run full validation pipeline.

        Args:
            candles: Full historical candle data (all dates).
            periods: List of (start, end) date strings for yearly splits.
            threshold_levels: Confidence thresholds to test.
            strategy_ids: Strategies to validate (default: all 5).
            include_combined: Whether to test combined strategy set.

        Returns:
            ValidationReport with all results and recommendations.
        """
        if periods is None:
            periods = [
                ("2018-01-01", "2022-12-31"),
                ("2023-01-01", "2026-12-31"),
            ]
        if threshold_levels is None:
            threshold_levels = [75.0, 80.0, 85.0, 90.0, 95.0]
        if strategy_ids is None:
            strategy_ids = [
                "ema_crossover_v1",
                "rsi_mean_reversion_v1",
                "breakout_v1",
                "vwap_trend_v1",
                "indicator_alignment_v1",
            ]

        report = ValidationReport(
            periods=periods,
            threshold_levels=threshold_levels,
            run_timestamp=datetime.datetime.now().isoformat(),
        )

        # Run each strategy individually
        for sid in strategy_ids:
            logger.info("Validating strategy: %s", sid)
            sv = await self._validate_strategy(
                candles=candles,
                strategy_ids=[sid],
                periods=periods,
                threshold_levels=threshold_levels,
            )
            report.strategy_validations.append(sv)

        # Run combined strategies
        if include_combined:
            logger.info("Validating combined strategy set")
            combined = await self._validate_strategy(
                candles=candles,
                strategy_ids=strategy_ids,
                periods=periods,
                threshold_levels=threshold_levels,
            )
            report.combined_validation = combined

        # Recommend threshold from all results
        report.recommended_threshold, report.recommended_reason = self._recommend_threshold(report)

        return report

    async def _validate_strategy(
        self,
        candles: list[Candle],
        strategy_ids: list[str],
        periods: list[tuple[str, str]],
        threshold_levels: list[float],
    ) -> StrategyValidation:
        """Run backtests for one strategy (or combined) across all periods and thresholds."""
        strategy_label = "+".join(strategy_ids) if len(strategy_ids) > 1 else strategy_ids[0]
        sv = StrategyValidation(strategy_id=strategy_label)

        for start_str, end_str in periods:
            start_date = datetime.date.fromisoformat(start_str)
            end_date = datetime.date.fromisoformat(end_str)
            period_label = f"{start_date.year}-{end_date.year}"

            period_candles = [
                c for c in candles
                if start_date <= c.timestamp.date() <= end_date
            ]
            # Include extra lookback candles before period start (80 days for confidence engine)
            lookback_start = start_date - datetime.timedelta(days=80)
            pre_period_candles = [
                c for c in candles
                if lookback_start <= c.timestamp.date() < start_date
            ]
            all_period_candles = pre_period_candles + period_candles
            if len(period_candles) < 10:
                logger.warning("Insufficient data for period %s: %d candles", period_label, len(period_candles))
                continue

            for threshold in threshold_levels:
                logger.info(
                    "  Period %s, threshold %.0f (%d candles)",
                    period_label, threshold, len(period_candles),
                )
                result = await self._run_backtest(
                    candles=all_period_candles,
                    strategy_ids=strategy_ids,
                    min_confidence=threshold,
                    start_date=start_date,
                    end_date=end_date,
                )
                composite = _compute_composite_score(result.statistics)
                tr = ThresholdResult(
                    strategy_id=strategy_label,
                    threshold=threshold,
                    period_label=period_label,
                    result=result,
                    composite_score=composite,
                )
                sv.threshold_results.append(tr)

        # Find best threshold across all periods (highest average composite)
        if sv.threshold_results:
            threshold_scores: dict[float, list[float]] = {}
            for tr in sv.threshold_results:
                threshold_scores.setdefault(tr.threshold, []).append(tr.composite_score)
            
            best_threshold = max(
                threshold_scores.keys(),
                key=lambda t: sum(threshold_scores[t]) / len(threshold_scores[t]),
            )
            sv.best_threshold = best_threshold
            sv.best_composite_score = sum(threshold_scores[best_threshold]) / len(threshold_scores[best_threshold])

        return sv

    async def _run_backtest(
        self,
        candles: list[Candle],
        strategy_ids: list[str],
        min_confidence: float,
        start_date: datetime.date,
        end_date: datetime.date,
    ) -> BacktestResult:
        """Run a single backtest with given parameters."""
        signal_svc, risk_engine, exec_svc, portfolio_svc = _build_backtest_services(
            strategy_ids=strategy_ids,
            alpha_config=self._alpha_config,
            min_confidence=min_confidence,
        )

        config = BacktestConfig(
            start_date=start_date,
            end_date=end_date,
            initial_capital=1_000_000.0,
            symbols=[self._symbol],
            timeframe="1d",
            execution_mode=BacktestMode.PAPER,
            lot_size=75,
        )

        engine = BacktestEngine(
            signal_service=signal_svc,
            risk_engine=risk_engine,
            execution_service=exec_svc,
            portfolio_service=portfolio_svc,
            config=config,
            alpha_config=self._alpha_config,
        )

        # Group candles by instrument
        candles_by_instrument: dict[str, list[Candle]] = {}
        for c in candles:
            candles_by_instrument.setdefault(c.instrument, []).append(c)

        return await engine.run(candles_by_instrument)

    def _recommend_threshold(self, report: ValidationReport) -> tuple[float, str]:
        """Recommend best threshold based on composite scores.
        
        Returns (threshold, reason_text).
        """
        # Collect all strategies' best threshold and score
        candidates: list[tuple[float, float, str]] = []

        for sv in report.strategy_validations:
            if sv.best_threshold > 0:
                candidates.append((sv.best_threshold, sv.best_composite_score, sv.strategy_id))

        if report.combined_validation and report.combined_validation.best_threshold > 0:
            cv = report.combined_validation
            candidates.append((cv.best_threshold, cv.best_composite_score, "combined"))

        if not candidates:
            return 85.0, "No valid data — using default 85%"

        # Pick the threshold with highest composite score
        candidates.sort(key=lambda x: x[1], reverse=True)
        best_threshold, best_score, best_source = candidates[0]

        # Sanity check: don't recommend below 80% or above 95%
        best_threshold = max(80.0, min(95.0, best_threshold))

        reason = (
            f"Best threshold: {best_threshold:.0f}% "
            f"(composite: {best_score:.3f}, source: {best_source})"
        )
        return best_threshold, reason
