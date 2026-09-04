"""Portfolio endpoint — returns portfolio state and positions.

Wraps the existing PortfolioService. No new business logic.
"""

from __future__ import annotations

import logging

from fastapi import APIRouter

from alpha.api.deps import BootstrapDep
from alpha.common.utils import utc_now

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/portfolio")
async def get_portfolio(ctx: BootstrapDep) -> dict:
    """Return portfolio snapshot with positions, P&L, and exposure."""
    now = utc_now()

    if ctx.portfolio_service is None:
        return {
            "timestamp": now.isoformat(),
            "error": "Portfolio service not initialized",
            "capital": 0,
            "cash": 0,
            "total_value": 0,
            "total_exposure": 0,
            "exposure_pct": 0,
            "total_pnl": 0,
            "realized_pnl": 0,
            "unrealized_pnl": 0,
            "return_pct": 0,
            "open_positions": [],
            "closed_positions": [],
        }

    portfolio = ctx.portfolio_service.portfolio
    snapshot = ctx.portfolio_service.snapshot()

    # Build open positions list
    open_positions = []
    for pos in portfolio.active_positions:
        open_positions.append({
            "position_id": pos.position_id,
            "instrument": pos.instrument,
            "side": pos.side.value,
            "quantity": pos.quantity,
            "avg_entry_price": pos.avg_entry_price,
            "current_price": pos.current_price,
            "unrealized_pnl": pos.unrealized_pnl,
            "realized_pnl": pos.realized_pnl,
            "total_pnl": pos.total_pnl,
            "return_pct": pos.return_pct,
            "market_value": pos.market_value,
            "cost_basis": pos.cost_basis,
            "strategy_id": pos.strategy_id,
            "opened_at": pos.opened_at.isoformat(),
        })

    # Build closed positions list
    closed_positions = []
    for pos in portfolio.closed_positions:
        closed_positions.append({
            "position_id": pos.position_id,
            "instrument": pos.instrument,
            "side": pos.side.value,
            "quantity": pos.quantity,
            "avg_entry_price": pos.avg_entry_price,
            "realized_pnl": pos.realized_pnl,
            "total_pnl": pos.total_pnl,
            "return_pct": pos.return_pct,
            "strategy_id": pos.strategy_id,
            "opened_at": pos.opened_at.isoformat(),
            "closed_at": pos.closed_at.isoformat() if pos.closed_at else None,
        })

    return {
        "timestamp": now.isoformat(),
        "error": None,
        "capital": portfolio.initial_capital,
        "cash": portfolio.cash,
        "total_value": snapshot.total_value,
        "total_exposure": snapshot.total_exposure,
        "exposure_pct": snapshot.exposure_pct,
        "total_pnl": snapshot.total_pnl,
        "realized_pnl": snapshot.total_realized_pnl,
        "unrealized_pnl": snapshot.total_unrealized_pnl,
        "return_pct": snapshot.return_pct,
        "open_position_count": snapshot.open_position_count,
        "pnl_breakdown": {
            "realized_pnl": snapshot.pnl_breakdown.realized_pnl,
            "unrealized_pnl": snapshot.pnl_breakdown.unrealized_pnl,
            "total_pnl": snapshot.pnl_breakdown.total_pnl,
            "total_commission": snapshot.pnl_breakdown.total_commission,
            "return_pct": snapshot.pnl_breakdown.return_pct,
        },
        "open_positions": open_positions,
        "closed_positions": closed_positions,
    }
