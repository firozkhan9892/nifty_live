"""Signals endpoint — returns current signal and signal history.

Reuses the existing SignalService, MarketDataGate, MarketSession, and
EvidenceStore. No new business logic — pure HTTP adapter.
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


@router.get("/signals")
async def get_signals(
    ctx: BootstrapDep,
    symbol: str = Query(default="NIFTY"),
    limit: int = Query(default=20, ge=1, le=100),
) -> dict[str, Any]:
    """Return current signal + signal history for the dashboard.

    Combines:
    1. Live signal evaluation (same as Telegram /next)
    2. Historical signal records from EvidenceStore
    """
    from alpha.runtime.runner import _compute_market_snapshot, _compute_sl_target

    now = utc_now()
    provider = ctx.market_data_provider

    # ── Current Signal ──────────────────────────────────────────────
    current: dict[str, Any] = {
        "symbol": symbol,
        "timestamp": now.isoformat(),
        "market_status": _session_status(now),
        "action": None,
        "confidence": None,
        "entry": None,
        "sl": None,
        "target": None,
        "strategy": "",
        "reason": "",
        "rejected": False,
        "rejection_reason": "",
        "indicators": {},
        "error": None,
    }

    if provider is None:
        current["error"] = "Market data provider not available"
    else:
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
            current["error"] = str(exc)
            candles = []

        if candles:
            gate = MarketDataGate(ctx.config)
            gate_result = gate.evaluate(candles, now=now)
            if gate_result.blocked:
                current["error"] = gate_result.reason
            else:
                price = candles[-1].close
                current["entry"] = price
                indicators = _compute_market_snapshot(candles, ctx.config)
                current["indicators"] = {
                    "adx": indicators.get("ADX"),
                    "rsi": indicators.get("RSI"),
                    "vwap": indicators.get("VWAP"),
                    "volume": indicators.get("Volume"),
                    "vol_ratio": indicators.get("Vol_Ratio"),
                    "atr": indicators.get("ATR"),
                    "ema_fast": indicators.get("EMA_Fast"),
                    "ema_slow": indicators.get("EMA_Slow"),
                    "market_score": indicators.get("Market_Score", 0),
                }

                if ctx.signal_service:
                    try:
                        signals = await ctx.signal_service.evaluate(
                            candles=candles,
                            instrument=symbol,
                            timeframe="5m",
                        )
                        if signals:
                            sig = signals[0]
                            current["action"] = (
                                sig.action.value
                                if hasattr(sig.action, "value")
                                else str(sig.action)
                            )
                            current["confidence"] = (
                                round(sig.confidence * 100)
                                if sig.confidence <= 1.0
                                else round(sig.confidence)
                            )
                            current["strategy"] = (
                                sig.strategy_id if hasattr(sig, "strategy_id") else ""
                            )
                            current["reason"] = sig.reason
                            current["rejected"] = sig.rejected
                            current["rejection_reason"] = sig.rejection_reason

                            atr_val = indicators.get("ATR", 0)
                            if atr_val and current["action"] in ("BUY", "SELL"):
                                sq = ctx.config.signal_quality
                                sl, target, _ = _compute_sl_target(
                                    price, atr_val, current["action"],
                                    sl_multiplier=sq.sl_atr_multiplier,
                                    target_rr_ratio=sq.target_rr_ratio,
                                )
                                current["sl"] = sl
                                current["target"] = target
                    except Exception:
                        logger.exception("Signal evaluation failed for %s", symbol)

    # ── Signal History from EvidenceStore ───────────────────────────
    history: list[dict[str, Any]] = []
    if ctx.evidence_journal is not None:
        try:
            store = ctx.evidence_journal.store
            records = store.list_records(symbol=symbol)
            records.sort(key=lambda r: r.timestamp, reverse=True)
            for rec in records[:limit]:
                history.append({
                    "signal_id": rec.signal_id,
                    "timestamp": rec.timestamp.isoformat(),
                    "symbol": rec.symbol,
                    "action": rec.action,
                    "direction": rec.direction,
                    "strategy": rec.strategy_id,
                    "confidence": rec.confidence,
                    "entry_price": rec.entry_price,
                    "stop_loss": rec.stop_loss,
                    "target1": rec.target1,
                    "target2": rec.target2,
                    "exit_price": rec.exit_price,
                    "exit_time": rec.exit_time.isoformat() if rec.exit_time else None,
                    "outcome": rec.outcome.value,
                    "realized_pnl": rec.realized_pnl,
                    "rejection_reason": rec.rejection_reason,
                    "market_regime": rec.market_regime.value,
                })
        except Exception:
            logger.exception("Failed to load signal history")

    return {
        "current": current,
        "history": history,
        "history_count": len(history),
    }


def _session_status(now: _dt.datetime) -> str:
    if _session.is_market_open(now):
        return "OPEN"
    if _session.is_pre_market(now):
        return "PRE-MARKET"
    if _session.is_post_market(now):
        return "POST-MARKET"
    return "CLOSED"
