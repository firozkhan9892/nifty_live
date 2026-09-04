"""Dashboard endpoint — returns combined market data + signal for the web dashboard.

Reuses the same services the Telegram bot uses: provider.get_historical_candles(),
_compute_market_snapshot(), signal_service.evaluate(), MarketDataGate, MarketSession.
No new business logic — pure HTTP adapter over existing Python services.
"""

from __future__ import annotations

import datetime as _dt
import logging
from typing import Any

from fastapi import APIRouter, Query

from alpha.api.deps import BootstrapDep
from alpha.common.utils import utc_now
from alpha.intelligence.market_data.exceptions import ProviderConnectionError
from alpha.intelligence.market_data.models import TimeFrame
from alpha.intelligence.market_data.provider import HistoricalCandleRequest
from alpha.intelligence.market_data.session import MarketSession
from alpha.runtime.market_data_gate import MarketDataGate

logger = logging.getLogger(__name__)
router = APIRouter()

_session = MarketSession()


def _market_status_label(now: _dt.datetime) -> str:
    """Return human-readable market status string."""
    if _session.is_market_open(now):
        return "OPEN"
    if _session.is_pre_market(now):
        return "PRE-MARKET"
    if _session.is_post_market(now):
        return "POST-MARKET"
    return "CLOSED"


def _next_open_str(now: _dt.datetime) -> str | None:
    """Return next market open as IST string, or None."""
    nxt = _session.next_market_open(now)
    if nxt is None:
        return None
    ist = nxt + _dt.timedelta(hours=5, minutes=30)
    return ist.strftime("%Y-%m-%d %H:%M IST")


@router.get("/dashboard")
async def get_dashboard(
    ctx: BootstrapDep,
    symbol: str = Query(default="NIFTY", description="Instrument symbol"),
) -> dict[str, Any]:
    """Return combined market snapshot + signal data for the dashboard.

    Fetches fresh candles from the provider, runs indicator computation,
    evaluates signals, computes SL/target, and returns everything in one call.
    This mirrors the Telegram bot's _build_market_message() logic.
    """
    from alpha.runtime.runner import _compute_market_snapshot, _compute_sl_target

    now = utc_now()
    provider = ctx.market_data_provider

    if provider is None:
        return {
            "symbol": symbol,
            "timestamp": now.isoformat(),
            "market_status": _market_status_label(now),
            "error": "Market data provider not available",
            "next_open": _next_open_str(now),
        }

    # Fetch candles — same as Telegram bot
    from_dt = now - _dt.timedelta(days=7)
    request = HistoricalCandleRequest(
        instrument=symbol,
        interval=TimeFrame.M5,
        from_date=from_dt,
        to_date=now,
    )

    try:
        candles = await provider.get_historical_candles(request)
    except ProviderConnectionError as exc:
        logger.error("Dashboard market data unavailable: %s", exc)
        return {
            "symbol": symbol,
            "timestamp": now.isoformat(),
            "market_status": _market_status_label(now),
            "error": f"Market data unavailable: {exc}",
            "price": None,
            "signal": None,
        }

    if not candles:
        return {
            "symbol": symbol,
            "timestamp": now.isoformat(),
            "market_status": _market_status_label(now),
            "error": "No candle data available",
            "price": None,
            "signal": None,
        }

    # Freshness gate
    gate = MarketDataGate(ctx.config)
    gate_result = gate.evaluate(candles, now=now)
    stale = gate_result.blocked
    stale_reason = gate_result.reason if stale else None

    last_candle = candles[-1]
    price = last_candle.close

    # Last candle timestamp in IST
    now_naive = now.replace(tzinfo=None)
    last_candle_ist = last_candle.timestamp + _dt.timedelta(hours=5, minutes=30)
    freshness_seconds = (now_naive - last_candle.timestamp).total_seconds()

    # Compute indicators — same as Telegram bot
    indicators = _compute_market_snapshot(candles, ctx.config)

    # Signal evaluation
    signal_action = None
    signal_confidence = None
    strategy_id = ""
    confidence_adjustments: list[str] = []

    if ctx.signal_service:
        try:
            signals = await ctx.signal_service.evaluate(
                candles=candles,
                instrument=symbol,
                timeframe="5m",
            )
            if signals:
                sig = signals[0]
                signal_action = (
                    sig.action.value if hasattr(sig.action, "value") else str(sig.action)
                )
                signal_confidence = sig.confidence
                strategy_id = sig.strategy_id if hasattr(sig, "strategy_id") else ""
                confidence_adjustments = sig.metadata.get("confidence_adjustments", [])
        except Exception:
            logger.exception("Signal evaluation failed for %s", symbol)

    # SL/Target computation
    sl = None
    target = None
    target2 = None
    atr_val = indicators.get("ATR", 0)
    if atr_val and signal_action:
        sq = ctx.config.signal_quality
        sl, target, target2 = _compute_sl_target(
            price, atr_val, signal_action,
            sl_multiplier=sq.sl_atr_multiplier,
            target_rr_ratio=sq.target_rr_ratio,
        )

    # Confidence percentage
    confidence_pct = None
    if signal_confidence is not None:
        confidence_pct = (
            round(signal_confidence * 100)
            if signal_confidence <= 1.0
            else round(signal_confidence)
        )

    min_conf = ctx.config.signals.effective_min_confidence(ctx.config.execution.mode)
    decision = "NO TRADE"
    decision_reason = ""
    if signal_action:
        if confidence_pct is not None and confidence_pct < min_conf:
            decision = "NO TRADE"
            decision_reason = f"Confidence {confidence_pct}% below {min_conf:.0f}% threshold"
        elif stale:
            decision = "NO TRADE"
            decision_reason = "Market data stale"
        else:
            decision = "TRADE"
            decision_reason = f"Signal qualifies — confidence {confidence_pct}%"

    return {
        "symbol": symbol,
        "timestamp": now.isoformat(),
        "market_status": _market_status_label(now),
        "price": price,
        "last_candle_time": last_candle_ist.strftime("%H:%M IST"),
        "last_candle_timestamp": last_candle.timestamp.isoformat(),
        "freshness_seconds": round(freshness_seconds),
        "freshness_ok": not stale,
        "stale": stale,
        "stale_reason": stale_reason,
        "indicators": {
            "adx": indicators.get("ADX"),
            "rsi": indicators.get("RSI"),
            "vwap": indicators.get("VWAP"),
            "vwap_dev": indicators.get("VWAP_Dev"),
            "ema_fast": indicators.get("EMA_Fast"),
            "ema_slow": indicators.get("EMA_Slow"),
            "ema_gap": indicators.get("EMA_Gap"),
            "volume": indicators.get("Volume"),
            "avg_volume": indicators.get("Avg_Volume"),
            "vol_ratio": indicators.get("Vol_Ratio"),
            "atr": indicators.get("ATR"),
            "market_score": indicators.get("Market_Score", 0),
        },
        "signal": {
            "action": signal_action,
            "confidence": confidence_pct,
            "strategy": strategy_id,
            "entry": price,
            "sl": sl,
            "target": target,
            "target2": target2,
            "decision": decision,
            "decision_reason": decision_reason,
            "confidence_adjustments": confidence_adjustments,
            "min_confidence": min_conf,
        },
        "config": {
            "mode": ctx.config.execution.mode,
            "broker": ctx.config.execution.broker,
            "symbols": ctx.config.runtime.symbols,
        },
    }
