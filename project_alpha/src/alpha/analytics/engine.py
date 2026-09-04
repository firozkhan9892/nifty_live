"""Performance computation engine.

Reads TradeRecord lists and computes all analytics:
general stats, performance metrics, confidence/grade distributions,
strategy comparisons, time analysis, indicator analytics, equity curve.
"""

from __future__ import annotations

import datetime
import math
from collections import defaultdict
from typing import Any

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


def _bucket_label(value: float, ranges: list[tuple[float, float, str]]) -> str:
    """Return the bucket label for a numeric value."""
    for lo, hi, label in ranges:
        if lo <= value < hi:
            return label
    return ranges[-1][2]


def _compute_grade(confidence: float) -> str:
    if confidence >= 95:
        return "Elite"
    if confidence >= 90:
        return "A+"
    if confidence >= 85:
        return "A"
    if confidence >= 75:
        return "B"
    if confidence >= 65:
        return "C"
    return "D"


class PerformanceEngine:
    """Compute performance analytics from trade records."""

    def compute(self, trades: list[TradeRecord]) -> PerformanceReport:
        """Generate a full PerformanceReport from a list of trades."""
        report = PerformanceReport()
        if not trades:
            return report

        report.total_records = len(trades)
        report.trades = trades

        closed = [t for t in trades if t.result != TradeResult.OPEN and t.result != TradeResult.CANCELLED]
        report.executed_trades = len(closed)
        report.cancelled_trades = len([t for t in trades if t.result == TradeResult.CANCELLED])

        report.buy_count = len([t for t in trades if t.side == "BUY"])
        report.sell_count = len([t for t in trades if t.side == "SELL"])

        if closed:
            report.period_start = min(t.entry_time for t in closed if t.entry_time)
            report.period_end = max(
                (t.exit_time for t in closed if t.exit_time),
                default=report.period_start,
            )

        self._compute_performance(report, closed)
        self._compute_confidence(report, trades)
        self._compute_grades(report, closed)
        self._compute_strategy(report, closed)
        self._compute_time_analysis(report, closed)
        self._compute_indicator_analytics(report, closed)
        self._compute_equity_curve(report, closed)
        self._compute_monthly(report, closed)

        return report

    # ------------------------------------------------------------------
    # Performance
    # ------------------------------------------------------------------

    def _compute_performance(self, r: PerformanceReport, closed: list[TradeRecord]) -> None:
        if not closed:
            return

        wins = [t for t in closed if t.result in (TradeResult.WIN, TradeResult.TARGET1, TradeResult.TARGET2)]
        losses = [t for t in closed if t.result == TradeResult.LOSS or t.result == TradeResult.STOPLOSS]
        breakeven = [t for t in closed if t.result == TradeResult.BREAKEVEN]

        r.wins = len(wins)
        r.losses = len(losses)
        r.win_rate = round(r.wins / len(closed) * 100, 1) if closed else 0.0
        r.loss_rate = round(r.losses / len(closed) * 100, 1) if closed else 0.0

        r.total_pnl = round(sum(t.pnl for t in closed), 2)
        r.gross_profit = round(sum(t.pnl for t in wins), 2) if wins else 0.0
        r.gross_loss = round(abs(sum(t.pnl for t in losses)), 2) if losses else 0.0

        r.avg_profit = round(r.gross_profit / len(wins), 2) if wins else 0.0
        r.avg_loss = round(r.gross_loss / len(losses), 2) if losses else 0.0

        # Profit factor
        r.profit_factor = round(r.gross_profit / r.gross_loss, 2) if r.gross_loss > 0 else (
            float("inf") if r.gross_profit > 0 else 0.0
        )

        # Expectancy = (win_rate * avg_profit) - (loss_rate * avg_loss)
        wr = r.win_rate / 100.0
        lr = r.loss_rate / 100.0
        r.expectancy = round(wr * r.avg_profit - lr * r.avg_loss, 2)

        # Average risk/reward
        rr_vals = [t.risk_reward for t in closed if t.risk_reward is not None]
        r.avg_risk_reward = round(sum(rr_vals) / len(rr_vals), 2) if rr_vals else 0.0

        # Average duration
        durations = [t.duration_minutes for t in closed if t.duration_minutes is not None]
        r.avg_trade_duration = round(sum(durations) / len(durations), 1) if durations else 0.0

        # Max drawdown
        r.max_drawdown, r.max_drawdown_pct = self._compute_max_drawdown(closed)

        # Recovery factor
        r.recovery_factor = round(r.total_pnl / r.max_drawdown, 2) if r.max_drawdown > 0 else 0.0

        # Sharpe ratio (daily returns proxy)
        r.sharpe_ratio = self._compute_sharpe(closed)

    def _compute_max_drawdown(self, closed: list[TradeRecord]) -> tuple[float, float]:
        """Compute max drawdown in absolute and percentage terms."""
        if not closed:
            return 0.0, 0.0

        equity = 0.0
        peak = 0.0
        max_dd = 0.0

        for t in sorted(closed, key=lambda x: x.exit_time or x.entry_time or datetime.datetime.min):
            equity += t.pnl
            if equity > peak:
                peak = equity
            dd = peak - equity
            if dd > max_dd:
                max_dd = dd

        max_dd_pct = round(max_dd / peak * 100, 2) if peak > 0 else 0.0
        return round(max_dd, 2), max_dd_pct

    def _compute_sharpe(self, closed: list[TradeRecord], risk_free_rate: float = 0.0) -> float:
        """Compute annualized Sharpe ratio from trade returns."""
        if len(closed) < 2:
            return 0.0

        returns = [t.pnl_pct for t in closed if t.pnl_pct != 0]
        if not returns:
            return 0.0

        avg_r = sum(returns) / len(returns)
        std_r = math.sqrt(sum((r - avg_r) ** 2 for r in returns) / len(returns))
        if std_r == 0:
            return 0.0

        excess = avg_r - risk_free_rate
        return round(excess / std_r * math.sqrt(252), 2)

    # ------------------------------------------------------------------
    # Confidence
    # ------------------------------------------------------------------

    def _compute_confidence(self, r: PerformanceReport, trades: list[TradeRecord]) -> None:
        confs = [t.confidence for t in trades]
        if not confs:
            return

        sorted_confs = sorted(confs)
        n = len(sorted_confs)
        median = sorted_confs[n // 2] if n % 2 else (sorted_confs[n // 2 - 1] + sorted_confs[n // 2]) / 2

        r.confidence_stats = ConfidenceStats(
            average=round(sum(confs) / n, 1),
            median=round(median, 1),
            highest=round(max(confs), 1),
            lowest=round(min(confs), 1),
        )

        # Distribution buckets
        bucket_ranges = [
            (95, 101, "95-100"),
            (90, 95, "90-94"),
            (85, 90, "85-89"),
            (80, 85, "80-84"),
            (75, 80, "75-79"),
            (0, 75, "Below 75"),
        ]
        closed = [t for t in trades if t.result != TradeResult.OPEN and t.result != TradeResult.CANCELLED]
        bucket_map: dict[str, list[TradeRecord]] = defaultdict(list)
        for t in closed:
            for lo, hi, label in bucket_ranges:
                if lo <= t.confidence < hi:
                    bucket_map[label].append(t)
                    break

        for _, _, label in bucket_ranges:
            bucket_trades = bucket_map.get(label, [])
            count = len(bucket_trades)
            r.confidence_stats.distribution.append(
                self._make_bucket_stats(label, bucket_trades)
            )

    # ------------------------------------------------------------------
    # Grades
    # ------------------------------------------------------------------

    def _compute_grades(self, r: PerformanceReport, closed: list[TradeRecord]) -> None:
        grade_order = ["Elite", "A+", "A", "B", "C", "D"]
        bucket_map: dict[str, list[TradeRecord]] = defaultdict(list)
        for t in closed:
            g = _compute_grade(t.confidence)
            bucket_map[g].append(t)

        for grade in grade_order:
            bt = bucket_map.get(grade, [])
            r.grade_distribution.append(self._make_bucket_stats(grade, bt))

    # ------------------------------------------------------------------
    # Strategy
    # ------------------------------------------------------------------

    def _compute_strategy(self, r: PerformanceReport, closed: list[TradeRecord]) -> None:
        strat_map: dict[str, list[TradeRecord]] = defaultdict(list)
        for t in closed:
            sid = t.strategy or "unknown"
            strat_map[sid].append(t)

        for sid, trades in strat_map.items():
            r.strategy_performance.append(StrategyStats(
                strategy_id=sid,
                trades=len(trades),
                win_rate=round(self._win_rate(trades), 1),
                profit_factor=round(self._profit_factor(trades), 2),
                avg_confidence=round(sum(t.confidence for t in trades) / len(trades), 1),
                avg_rr=round(self._avg_rr(trades), 2),
                total_pnl=round(sum(t.pnl for t in trades), 2),
            ))

        r.strategy_performance.sort(key=lambda s: s.total_pnl, reverse=True)

    # ------------------------------------------------------------------
    # Time analysis
    # ------------------------------------------------------------------

    def _compute_time_analysis(self, r: PerformanceReport, closed: list[TradeRecord]) -> None:
        if not closed:
            return

        # Hourly
        hourly: dict[int, list[TradeRecord]] = defaultdict(list)
        for t in closed:
            if t.entry_time:
                hourly[t.entry_time.hour].append(t)

        for hour in range(24):
            bt = hourly.get(hour, [])
            if bt:
                label = f"{hour:02d}:00-{hour:02d}:59"
                r.hourly_stats.append(TimeBucketStats(
                    label=label,
                    count=len(bt),
                    win_rate=round(self._win_rate(bt), 1),
                    avg_pnl=round(sum(t.pnl for t in bt) / len(bt), 2),
                    total_pnl=round(sum(t.pnl for t in bt), 2),
                ))

        # Day of week
        day_names = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
        daily: dict[int, list[TradeRecord]] = defaultdict(list)
        for t in closed:
            if t.entry_time:
                daily[t.entry_time.weekday()].append(t)

        for d in range(7):
            bt = daily.get(d, [])
            if bt:
                r.daily_stats.append(TimeBucketStats(
                    label=day_names[d],
                    count=len(bt),
                    win_rate=round(self._win_rate(bt), 1),
                    avg_pnl=round(sum(t.pnl for t in bt) / len(bt), 2),
                    total_pnl=round(sum(t.pnl for t in bt), 2),
                ))

    # ------------------------------------------------------------------
    # Indicator analytics
    # ------------------------------------------------------------------

    def _compute_indicator_analytics(self, r: PerformanceReport, closed: list[TradeRecord]) -> None:
        if not closed:
            return

        # ADX buckets
        adx_ranges = [
            (0, 20, "ADX <20"),
            (20, 25, "ADX 20-25"),
            (25, 30, "ADX 25-30"),
            (30, 101, "ADX >=30"),
        ]
        adx_map: dict[str, list[TradeRecord]] = defaultdict(list)
        for t in closed:
            if t.adx is not None:
                label = _bucket_label(t.adx, adx_ranges)
                adx_map[label].append(t)
        for _, _, label in adx_ranges:
            r.adx_buckets.append(self._make_bucket_stats(label, adx_map.get(label, [])))

        # RSI buckets
        rsi_ranges = [
            (0, 30, "RSI <30"),
            (30, 40, "RSI 30-40"),
            (40, 50, "RSI 40-50"),
            (50, 60, "RSI 50-60"),
            (60, 70, "RSI 60-70"),
            (70, 101, "RSI >=70"),
        ]
        rsi_map: dict[str, list[TradeRecord]] = defaultdict(list)
        for t in closed:
            if t.rsi is not None:
                label = _bucket_label(t.rsi, rsi_ranges)
                rsi_map[label].append(t)
        for _, _, label in rsi_ranges:
            r.rsi_buckets.append(self._make_bucket_stats(label, rsi_map.get(label, [])))

        # Volume buckets
        vol_map: dict[str, list[TradeRecord]] = defaultdict(list)
        for t in closed:
            vs = t.volume_status or "Unknown"
            vol_map[vs].append(t)
        for label in ["High", "Normal", "Low", "Unknown"]:
            if label in vol_map:
                r.volume_buckets.append(self._make_bucket_stats(label, vol_map[label]))

        # HTF trend buckets
        htf_map: dict[str, list[TradeRecord]] = defaultdict(list)
        for t in closed:
            ht = t.htf_trend or "Unknown"
            htf_map[ht].append(t)
        for label in ["Bullish", "Bearish", "Neutral", "Unknown"]:
            if label in htf_map:
                r.htf_buckets.append(self._make_bucket_stats(label, htf_map[label]))

        # VWAP buckets
        vwap_map: dict[str, list[TradeRecord]] = defaultdict(list)
        for t in closed:
            vs = t.vwap_status or "Unknown"
            vwap_map[vs].append(t)
        for label in ["Above", "Below", "Near", "Unknown"]:
            if label in vwap_map:
                r.vwap_buckets.append(self._make_bucket_stats(label, vwap_map[label]))

    # ------------------------------------------------------------------
    # Equity curve
    # ------------------------------------------------------------------

    def _compute_equity_curve(self, r: PerformanceReport, closed: list[TradeRecord]) -> None:
        if not closed:
            return

        sorted_trades = sorted(closed, key=lambda t: t.exit_time or t.entry_time or datetime.datetime.min)
        equity = 0.0
        peak = 0.0

        for t in sorted_trades:
            equity += t.pnl
            if equity > peak:
                peak = equity
            dd = peak - equity
            ts = t.exit_time or t.entry_time or datetime.datetime.utcnow()
            r.equity_curve.append(EquityPoint(
                timestamp=ts,
                equity=round(equity, 2),
                pnl=round(t.pnl, 2),
                drawdown=round(dd, 2),
            ))

    # ------------------------------------------------------------------
    # Monthly
    # ------------------------------------------------------------------

    def _compute_monthly(self, r: PerformanceReport, closed: list[TradeRecord]) -> None:
        month_map: dict[str, list[TradeRecord]] = defaultdict(list)
        for t in closed:
            ts = t.exit_time or t.entry_time
            if ts:
                key = ts.strftime("%Y-%m")
                month_map[key].append(t)

        for month_key in sorted(month_map.keys()):
            bt = month_map[month_key]
            wins = len([t for t in bt if t.result in (TradeResult.WIN, TradeResult.TARGET1, TradeResult.TARGET2)])
            r.monthly_stats.append(MonthlyStats(
                month=month_key,
                trades=len(bt),
                wins=wins,
                win_rate=round(wins / len(bt) * 100, 1) if bt else 0.0,
                total_pnl=round(sum(t.pnl for t in bt), 2),
                avg_pnl=round(sum(t.pnl for t in bt) / len(bt), 2) if bt else 0.0,
            ))

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _make_bucket_stats(self, label: str, trades: list[TradeRecord]) -> BucketStats:
        if not trades:
            return BucketStats(label=label)
        return BucketStats(
            label=label,
            count=len(trades),
            win_rate=round(self._win_rate(trades), 1),
            avg_rr=round(self._avg_rr(trades), 2),
            avg_pnl=round(sum(t.pnl for t in trades) / len(trades), 2),
            profit_factor=round(self._profit_factor(trades), 2),
            avg_confidence=round(sum(t.confidence for t in trades) / len(trades), 1),
        )

    def _win_rate(self, trades: list[TradeRecord]) -> float:
        if not trades:
            return 0.0
        wins = len([t for t in trades if t.result in (TradeResult.WIN, TradeResult.TARGET1, TradeResult.TARGET2)])
        return wins / len(trades) * 100.0

    def _profit_factor(self, trades: list[TradeRecord]) -> float:
        gross_profit = sum(t.pnl for t in trades if t.pnl > 0)
        gross_loss = abs(sum(t.pnl for t in trades if t.pnl < 0))
        if gross_loss > 0:
            return gross_profit / gross_loss
        return float("inf") if gross_profit > 0 else 0.0

    def _avg_rr(self, trades: list[TradeRecord]) -> float:
        rr_vals = [t.risk_reward for t in trades if t.risk_reward is not None]
        return sum(rr_vals) / len(rr_vals) if rr_vals else 0.0
