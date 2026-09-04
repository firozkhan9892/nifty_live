"""Evidence statistics engine.

Computes a full ``EvidenceReport`` from journal ``SignalRecord`` lists:
totals, performance (win rate, profit factor, expectancy, drawdown,
MAE/MFE, holding time), breakdowns by strategy/symbol/direction/
timeframe/regime, confidence-calibration buckets, rejection analytics,
and strategy attribution.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any

from alpha.evidence.models import (
    AttributionStats,
    BreakdownStats,
    CalibrationBucketStats,
    CategoryStats,
    EvidenceReport,
    ReasonCount,
    RejectionAnalytics,
    RejectionCategory,
    SignalOutcome,
    SignalRecord,
)
from alpha.evidence.journal import (
    assign_calibration_bucket,
    calibration_bucket_label,
    categorize_rejection,
)
from alpha.infrastructure.config.models import EvidenceConfig

_WIN_OUTCOME = (SignalOutcome.WIN,)
_LOSS_OUTCOME = (SignalOutcome.LOSS,)


class EvidenceEngine:
    """Compute evidence statistics from signal records."""

    def __init__(self, config: EvidenceConfig | None = None) -> None:
        self._config = config or EvidenceConfig()

    def compute(self, records: list[SignalRecord]) -> EvidenceReport:
        report = EvidenceReport()
        if not records:
            return report

        report.total_records = len(records)
        report.records = records

        report.signals_created = len(records)
        report.signals_rejected = sum(1 for r in records if r.rejection_reason)
        report.signals_accepted = report.signals_created - report.signals_rejected
        report.executed_entries = sum(1 for r in records if r.entry_time is not None)
        report.incomplete_trades = sum(
            1 for r in records if r.outcome == SignalOutcome.OPEN and r.exit_time is None
        )

        timestamps = [r.timestamp for r in records if r.timestamp]
        if timestamps:
            report.period_start = min(timestamps)
            report.period_end = max(timestamps)

        closed = [
            r for r in records
            if r.exit_time is not None
            and r.outcome in (SignalOutcome.WIN, SignalOutcome.LOSS, SignalOutcome.BREAKEVEN)
        ]
        report.closed_trades = len(closed)

        self._compute_performance(report, closed)
        self._compute_calibration(report, closed)
        self._compute_breakdowns(report, closed)
        self._compute_rejections(report, records)
        self._compute_attribution(report, records, closed)

        return report

    # ------------------------------------------------------------------
    # Performance
    # ------------------------------------------------------------------

    def _compute_performance(self, r: EvidenceReport, closed: list[SignalRecord]) -> None:
        if not closed:
            return

        wins = [t for t in closed if t.outcome in _WIN_OUTCOME]
        losses = [t for t in closed if t.outcome in _LOSS_OUTCOME]

        r.total_pnl = round(sum(t.realized_pnl for t in closed), 2)
        r.gross_profit = round(sum(t.realized_pnl for t in wins), 2) if wins else 0.0
        r.gross_loss = round(abs(sum(t.realized_pnl for t in losses)), 2) if losses else 0.0

        r.win_rate = round(len(wins) / len(closed) * 100.0, 1)
        r.avg_profit = round(r.gross_profit / len(wins), 2) if wins else 0.0
        r.avg_loss = round(r.gross_loss / len(losses), 2) if losses else 0.0

        r.profit_factor = round(r.gross_profit / r.gross_loss, 2) if r.gross_loss > 0 else (
            float("inf") if r.gross_profit > 0 else 0.0
        )

        wr = r.win_rate / 100.0
        lr = (len(losses) / len(closed)) if closed else 0.0
        r.expectancy = round(wr * r.avg_profit - lr * r.avg_loss, 2)

        r.payoff_ratio = round(r.avg_profit / r.avg_loss, 2) if r.avg_loss > 0 else (
            float("inf") if r.avg_profit > 0 else 0.0
        )

        r.max_drawdown, r.max_drawdown_pct = self._max_drawdown(closed)

        durations = [t.holding_duration_minutes for t in closed if t.holding_duration_minutes is not None]
        r.avg_holding_minutes = round(sum(durations) / len(durations), 1) if durations else 0.0

        r.avg_mae = round(sum(t.mae for t in closed) / len(closed), 2)
        r.avg_mfe = round(sum(t.mfe for t in closed) / len(closed), 2)
        r.avg_mae_pct = round(sum(t.mae_pct for t in closed) / len(closed), 3)
        r.avg_mfe_pct = round(sum(t.mfe_pct for t in closed) / len(closed), 3)

        rr_vals = [_risk_reward(t) for t in closed if _risk_reward(t) is not None]
        r.avg_risk_reward = round(sum(rr_vals) / len(rr_vals), 2) if rr_vals else 0.0

    def _compute_calibration(self, r: EvidenceReport, closed: list[SignalRecord]) -> None:
        bucket_map: dict[str, list[SignalRecord]] = defaultdict(list)
        for t in closed:
            label = assign_calibration_bucket(t.confidence, self._config.calibration_buckets)
            bucket_map[label].append(t)

        for low, high in self._config.calibration_buckets:
            label = calibration_bucket_label(low, high)
            bucket = bucket_map.get(label, [])
            wins = len([t for t in bucket if t.outcome in _WIN_OUTCOME])
            win_rate = round(wins / len(bucket) * 100.0, 1) if bucket else 0.0
            avg_conf = round(sum(t.confidence for t in bucket) / len(bucket), 1) if bucket else 0.0
            r.calibration.append(CalibrationBucketStats(
                label=label,
                low=low,
                high=high,
                count=len(bucket),
                win_rate=win_rate,
                avg_confidence=avg_conf,
                avg_pnl=round(sum(t.realized_pnl for t in bucket) / len(bucket), 2) if bucket else 0.0,
                calibration_error=round(abs(avg_conf - win_rate), 1) if bucket else 0.0,
            ))

    def _compute_breakdowns(self, r: EvidenceReport, closed: list[SignalRecord]) -> None:
        r.strategy_breakdown = self._breakdown(closed, lambda t: t.strategy_id or "unknown")
        r.symbol_breakdown = self._breakdown(closed, lambda t: t.symbol)
        r.direction_breakdown = self._breakdown(closed, lambda t: t.direction or "UNKNOWN")
        r.timeframe_breakdown = self._breakdown(closed, lambda t: t.timeframe)
        r.regime_breakdown = self._breakdown(closed, lambda t: t.market_regime.value)

    def _breakdown(
        self, closed: list[SignalRecord], key_fn: Any
    ) -> list[BreakdownStats]:
        groups: dict[str, list[SignalRecord]] = defaultdict(list)
        for t in closed:
            groups[key_fn(t)].append(t)

        result: list[BreakdownStats] = []
        for key, trades in groups.items():
            result.append(BreakdownStats(
                key=key,
                count=len(trades),
                win_rate=round(_win_rate(trades), 1),
                profit_factor=round(_profit_factor(trades), 2),
                total_pnl=round(sum(t.realized_pnl for t in trades), 2),
                avg_pnl=round(sum(t.realized_pnl for t in trades) / len(trades), 2),
                avg_confidence=round(sum(t.confidence for t in trades) / len(trades), 1),
                avg_mae=round(sum(t.mae for t in trades) / len(trades), 2),
                avg_mfe=round(sum(t.mfe for t in trades) / len(trades), 2),
            ))
        result.sort(key=lambda s: s.total_pnl, reverse=True)
        return result

    def _compute_rejections(self, r: EvidenceReport, records: list[SignalRecord]) -> None:
        rejected = [t for t in records if t.rejection_reason]
        r.rejections.total_rejected = len(rejected)
        if not rejected:
            return

        by_cat: Counter[str] = Counter()
        for t in rejected:
            cat = t.rejection_category
            if cat == RejectionCategory.UNKNOWN:
                cat = categorize_rejection(t.rejection_reason)
            by_cat[cat.value] += 1
        r.rejections.by_category = [
            CategoryStats(category=cat, count=count)
            for cat, count in sorted(by_cat.items(), key=lambda x: x[1], reverse=True)
        ]

        by_reason: Counter[str] = Counter(t.rejection_reason for t in rejected)
        r.rejections.top_reasons = [
            ReasonCount(reason=reason, count=count)
            for reason, count in by_reason.most_common(10)
        ]

    def _compute_attribution(
        self,
        r: EvidenceReport,
        records: list[SignalRecord],
        closed: list[SignalRecord],
    ) -> None:
        groups: dict[str, list[SignalRecord]] = defaultdict(list)
        for t in records:
            groups[t.strategy_id or "unknown"].append(t)

        for sid, trades in groups.items():
            closed_s = [t for t in closed if (t.strategy_id or "unknown") == sid]
            executed = sum(1 for t in trades if t.entry_time is not None)
            accepted = sum(1 for t in trades if not t.rejection_reason)
            rejected = len(trades) - accepted
            durations = [t.holding_duration_minutes for t in closed_s if t.holding_duration_minutes is not None]
            r.attribution.append(AttributionStats(
                strategy_id=sid,
                signals=len(trades),
                accepted=accepted,
                rejected=rejected,
                executed=executed,
                closed=len(closed_s),
                win_rate=round(_win_rate(closed_s), 1),
                profit_factor=round(_profit_factor(closed_s), 2),
                total_pnl=round(sum(t.realized_pnl for t in closed_s), 2),
                avg_confidence=round(sum(t.confidence for t in trades) / len(trades), 1),
                avg_mae=round(sum(t.mae for t in closed_s) / len(closed_s), 2) if closed_s else 0.0,
                avg_mfe=round(sum(t.mfe for t in closed_s) / len(closed_s), 2) if closed_s else 0.0,
                avg_holding_minutes=round(sum(durations) / len(durations), 1) if durations else 0.0,
            ))
        r.attribution.sort(key=lambda s: s.total_pnl, reverse=True)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _max_drawdown(closed: list[SignalRecord]) -> tuple[float, float]:
        equity = 0.0
        peak = 0.0
        max_dd = 0.0
        for t in sorted(closed, key=lambda x: x.exit_time or x.timestamp):
            equity += t.realized_pnl
            if equity > peak:
                peak = equity
            dd = peak - equity
            if dd > max_dd:
                max_dd = dd
        max_dd_pct = round(max_dd / peak * 100.0, 2) if peak > 0 else 0.0
        return round(max_dd, 2), max_dd_pct


# ---------------------------------------------------------------------------
# Module helpers
# ---------------------------------------------------------------------------


def _win_rate(trades: list[SignalRecord]) -> float:
    if not trades:
        return 0.0
    return len([t for t in trades if t.outcome in _WIN_OUTCOME]) / len(trades) * 100.0


def _profit_factor(trades: list[SignalRecord]) -> float:
    gross_profit = sum(t.realized_pnl for t in trades if t.realized_pnl > 0)
    gross_loss = abs(sum(t.realized_pnl for t in trades if t.realized_pnl < 0))
    if gross_loss > 0:
        return gross_profit / gross_loss
    return float("inf") if gross_profit > 0 else 0.0


def _risk_reward(record: SignalRecord) -> float | None:
    if (
        record.entry_price is None
        or record.entry_price <= 0
        or record.stop_loss is None
        or record.target1 is None
    ):
        return None
    risk = abs(record.stop_loss - record.entry_price)
    if risk <= 0:
        return None
    reward = abs(record.target1 - record.entry_price)
    return round(reward / risk, 2)


def render_markdown(report: EvidenceReport) -> str:
    """Render an EvidenceReport as Markdown for terminal/CLI export."""
    lines = [
        "# PROJECT ALPHA — Evidence & Trade Intelligence Report",
        "",
        f"**Generated:** {report.generated_at.strftime('%Y-%m-%d %H:%M UTC')}",
    ]
    if report.period_start and report.period_end:
        lines.append(
            f"**Period:** {report.period_start.strftime('%Y-%m-%d %H:%M')} → "
            f"{report.period_end.strftime('%Y-%m-%d %H:%M')}"
        )
    lines += [
        "",
        "## Totals",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Signals created | {report.signals_created} |",
        f"| Accepted | {report.signals_accepted} |",
        f"| Rejected | {report.signals_rejected} |",
        f"| Executed entries | {report.executed_entries} |",
        f"| Closed trades | {report.closed_trades} |",
        f"| Incomplete | {report.incomplete_trades} |",
        "",
        "## Performance",
        "",
        "| Metric | Value |",
        "|---|---|",
        f"| Win rate | {report.win_rate}% |",
        f"| Profit factor | {report.profit_factor} |",
        f"| Expectancy | {report.expectancy:,.2f} |",
        f"| Total P&L | {report.total_pnl:,.2f} |",
        f"| Gross profit | {report.gross_profit:,.2f} |",
        f"| Gross loss | {report.gross_loss:,.2f} |",
        f"| Payoff ratio | {report.payoff_ratio} |",
        f"| Max drawdown | {report.max_drawdown:,.2f} ({report.max_drawdown_pct}%) |",
        f"| Avg holding | {report.avg_holding_minutes} min |",
        f"| Avg MAE | {report.avg_mae} pts ({report.avg_mae_pct}%) |",
        f"| Avg MFE | {report.avg_mfe} pts ({report.avg_mfe_pct}%) |",
        f"| Avg risk/reward | {report.avg_risk_reward} |",
        "",
    ]

    if report.calibration:
        lines += [
            "## Confidence Calibration",
            "",
            "| Bucket | Count | Win Rate | Avg Conf | Calib Err | Avg P&L |",
            "|---|---|---|---|---|---|",
        ]
        for b in report.calibration:
            lines.append(
                f"| {b.label} | {b.count} | {b.win_rate}% | {b.avg_confidence} | "
                f"{b.calibration_error} | {b.avg_pnl:,.2f} |"
            )
        lines.append("")

    if report.rejections.total_rejected:
        lines += [
            "## Rejected Signals",
            "",
            f"**Total rejected:** {report.rejections.total_rejected}",
            "",
            "| Category | Count |",
            "|---|---|",
        ]
        for c in report.rejections.by_category:
            lines.append(f"| {c.category} | {c.count} |")
        lines.append("")
        if report.rejections.top_reasons:
            lines += ["| Reason | Count |", "|---|---|"]
            for rc in report.rejections.top_reasons:
                lines.append(f"| {rc.reason} | {rc.count} |")
            lines.append("")

    for title, rows in [
        ("Strategy Attribution", report.attribution),
    ]:
        if not rows:
            continue
        lines += [
            f"## {title}",
            "",
            "| Strategy | Signals | Accepted | Executed | Closed | Win Rate | PF | P&L | Avg MAE | Avg MFE |",
            "|---|---|---|---|---|---|---|---|---|---|",
        ]
        for s in rows:
            lines.append(
                f"| {s.strategy_id} | {s.signals} | {s.accepted} | {s.executed} | {s.closed} | "
                f"{s.win_rate}% | {s.profit_factor} | {s.total_pnl:,.2f} | {s.avg_mae} | {s.avg_mfe} |"
            )
        lines.append("")

    for title, rows in [
        ("Strategy Breakdown", report.strategy_breakdown),
        ("Symbol Breakdown", report.symbol_breakdown),
        ("Direction Breakdown", report.direction_breakdown),
        ("Timeframe Breakdown", report.timeframe_breakdown),
        ("Regime Breakdown", report.regime_breakdown),
    ]:
        if not rows:
            continue
        lines += [
            f"## {title}",
            "",
            "| Key | Count | Win Rate | PF | Total P&L | Avg Conf | Avg MAE | Avg MFE |",
            "|---|---|---|---|---|---|---|---|",
        ]
        for b in rows:
            lines.append(
                f"| {b.key} | {b.count} | {b.win_rate}% | {b.profit_factor} | {b.total_pnl:,.2f} | "
                f"{b.avg_confidence} | {b.avg_mae} | {b.avg_mfe} |"
            )
        lines.append("")

    return "\n".join(lines)
