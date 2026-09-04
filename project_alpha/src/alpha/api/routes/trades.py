"""Trades endpoint — returns paper-trade history from TradeStorage.

Wraps the existing TradeStorage. No new business logic.
"""

from __future__ import annotations

import datetime as _dt
import logging

from fastapi import APIRouter, Query

from alpha.api.deps import BootstrapDep
from alpha.common.utils import utc_now

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/trades")
async def get_trades(
    ctx: BootstrapDep,
    symbol: str | None = Query(default=None),
    strategy: str | None = Query(default=None),
    days: int = Query(default=30, ge=1, le=365),
    limit: int = Query(default=50, ge=1, le=500),
) -> dict:
    """Return paper trade history with optional filters."""
    now = utc_now()
    start = now - _dt.timedelta(days=days)

    if ctx.trade_storage is None:
        return {
            "timestamp": now.isoformat(),
            "error": "Trade storage not initialized",
            "trades": [],
            "total_count": 0,
            "filtered_count": 0,
            "summary": _empty_summary(),
        }

    trades = ctx.trade_storage.list_trades(start=start, strategy=strategy, symbol=symbol)
    total = ctx.trade_storage.count()

    trades_dicts = []
    for t in trades[:limit]:
        trades_dicts.append({
            "trade_id": t.trade_id,
            "symbol": t.symbol,
            "strategy": t.strategy,
            "side": t.side,
            "entry_price": t.entry_price,
            "entry_time": t.entry_time.isoformat() if t.entry_time else None,
            "exit_price": t.exit_price,
            "exit_time": t.exit_time.isoformat() if t.exit_time else None,
            "duration_minutes": t.duration_minutes,
            "stop_loss": t.stop_loss,
            "target1": t.target1,
            "target2": t.target2,
            "confidence": t.confidence,
            "grade": t.grade,
            "rsi": t.rsi,
            "adx": t.adx,
            "volume_status": t.volume_status,
            "htf_trend": t.htf_trend,
            "result": t.result.value,
            "pnl": t.pnl,
            "pnl_pct": t.pnl_pct,
            "quantity": t.quantity,
            "risk_reward": t.risk_reward,
        })

    # Summary stats
    closed_results = {"WIN", "LOSS", "TARGET1", "TARGET2", "STOPLOSS", "BREAKEVEN"}
    closed = [t for t in trades if t.result.value in closed_results]
    wins = [t for t in closed if t.result.value in ("WIN", "TARGET1", "TARGET2")]
    losses = [t for t in closed if t.result.value in ("LOSS", "STOPLOSS")]
    total_pnl = sum(t.pnl for t in closed)
    win_rate = (len(wins) / len(closed) * 100) if closed else 0

    return {
        "timestamp": now.isoformat(),
        "error": None,
        "mode": ctx.config.execution.mode,
        "trades": trades_dicts,
        "total_count": total,
        "filtered_count": len(trades_dicts),
        "summary": {
            "total": len(trades),
            "wins": len(wins),
            "losses": len(losses),
            "win_rate": round(win_rate, 1),
            "total_pnl": round(total_pnl, 2),
            "avg_pnl": round(total_pnl / len(closed), 2) if closed else 0,
        },
    }


def _empty_summary() -> dict:
    return {"total": 0, "wins": 0, "losses": 0, "win_rate": 0, "total_pnl": 0, "avg_pnl": 0}
