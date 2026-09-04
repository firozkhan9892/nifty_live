"""Risk endpoint — returns current risk-engine state and limits.

Wraps the existing RiskEngine.export_state() and AlphaConfig risk settings.
No new business logic.
"""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter

from alpha.api.deps import BootstrapDep
from alpha.common.utils import utc_now

logger = logging.getLogger(__name__)
router = APIRouter()


def _serialize_risk_state(state: Any) -> dict:
    """Convert RiskState model to a JSON-safe dict."""
    def _fmt(dt_obj: Any) -> str | None:
        if dt_obj is None:
            return None
        return dt_obj.isoformat()

    return {
        "kill_switch_active": state.kill_switch_active,
        "kill_switch_reason": state.kill_switch_reason,
        "kill_switches": state.kill_switches,
        "daily_realized_pnl": state.daily_realized_pnl,
        "daily_loss_date": _fmt(state.daily_loss_date),
        "cooldown_last_loss_time": _fmt(state.cooldown_last_loss_time),
        "drawdown_peak_value": state.drawdown_peak_value,
        "circuit_breaker_tripped": state.circuit_breaker_tripped,
        "circuit_breaker_reason": state.circuit_breaker_reason,
        "circuit_breaker_session_date": _fmt(state.circuit_breaker_session_date),
    }


@router.get("/risk")
async def get_risk(ctx: BootstrapDep) -> dict:
    """Return current risk-engine state, limits, and kill-switch status."""
    now = utc_now()
    risk_config = ctx.config.risk
    risk_state = None

    if ctx.risk_engine is not None:
        try:
            state = ctx.risk_engine.export_state()
            risk_state = _serialize_risk_state(state)
        except Exception as e:
            logger.error("Failed to export risk state: %s", e)
            risk_state = {"error": str(e)}

    return {
        "timestamp": now.isoformat(),
        "state": risk_state,
        "limits": {
            "max_daily_loss_pct": risk_config.max_daily_loss_pct,
            "max_drawdown_pct": risk_config.max_drawdown_pct,
            "max_position_size_lots": risk_config.max_position_size_lots,
            "max_open_positions": risk_config.max_open_positions,
            "max_portfolio_exposure_pct": risk_config.max_portfolio_exposure_pct,
            "max_trades_per_day": risk_config.max_trades_per_day,
            "cooldown_minutes": risk_config.cooldown_minutes,
            "consecutive_loss_reduction": risk_config.consecutive_loss_reduction,
            "circuit_breaker_drop_pct": risk_config.circuit_breaker_drop_pct,
            "per_trade_risk_pct": risk_config.per_trade_risk_pct,
            "kill_switch_enabled": risk_config.kill_switch_enabled,
        },
    }
