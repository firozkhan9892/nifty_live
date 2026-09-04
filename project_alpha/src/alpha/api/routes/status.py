"""Status endpoint — returns runtime state and configuration."""

from __future__ import annotations

from fastapi import APIRouter

from alpha.api.deps import BootstrapDep

router = APIRouter()


@router.get("/status")
async def get_status(ctx: BootstrapDep) -> dict:
    """Return current runtime status and configuration.

    Returns:
        Dictionary with runtime state, config summary, and safety flags.
    """
    from alpha.common.utils import utc_now

    config = ctx.config

    return {
        "status": "running",
        "timestamp": utc_now().isoformat(),
        "mode": config.system.mode,
        "broker": config.execution.broker,
        "safety": {
            "enable_live_trading": config.angel_one.enable_live_trading,
            "candle_freshness_seconds": config.data.safety.candle_freshness_seconds,
        },
        "components": {
            "market_data_provider": type(ctx.market_data_provider).__name__
            if ctx.market_data_provider
            else None,
            "signal_service": type(ctx.signal_service).__name__
            if ctx.signal_service
            else None,
            "portfolio_service": type(ctx.portfolio_service).__name__
            if ctx.portfolio_service
            else None,
            "risk_engine": type(ctx.risk_engine).__name__
            if ctx.risk_engine
            else None,
            "execution_service": type(ctx.execution_service).__name__
            if ctx.execution_service
            else None,
            "monitoring": type(ctx.monitoring).__name__
            if ctx.monitoring
            else None,
        },
    }


@router.get("/config")
async def get_config(ctx: BootstrapDep) -> dict:
    """Return sanitized configuration (no secrets).

    Returns:
        Dictionary with non-sensitive config values.
    """
    config = ctx.config

    return {
        "system": {
            "mode": config.system.mode,
            "name": config.system.name,
        },
        "execution": {
            "broker": config.execution.broker,
            "mode": config.execution.mode,
        },
        "data": {
            "nse_source": config.data.nse.source,
            "feed_enabled": config.data.feed.feed_enabled,
        },
        "signals": {
            "min_confidence": config.signals.min_confidence,
            "paper_min_confidence": config.signals.paper_min_confidence,
        },
        "risk": {
            "max_daily_loss_pct": config.risk.max_daily_loss_pct,
            "max_drawdown_pct": config.risk.max_drawdown_pct,
            "max_position_size_lots": config.risk.max_position_size_lots,
            "max_open_positions": config.risk.max_open_positions,
            "max_trades_per_day": config.risk.max_trades_per_day,
            "kill_switch_enabled": config.risk.kill_switch_enabled,
        },
        "angel_one": {
            "enable_live_trading": config.angel_one.enable_live_trading,
            "exchange": config.angel_one.exchange,
        },
    }
