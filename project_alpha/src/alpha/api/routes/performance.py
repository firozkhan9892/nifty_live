"""Performance endpoint — returns full performance report.

Wraps the existing PerformanceEngine and TradeStorage. No new business logic.
"""

from __future__ import annotations

import datetime as _dt
import logging

from fastapi import APIRouter, Query

from alpha.api.deps import BootstrapDep
from alpha.common.utils import utc_now

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/performance")
async def get_performance(
    ctx: BootstrapDep,
    days: int = Query(default=30, ge=1, le=365),
) -> dict:
    """Return full performance report computed from trade records."""
    now = utc_now()
    start = now - _dt.timedelta(days=days)

    if ctx.trade_storage is None:
        return _empty_report(now)

    trades = ctx.trade_storage.list_trades(start=start)
    if not trades:
        return _empty_report(now)

    from alpha.analytics.engine import PerformanceEngine

    engine = PerformanceEngine()
    report = engine.compute(trades)

    return {
        "timestamp": now.isoformat(),
        "period_days": days,
        "total_records": report.total_records,
        "executed_trades": report.executed_trades,
        "wins": report.wins,
        "losses": report.losses,
        "win_rate": report.win_rate,
        "loss_rate": report.loss_rate,
        "total_pnl": report.total_pnl,
        "gross_profit": report.gross_profit,
        "gross_loss": report.gross_loss,
        "avg_profit": report.avg_profit,
        "avg_loss": report.avg_loss,
        "profit_factor": report.profit_factor,
        "expectancy": report.expectancy,
        "max_drawdown": report.max_drawdown,
        "max_drawdown_pct": report.max_drawdown_pct,
        "sharpe_ratio": report.sharpe_ratio,
        "avg_risk_reward": report.avg_risk_reward,
        "avg_trade_duration": report.avg_trade_duration,
        "recovery_factor": report.recovery_factor,
        "confidence_stats": {
            "average": report.confidence_stats.average,
            "median": report.confidence_stats.median,
            "highest": report.confidence_stats.highest,
            "lowest": report.confidence_stats.lowest,
        },
        "strategy_performance": [
            {
                "strategy_id": s.strategy_id,
                "trades": s.trades,
                "win_rate": s.win_rate,
                "profit_factor": s.profit_factor,
                "avg_confidence": s.avg_confidence,
                "avg_rr": s.avg_rr,
                "total_pnl": s.total_pnl,
            }
            for s in report.strategy_performance
        ],
        "monthly_stats": [
            {
                "month": m.month,
                "trades": m.trades,
                "wins": m.wins,
                "win_rate": m.win_rate,
                "total_pnl": m.total_pnl,
                "avg_pnl": m.avg_pnl,
            }
            for m in report.monthly_stats
        ],
        "equity_curve": [
            {
                "timestamp": e.timestamp.isoformat(),
                "equity": e.equity,
                "pnl": e.pnl,
                "drawdown": e.drawdown,
            }
            for e in report.equity_curve
        ],
        "grade_distribution": [
            {"label": g.label, "count": g.count, "win_rate": g.win_rate}
            for g in report.grade_distribution
        ],
    }


def _empty_report(now: _dt.datetime) -> dict:
    return {
        "timestamp": now.isoformat(),
        "total_records": 0,
        "executed_trades": 0,
        "wins": 0,
        "losses": 0,
        "win_rate": 0,
        "total_pnl": 0,
        "profit_factor": 0,
        "sharpe_ratio": 0,
        "max_drawdown": 0,
        "strategy_performance": [],
        "monthly_stats": [],
        "equity_curve": [],
        "grade_distribution": [],
    }
