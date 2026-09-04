"""Production runtime runner.

Orchestrates all existing services into one continuously running
application that waits for market open, runs trading cycles, and
shuts down gracefully after market close.
"""

from __future__ import annotations

import asyncio
import datetime
import signal
from typing import Any, cast

import numpy as np

from alpha.analytics.engine import _compute_grade
from alpha.analytics.models import TradeRecord
from alpha.backtest.models import ExitReason
from alpha.cli.bootstrap import BootstrapContext, initialize_application
from alpha.common.events import (
    OrderStatus as EventOrderStatus,
)
from alpha.common.events import (
    RiskDecision,
    RiskDecisionEvent,
    SignalAction,
)
from alpha.common.utils import utc_now
from alpha.infrastructure.config.models import AlphaConfig, SignalQualityConfig
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.intelligence.market_data.models import Candle, TimeFrame
from alpha.intelligence.market_data.provider import HistoricalCandleRequest
from alpha.intelligence.market_data.realtime_feed import RealtimeFeed
from alpha.intelligence.market_data.session import MarketSession
from alpha.intelligence.signals.indicators import adx, atr, ema, rsi, volume_average, vwap
from alpha.intelligence.signals.strategies import (
    BreakoutStrategy,
    EmaCrossoverStrategy,
    RsiMeanReversionStrategy,
    VwapTrendStrategy,
)
from alpha.portfolio.models import Trade, TradeSide
from alpha.runtime.exceptions import RuntimeConfigError
from alpha.runtime.lifecycle import MarketLifecycle
from alpha.runtime.market_data_gate import MarketDataGate
from alpha.runtime.scheduler import Scheduler
from alpha.runtime.state import RuntimeState

logger = get_logger(__name__)

# ── Market update helpers ──────────────────────────────────────────────

_MARKET_UPDATE_HEADER = "Market Update"
ACTIONABLE_SIGNALS = {"BUY", "SELL"}
HEALTH_CHECK_INTERVAL_MINUTES = 15


def _compute_market_snapshot(
    candles: list[Candle],
    config: AlphaConfig,
) -> dict[str, Any]:
    """Compute common indicator values from candle data for display."""
    try:
        close = np.array([c.close for c in candles], dtype=np.float64)
        high = np.array([c.high for c in candles], dtype=np.float64)
        low = np.array([c.low for c in candles], dtype=np.float64)
        vol = np.array([c.volume for c in candles], dtype=np.float64)
    except (TypeError, ValueError):
        return {}

    sc = config.signals
    ind: dict[str, Any] = {}
    proximity_scores: list[float] = []

    if sc.rsi_reversion.enabled and len(candles) >= sc.rsi_reversion.period + 2:
        try:
            rsi_vals = rsi(close, sc.rsi_reversion.period)
            last_rsi = rsi_vals[-1]
            if not np.isnan(last_rsi):
                ind["RSI"] = round(float(last_rsi), 1)
                d_oversold = sc.rsi_reversion.oversold - last_rsi
                d_overbought = last_rsi - sc.rsi_reversion.overbought
                score = (
                    max(d_oversold, d_overbought, 0.0)
                    / max(abs(sc.rsi_reversion.oversold), abs(100 - sc.rsi_reversion.overbought))
                    * 100
                )
                proximity_scores.append(min(score, 100.0))
        except (TypeError, ValueError):
            pass

    if sc.ema_crossover.enabled and len(candles) >= sc.ema_crossover.slow_period + 1:
        try:
            fast = ema(close, sc.ema_crossover.fast_period)
            slow = ema(close, sc.ema_crossover.slow_period)
            if not np.isnan(fast[-1]) and not np.isnan(slow[-1]):
                ind["EMA_Fast"] = round(float(fast[-1]), 1)
                ind["EMA_Slow"] = round(float(slow[-1]), 1)
                gap_pct = abs(fast[-1] - slow[-1]) / max(abs(slow[-1]), 1e-10) * 100
                ind["EMA_Gap"] = round(float(gap_pct), 3)
                proximity_scores.append(max(0.0, 100.0 - gap_pct * 50.0))
        except (TypeError, ValueError):
            pass

    if len(candles) >= 1:
        try:
            vwap_vals = vwap(high, low, close, vol)
            last_vwap = vwap_vals[-1]
            if not np.isnan(last_vwap):
                last_vwap_f = float(last_vwap)
                dev = (float(close[-1]) - last_vwap_f) / last_vwap_f * 100.0
                ind["VWAP"] = round(last_vwap_f, 1)
                ind["VWAP_Dev"] = round(float(dev), 2)
                proximity_scores.append(max(0.0, 100.0 - abs(dev) * 50.0))
        except (TypeError, ValueError):
            pass

    if sc.breakout.enabled and len(candles) >= sc.breakout.lookback:
        try:
            avg_vol = volume_average(vol, sc.breakout.lookback)
            if not np.isnan(avg_vol[-1]) and avg_vol[-1] > 0:
                ratio = float(vol[-1] / avg_vol[-1])
                ind["Volume"] = int(vol[-1])
                ind["Avg_Volume"] = int(avg_vol[-1])
                ind["Vol_Ratio"] = round(ratio, 2)
                proximity_scores.append(min(ratio / 1.5 * 100.0, 100.0) if ratio < 1.5 else 100.0)
        except (TypeError, ValueError):
            pass

    if proximity_scores:
        proximity_scores.sort(reverse=True)
        top_n = min(len(proximity_scores), 2)
        ind["Market_Score"] = round(sum(proximity_scores[:top_n]) / top_n)
    else:
        ind["Market_Score"] = 0

    # ADX
    adx_period = sc.adx_period if hasattr(sc, "adx_period") else 14
    if len(candles) >= adx_period + 2:
        try:
            adx_vals = adx(high, low, close, adx_period)
            last_adx = adx_vals[-1]
            if not np.isnan(last_adx):
                ind["ADX"] = round(float(last_adx), 1)
        except (TypeError, ValueError):
            pass

    # ATR for SL/Target
    if len(candles) >= 15:
        try:
            atr_vals = atr(high, low, close, 14)
            last_atr = atr_vals[-1]
            if not np.isnan(last_atr):
                ind["ATR"] = round(float(last_atr), 1)
        except (TypeError, ValueError):
            pass

    return ind


def _is_trend_confirmed(
    signal_action: str,
    indicators: dict[str, Any],
) -> bool:
    """Check EMA alignment and VWAP deviation support the signal direction."""
    ema_fast = indicators.get("EMA_Fast")
    ema_slow = indicators.get("EMA_Slow")
    vwap_dev = indicators.get("VWAP_Dev")

    if signal_action in ("BUY", "buy", "BULLISH"):
        ema_ok = ema_fast is not None and ema_slow is not None and ema_fast > ema_slow
        vwap_ok = vwap_dev is not None and vwap_dev > 0
        return ema_ok and vwap_ok

    if signal_action in ("SELL", "sell", "BEARISH"):
        ema_ok = ema_fast is not None and ema_slow is not None and ema_fast < ema_slow
        vwap_ok = vwap_dev is not None and vwap_dev < 0
        return ema_ok and vwap_ok

    return False


def _pick_reason(
    indicators: dict[str, Any],
    min_signal_confidence: float,
    trend_ok: bool = True,
) -> str:
    """Pick the highest-priority applicable reason.

    Priority:
        1. Confidence below threshold
        2. Trend not confirmed
        3. Volume below average
        4. RSI neutral
        5. Price too close to VWAP
        6. EMA alignment weak
        7. Waiting for breakout
        8. Waiting for candle close
    """
    market_score = indicators.get("Market_Score", 0)

    if market_score < min_signal_confidence * 0.7:
        return "Confidence below threshold"

    if not trend_ok:
        return "Trend not confirmed"

    vol_ratio = indicators.get("Vol_Ratio")
    if vol_ratio is not None and vol_ratio < 0.8:
        return "Volume below average"

    rsi = indicators.get("RSI")
    if rsi is not None and 40 <= rsi <= 60:
        return "RSI neutral"

    vwap_dev = indicators.get("VWAP_Dev")
    if vwap_dev is not None and abs(vwap_dev) < 0.1:
        return "Price too close to VWAP"

    ema_gap = indicators.get("EMA_Gap")
    if ema_gap is not None and ema_gap < 0.05:
        return "EMA alignment weak"

    return "Waiting for candle close"


def _compute_sl_target_full(
    price: float,
    atr_value: float,
    signal_action: str | None,
    sl_multiplier: float = 1.5,
    target_rr_ratio: float = 2.0,
    target2_rr_ratio: float = 3.5,
    target3_rr_ratio: float = 5.0,
) -> tuple[float | None, float | None, float | None, float | None]:
    """Compute SL, Target 1, Target 2, and Target 3 from ATR and R:R ratios.

    Returns (sl, target1, target2, target3).
    """
    if atr_value <= 0 or price <= 0:
        return (None, None, None, None)
    sl_distance = atr_value * sl_multiplier
    t1_distance = sl_distance * target_rr_ratio
    t2_distance = sl_distance * target2_rr_ratio
    t3_distance = sl_distance * target3_rr_ratio
    if signal_action in ("BUY", "buy", "BULLISH"):
        return (
            round(price - sl_distance, 1),
            round(price + t1_distance, 1),
            round(price + t2_distance, 1),
            round(price + t3_distance, 1),
        )
    if signal_action in ("SELL", "sell", "BEARISH"):
        return (
            round(price + sl_distance, 1),
            round(price - t1_distance, 1),
            round(price - t2_distance, 1),
            round(price - t3_distance, 1),
        )
    return (None, None, None, None)


def _compute_sl_target(
    price: float,
    atr_value: float,
    signal_action: str | None,
    sl_multiplier: float = 1.5,
    target_rr_ratio: float = 2.0,
    target2_rr_ratio: float = 3.5,
) -> tuple[float | None, float | None, float | None]:
    """Compute SL, Target 1, and Target 2 from ATR and risk-reward ratios.

    Returns (sl, target1, target2).  Thin wrapper over
    :func:`_compute_sl_target_full` (kept for backward compatibility with
    callers/tests that only need three levels).
    """
    return _compute_sl_target_full(
        price,
        atr_value,
        signal_action,
        sl_multiplier=sl_multiplier,
        target_rr_ratio=target_rr_ratio,
        target2_rr_ratio=target2_rr_ratio,
    )[:3]


def _fmt_money(value: float | None) -> str:
    """Format a price as an Indian-rupee money string, or ``--`` when missing."""
    if value is None:
        return "--"
    if value == int(value):
        return f"\u20b9{value:,.0f}"
    return f"\u20b9{value:,.1f}"


def _display_symbol(symbol: str) -> str:
    return symbol.replace("NIFTY", "Nifty").replace("BANKNIFTY", "BankNifty")


def _norm_side(side: object) -> str:
    """Normalise a TradeSide / string / SignalAction into BUY or SELL."""
    s = str(side).upper()
    if "BUY" in s or "BULLISH" in s:
        return "BUY"
    return "SELL"


def _format_entry_signal_message(
    symbol: str,
    side: object,
    entry: float | None,
    sl: float | None,
    target1: float | None,
    target2: float | None,
    target3: float | None,
    confidence_pct: float | None,
    rr_ratio: float | None,
    trailing_enabled: bool,
    breakeven: bool,
) -> str:
    """Build the rich BUY/SELL entry Telegram message (Entry/SL/T1/T2/T3)."""
    display = _display_symbol(symbol)
    is_buy = _norm_side(side) == "BUY"
    signal_label = "BUY" if is_buy else "SELL"
    emoji = "\U0001f535" if is_buy else "\U0001f534"  # 🟢 / 🔴
    trend = "BULLISH" if is_buy else "BEARISH"
    conf = f"{confidence_pct:.0f}%" if confidence_pct is not None else "--"
    rr = f"1:{rr_ratio:g}" if rr_ratio is not None else "--"
    lines = [
        f"{emoji} {display} \u2014 {signal_label}",
        "",
        f"\U0001f4cd Entry: {_fmt_money(entry)}",
        f"\U0001f6d1 Stop Loss: {_fmt_money(sl)}",
        "",
        f"\U0001f3af Target 1: {_fmt_money(target1)}",
        f"\U0001f3af Target 2: {_fmt_money(target2)}",
        f"\U0001f3af Target 3: {_fmt_money(target3)}",
        "",
        f"\U0001f4ca Confidence: {conf}",
        f"\U0001f4c8 Trend: {trend}",
        f"\u26a1 Risk/Reward: {rr}",
        "",
        f"\U0001f504 Trailing: {'Activates after Target 1' if trailing_enabled else 'OFF'}",
        f"\U0001f512 Breakeven protection: {'ON' if breakeven else 'OFF'}",
        "",
        f"Decision: {signal_label}",
    ]
    return "\n".join(lines)


def _format_target_hit_message(
    symbol: str,
    side: object,
    target_label: str,
    entry: float | None,
    current: float | None,
    target: float | None,
    *,
    trailing_activated: bool = False,
    new_sl: float | None = None,
    next_target: float | None = None,
) -> str:
    """Build a Target 1 / Target 2 / Target 3 hit Telegram message."""
    display = _display_symbol(symbol)
    if target_label == "TARGET 3":
        return "\n".join([
            f"\U0001f3c6 {display} \u2014 {target_label} HIT",
            f"Entry: {_fmt_money(entry)}",
            f"Exit: {_fmt_money(current)}",
            "\U0001f3af Final target reached",
            "\u2705 Trade completed",
        ])
    if target_label == "TARGET 1":
        lines = [
            f"\u2705 {display} \u2014 {target_label} HIT",
            f"Entry: {_fmt_money(entry)}",
            f"Current: {_fmt_money(current)}",
            f"Target 1: {_fmt_money(target)}",
        ]
        if trailing_activated:
            lines += [
                "\U0001f504 Trailing SL ACTIVATED",
                f"\U0001f512 New SL: {_fmt_money(new_sl)}",
                f"\U0001f3af Next Target: {_fmt_money(next_target)}",
            ]
        return "\n".join(lines)
    # TARGET 2
    return "\n".join([
        f"\U0001f3af {display} \u2014 {target_label} HIT",
        f"Entry: {_fmt_money(entry)}",
        f"Current: {_fmt_money(current)}",
        "\u2705 Profit protected",
        f"\U0001f3af Next Target: {_fmt_money(next_target)}",
        f"\U0001f504 Trailing SL: {_fmt_money(new_sl)}",
    ])


def _format_trailing_sl_hit_message(
    symbol: str, entry: float | None, exit_price: float | None
) -> str:
    display = _display_symbol(symbol)
    return "\n".join([
        f"\U0001f6d1 {display} \u2014 TRAILING SL HIT",
        f"Entry: {_fmt_money(entry)}",
        f"Exit: {_fmt_money(exit_price)}",
        "\u2705 Profit protected",
        "\U0001f4ca Result: PROFIT",
    ])


def _format_static_sl_hit_message(
    symbol: str, entry: float | None, exit_price: float | None
) -> str:
    display = _display_symbol(symbol)
    return "\n".join([
        f"\U0001f6d1 {display} \u2014 STOP LOSS HIT",
        f"Entry: {_fmt_money(entry)}",
        f"Exit: {_fmt_money(exit_price)}",
        "\u274c Trade closed",
        "\U0001f4ca Result: LOSS",
    ])


def _format_final_target_message(
    symbol: str,
    side: object,
    label: str,
    entry: float | None,
    price: float | None,
    target: float | None,
) -> str:
    """Build the final-target-hit message when the position is closed at a target."""
    display = _display_symbol(symbol)
    return "\n".join([
        f"\U0001f3c6 {display} \u2014 {label} HIT (FINAL)",
        f"Entry: {_fmt_money(entry)}",
        f"Exit: {_fmt_money(price)}",
        f"{label}: {_fmt_money(target)}",
        "\u2705 Trade completed",
    ])


def _apply_trailing(
    levels: dict[str, float | None],
    price: float,
    side: TradeSide,
    sq: SignalQualityConfig,
) -> bool:
    """Ratchet the tracked SL behind price once a position is favourably advanced.

    Mutates ``levels`` in place, raising ``levels["sl"]`` for a long and
    lowering it for a short. Returns ``True`` when trailing is active so the
    caller should use the trailed ``sl`` (and Target 2) for exits; returns
    ``False`` when there is nothing to trail (not enough data, or no favourable
    move yet) so the caller falls back to the original static SL / Target 1.

    Backward compatible: when the tracked levels carry no ``entry``/``atr``
    (e.g. a position opened before this feature), trailing is skipped.
    """
    entry = levels.get("entry")
    atr = levels.get("atr")
    if entry is None or atr is None:
        return False
    if atr <= 0 or entry <= 0:
        return False

    if side == TradeSide.BUY:
        current_sl = levels.get("sl")
        # Arm only once the favourable move is meaningful.
        if price < entry + sq.trail_activation_atr * atr:
            return False
        # Trail behind price but never below the entry (breakeven floor) so a
        # near-miss pullback can never stop out at a loss once armed.
        candidate = max(entry, price - sq.trail_distance_atr * atr)
        if current_sl is None or candidate > current_sl:
            levels["sl"] = candidate
    elif side == TradeSide.SELL:
        current_sl = levels.get("sl")
        if price > entry - sq.trail_activation_atr * atr:
            return False
        candidate = min(entry, price + sq.trail_distance_atr * atr)
        if current_sl is None or candidate < current_sl:
            levels["sl"] = candidate
    return True


def _confidence_grade(confidence: float) -> str:
    """Map confidence percentage to a letter grade."""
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


def _build_reason_bullets(signal_action: str, indicators: dict[str, Any]) -> list[str]:
    """Build human-readable reason bullets for a signal."""
    bullets: list[str] = []
    is_buy = signal_action in ("BUY", "buy", "BULLISH")

    ema_fast = indicators.get("EMA_Fast")
    ema_slow = indicators.get("EMA_Slow")
    if ema_fast is not None and ema_slow is not None:
        if (is_buy and ema_fast > ema_slow) or (not is_buy and ema_fast < ema_slow):
            bullets.append("Trend aligned")
        else:
            bullets.append("Trend not confirmed")

    vol_ratio = indicators.get("Vol_Ratio")
    if vol_ratio is not None:
        if vol_ratio >= 1.0:
            bullets.append("Volume confirmation")
        else:
            bullets.append("Volume below average")

    rsi = indicators.get("RSI")
    if rsi is not None:
        if is_buy and rsi < 40:
            bullets.append("Oversold bounce")
        elif not is_buy and rsi > 60:
            bullets.append("Overbought reversal")
        elif 40 <= rsi <= 60:
            bullets.append("RSI neutral zone")

    vwap_dev = indicators.get("VWAP_Dev")
    if vwap_dev is not None:
        if (is_buy and vwap_dev > 0) or (not is_buy and vwap_dev < 0):
            bullets.append("Price above VWAP" if is_buy else "Price below VWAP")

    adx = indicators.get("ADX")
    if adx is not None and adx >= 25:
        bullets.append("Strong trend (ADX)")

    if vol_ratio is not None and vol_ratio >= 1.0 and adx is not None and adx >= 25:
        bullets.append("Risk/Reward 1:2")

    return bullets


def _compute_decision(
    signal_action: str | None,
    signal_confidence: float | None,
    indicators: dict[str, Any] | None,
    min_signal_confidence: float,
) -> tuple[str, str]:
    """Determine trade decision label and reason string.

    ``min_signal_confidence`` is the single authoritative threshold —
    callers must pass ``config.signals.min_confidence`` (no hardcoded default).

    If confidence < min_signal_confidence, decision is always NO TRADE
    regardless of mode.
    """
    if not indicators:
        return ("SKIP", "Waiting for candle close")

    proximity = indicators.get("Market_Score", 0)
    vol_ratio = indicators.get("Vol_Ratio")

    if signal_action:
        conf_pct = (signal_confidence or 0) * 100.0 if signal_confidence is not None else proximity

        if conf_pct < min_signal_confidence:
            return (
                "SKIP",
                (
                    f"Confidence below minimum threshold "
                    f"({conf_pct:.0f} < {min_signal_confidence:.0f})"
                ),
            )

        vol_ok = vol_ratio is not None and vol_ratio >= 1.0
        trend_ok = _is_trend_confirmed(signal_action, indicators)

        if vol_ok and trend_ok:
            return ("TRADE READY", "")

        if vol_ok or trend_ok:
            return ("WATCH", _pick_reason(indicators, min_signal_confidence, trend_ok))

        return ("SKIP", _pick_reason(indicators, min_signal_confidence, trend_ok))

    if proximity >= min_signal_confidence:
        return ("WATCH", _pick_reason(indicators, min_signal_confidence))
    return ("SKIP", _pick_reason(indicators, min_signal_confidence))


def _volume_label(vol_ratio: float | None) -> str:
    """Map volume ratio to High/Medium/Low label."""
    if vol_ratio is None:
        return "Low"
    if vol_ratio >= 1.0:
        return "High"
    if vol_ratio >= 0.7:
        return "Medium"
    return "Low"


def _htf_label(indicators: dict[str, Any]) -> str:
    """Determine higher-timeframe trend label from indicators."""
    vwap_dev = indicators.get("VWAP_Dev")
    ema_fast = indicators.get("EMA_Fast")
    ema_slow = indicators.get("EMA_Slow")

    # Prefer VWAP deviation for HTF
    if vwap_dev is not None:
        if vwap_dev > 0.2:
            return "Bullish"
        if vwap_dev < -0.2:
            return "Bearish"
        return "Neutral"

    # Fallback to EMA trend
    if ema_fast is not None and ema_slow is not None:
        return "Bullish" if ema_fast > ema_slow else "Bearish"

    return "Neutral"


def format_market_update(
    symbol: str,
    market_status: str,
    price: float | None = None,
    signal_action: str | None = None,
    signal_confidence: float | None = None,
    error: str | None = None,
    indicators: dict[str, Any] | None = None,
    mode: str = "paper",
    min_signal_confidence: float = 85.0,
    sl: float | None = None,
    target: float | None = None,
    target2: float | None = None,
    confidence_adjustments: list[str] | None = None,
) -> str:
    """Format a compact trading-terminal style Telegram message.

    Three message types:
    1. Signal rejected — BUY/SELL generated but confidence below threshold
    2. Signal ready   — BUY/SELL generated, confidence meets threshold
    3. No signal      — No BUY/SELL from any strategy
    """
    display_name = symbol.replace("NIFTY", "Nifty").replace("BANKNIFTY", "BankNifty")
    indicators = indicators or {}

    # Compute decision — source of truth
    decision, _reason = _compute_decision(
        signal_action, signal_confidence, indicators,
        min_signal_confidence=min_signal_confidence,
    )

    # Confidence percentage (keep raw signal value, never zero it for BUY/SELL)
    confidence_pct = 0
    if signal_confidence is not None:
        confidence_pct = (
            round(signal_confidence * 100) if signal_confidence <= 1.0 else round(signal_confidence)
        )

    # Common indicator values
    adx_val = indicators.get("ADX")
    adx_str = f"{adx_val:.1f}" if adx_val is not None else "--"
    vol_short = _volume_label(indicators.get("Vol_Ratio"))[0]  # H/M/L
    htf_label = _htf_label(indicators)

    mode_label = "Paper" if mode in ("paper", "development") else "Live"

    # ── Case 1: No signal ──────────────────────────────────────────
    if not signal_action or price is None:
        market_score = indicators.get("Market_Score", 0)
        lines = [
            f"\U0001f4c8 {display_name} Market Update",
            f"Market: {market_status}",
            f"Price: {price:,.2f}" if price else "Price: N/A",
            "",
            "Signal: NO SIGNAL",
            f"Market Score: {market_score}%",
            f"ADX: {adx_str} | Vol: {vol_short} | 1H: {htf_label}",
        ]
        return "\n".join(lines)

    # ── Signal label ────────────────────────────────────────────────
    is_buy = signal_action in ("BUY", "buy", "BULLISH")
    signal_label = "BUY" if is_buy else "SELL"

    # ── Case 2: Signal rejected (confidence below minimum) ──────────
    if decision == "SKIP":
        lines = [
            f"\U0001f6a8 {display_name} Signal Quality",
            f"Market: {market_status}",
            "",
            f"Signal: {signal_label} @ {price:,.2f}",
            "",
            f"Confidence: {confidence_pct}% (Min {min_signal_confidence:.0f}%)",
            f"Decision: NO TRADE ({mode_label})",
            "",
            f"SL: {sl:,.2f}" if sl is not None else "SL: --",
            f"Target: {target:,.2f}" if target is not None else "Target: --",
            "",
            f"ADX: {adx_str} | Vol: {vol_short} | 1H: {htf_label}",
            "",
            "Reason: Confidence below minimum threshold.",
        ]
        return "\n".join(lines)

    # ── Case 3: Signal ready (confidence meets minimum) ─────────────
    lines = [
        f"\u2705 {display_name} Signal Quality",
        f"Market: {market_status}",
        "",
        f"Signal: {signal_label} @ {price:,.2f}",
        "",
        f"Confidence: {confidence_pct}%",
        f"Decision: TRADE READY ({mode_label})",
        "",
        f"SL: {sl:,.2f}" if sl is not None else "SL: --",
        f"Target: {target:,.2f}" if target is not None else "Target: --",
        "",
        f"ADX: {adx_str} | Vol: {vol_short} | 1H: {htf_label}",
    ]
    return "\n".join(lines)


def _create_strategies(config: AlphaConfig) -> list[Any]:
    """Build strategy instances from the signal config.

    Only strategies that are explicitly ``enabled`` in config are
    created.  Returns an empty list when none are enabled.
    """
    strategies: list[Any] = []
    sc = config.signals

    if sc.ema_crossover.enabled:
        strategies.append(
            EmaCrossoverStrategy(
                fast_period=sc.ema_crossover.fast_period,
                slow_period=sc.ema_crossover.slow_period,
            )
        )

    if sc.rsi_reversion.enabled:
        strategies.append(
            RsiMeanReversionStrategy(
                period=sc.rsi_reversion.period,
                oversold=sc.rsi_reversion.oversold,
                overbought=sc.rsi_reversion.overbought,
            )
        )

    if sc.breakout.enabled:
        strategies.append(
            BreakoutStrategy(
                lookback=sc.breakout.lookback,
                volume_factor=sc.breakout.volume_factor,
            )
        )

    if sc.vwap_trend.enabled:
        strategies.append(
            VwapTrendStrategy(
                min_bars=sc.vwap_trend.min_bars,
                deviation_pct=sc.vwap_trend.deviation_pct,
            )
        )

    if sc.indicator_alignment.enabled:
        from alpha.intelligence.signals.strategies.indicator_alignment import (
            IndicatorAlignmentStrategy,
        )
        strategies.append(
            IndicatorAlignmentStrategy(
                min_adx=sc.indicator_alignment.min_adx,
                min_vol_ratio=sc.indicator_alignment.min_vol_ratio,
            )
        )

    if sc.ml.enabled and sc.ml.model_id:
        from alpha.intelligence.signals.strategies.ml_signal import MLSignalStrategy
        strategies.append(
            MLSignalStrategy(
                model_id=sc.ml.model_id,
                confidence_threshold=sc.ml.confidence_threshold,
            )
        )

    return strategies


def book_order_fills(
    portfolio_service: Any,
    risk_engine: Any,
    booked_fills: dict[str, int],
    order_id: str,
    instrument: str,
    side: TradeSide,
    strategy_id: str,
    filled_quantity: int,
    avg_price: float,
    state: Any = None,
) -> None:
    """Idempotently book the *delta* of an order's fills into the portfolio.

    Only the portion of ``filled_quantity`` not yet booked for ``order_id``
    becomes a :class:`Trade`, so partial fills, repeated execution events, and
    reconciliation each book every share exactly once.  Orders with no new
    fills (REJECTED/CANCELLED/EXPIRED or already-booked) are ignored, so a
    rejected order can never create a position.  Uses ``avg_price`` for the
    delta fill price (the execution event does not carry per-fill prices);
    this is an acceptable approximation and avoids over-complicating the event.
    """
    if portfolio_service is None:
        return
    already = booked_fills.get(order_id, 0)
    delta = filled_quantity - already
    if delta <= 0:
        return

    position_before = portfolio_service.portfolio.get_instrument_position(instrument)
    was_flat = position_before is None or position_before.quantity == 0
    realized_before = position_before.realized_pnl if position_before is not None else 0.0

    trade = Trade(
        instrument=instrument,
        side=side,
        quantity=delta,
        price=avg_price,
        strategy_id=strategy_id,
    )
    position = portfolio_service.process_trade(trade)
    booked_fills[order_id] = already + delta

    if position is not None and was_flat and position.quantity != 0 and state is not None:
        state.positions_opened += 1

    if position is not None and risk_engine is not None:
        realized_delta = position.realized_pnl - realized_before
        if abs(realized_delta) > 0:
            try:
                risk_engine.record_trade_result(realized_delta)
            except Exception:
                logger.exception("Failed to record risk trade result", instrument=instrument)


class Runner:
    """Production runtime runner.

    Usage::

        config = load_config()
        runner = Runner(config)
        await runner.start()
    """

    def __init__(
        self,
        config: AlphaConfig,
        ctx: BootstrapContext | None = None,
        session: MarketSession | None = None,
        state: RuntimeState | None = None,
        symbols: list[str] | None = None,
        interval_seconds: float | None = None,
    ) -> None:
        self._config = config

        if not ctx:
            ctx = initialize_application(config)
        self._ctx = ctx
        self._state = state or RuntimeState()
        # Tracks how many shares have already been booked into the portfolio for
        # each order, so fills are booked exactly once even across partial fills,
        # reconciliation, and status updates (prevents double-booking on
        # PARTIALLY_FILLED -> CANCELLED or repeated execution events).
        self._booked_fills: dict[str, int] = {}
        self._session = session or MarketSession()
        self._symbols = symbols or config.runtime.symbols
        self._interval = interval_seconds or config.runtime.interval_seconds

        self._lifecycle = MarketLifecycle(
            config=config,
            session=self._session,
            state=self._state,
        )
        self._scheduler = Scheduler(
            interval_seconds=self._interval,
            callback=self._execute_cycle,
        )

        self._shutdown_event: asyncio.Event = asyncio.Event()
        self._shutdown_in_progress = False
        self._startup_done = False
        self._telegram_bot: Any = None
        self._telegram_bot_task: asyncio.Task | None = None
        self._exit_levels: dict[str, dict[str, float | None]] = {}
        self._exit_notifications: dict[str, set[str]] = {}
        self._last_health_check_at: datetime.datetime | None = None
        self._market_data_gate = MarketDataGate(config)

    # ------------------------------------------------------------------
    # Public API
    # ------------------------------------------------------------------

    @property
    def state(self) -> RuntimeState:
        return self._state

    async def start(self) -> None:
        """Start the runtime runner.

        Validates the configuration, sends a startup notification,
        waits for market open, then runs trading cycles until the
        market closes (or shutdown is requested).
        """
        self._validate_mode()

        self._state.is_running = True
        self._state.start_time = utc_now()
        self._state.market_status = "starting"

        self._setup_shutdown_handlers()

        await self._send_telegram_startup()

        self._ensure_signal_service()

        self._start_telegram_bot()

        self._startup_done = True

        # Phase 2/3: recover any orders that were in flight when the previous
        # process stopped, then reconcile local positions against the broker's
        # authoritative view.  Unresolved orders are reconciled against the
        # broker and reconciled fills are booked into the portfolio.  Local
        # positions are corrected to match the broker (broker is source of
        # truth); any unexpected position engages the existing safety controls.
        # Never blindly resubmits an order whose broker outcome is unknown.
        await self._recover_orders_on_startup()
        await self._reconcile_positions_on_startup()

        await self._lifecycle.wait_for_market_open()

        if self._state.market_status == "open":
            await self._send_telegram_market_opened()
            await self._start_market_feed()

        await self._scheduler.start()

        await self._perform_shutdown()

    async def stop(self) -> None:
        """Request a graceful shutdown."""
        if self._shutdown_in_progress:
            return
        self._shutdown_in_progress = True
        self._shutdown_event.set()
        await self._scheduler.stop()

    # ------------------------------------------------------------------
    # Order recovery (Phase 2)
    # ------------------------------------------------------------------

    async def _recover_orders_on_startup(self) -> None:
        """Reconcile outstanding orders against the broker after a restart.

        Delegates to :meth:`ExecutionService.reconcile_orders`, which safely
        recovers pre-submission / mid-submission / active orders and reconciles
        UNKNOWN/TIMEOUT orders.  Resolved fills are booked into the portfolio
        via :meth:`_book_reconciled_order`.
        """
        svc = self._ctx.execution_service
        if svc is None or not hasattr(svc, "reconcile_orders"):
            return
        try:
            resolved = await svc.reconcile_orders(
                on_resolved=self._book_reconciled_order
            )
            logger.info(
                "Order recovery on startup complete",
                resolved_count=len(resolved),
            )
        except Exception:
            logger.exception("Order recovery on startup failed")

    async def _reconcile_positions_on_startup(self) -> None:
        """Reconcile local positions to the broker's authoritative view.

        The broker is treated as the source of truth.  Any local position that
        disagrees with the broker is corrected (created / adjusted / closed).
        If the broker feed is unavailable, reconciliation is skipped (we never
        assume positions are zero — fail-closed, matching the position
        reconciler's contract).

        Unexpected (broker-only) positions engage the existing safety controls
        via :meth:`_load_safety_state`, so the circuit breaker / kill-switch /
        de-risking logic applies immediately at startup.
        """
        broker = getattr(self._ctx, "broker_service", None)
        if broker is None:
            exec_svc = getattr(self._ctx, "execution_service", None)
            broker = getattr(exec_svc, "_broker", None) if exec_svc is not None else None
        portfolio_service = getattr(self._ctx, "portfolio_service", None)
        if broker is None or portfolio_service is None:
            return
        try:
            from alpha.execution.reconciliation import BrokerPositionReconciler

            reconciler = BrokerPositionReconciler(broker, portfolio_service)
            result = await reconciler.reconcile_and_correct()
            # Persist the startup correction so the next restart can verify the
            # recovered state (and monitoring/alerting can see the last verdict).
            persister = getattr(self._ctx, "safety_persister", None)
            if persister is not None and hasattr(persister, "set_last_reconciliation"):
                try:
                    persister.set_last_reconciliation(result)
                except Exception:
                    logger.exception("Failed to record reconciliation result for persistence")
            logger.info(
                "Position reconciliation on startup complete",
                status=result.status.value,
                corrected=len(result.corrected),
                unexpected=len(result.unexpected_positions),
                missing=len(result.missing_positions),
            )
            if result.unexpected_positions:
                # Broker holds positions we did not expect.  These have already
                # been corrected into the local book (broker is source of truth).
                # Raise an alert and record a safety audit event; the per-cycle
                # circuit-breaker / risk-engine evaluation will now see and
                # govern the corrected book.  We deliberately avoid assuming
                # these positions are zero.
                logger.warning(
                    "Unexpected broker positions detected at startup; engaging safety review",
                    instruments=[p.get("instrument") for p in result.unexpected_positions],
                )
                try:
                    audit = getattr(self._ctx, "audit_logger", None)
                    if audit is not None:
                        audit.record(
                            event_type="unexpected_position_detected",
                            run_id=str(self._state.start_time) if self._state.start_time else "",
                            positions=result.unexpected_positions,
                        )
                except Exception:
                    logger.exception("Failed to audit unexpected positions")
        except Exception:
            logger.exception("Position reconciliation on startup failed")

    def _book_reconciled_order(self, order: Any, report: Any) -> None:
        """Book fills from a reconciled order into the portfolio.

        Delegates to :meth:`_book_fills_for_order`, which books only the
        not-yet-booked delta, so there is no double-booking with the inline
        execute path (which skips UNKNOWN/TIMEOUT orders).  Orders with no new
        fills (REJECTED/CANCELLED/EXPIRED, or already-booked) are ignored.
        """
        from alpha.execution.models import OrderSide
        from alpha.portfolio.models import TradeSide

        side = TradeSide.BUY if order.side == OrderSide.BUY else TradeSide.SELL
        self._book_fills_for_order(
            order_id=order.order_id,
            instrument=order.instrument,
            side=side,
            strategy_id=order.strategy_id,
            filled_quantity=order.filled_quantity,
            avg_price=order.avg_fill_price,
        )

    def _book_fills_for_order(
        self,
        order_id: str,
        instrument: str,
        side: TradeSide,
        strategy_id: str,
        filled_quantity: int,
        avg_price: float,
    ) -> None:
        """Idempotently book the *delta* of an order's fills into the portfolio.

        Only the portion of ``filled_quantity`` not yet booked for ``order_id``
        becomes a :class:`Trade`, so partial fills, repeated execution events, and
        reconciliation each book every share exactly once.  Orders with no new
        fills (REJECTED/CANCELLED/EXPIRED or already-booked) are ignored, so a
        rejected order can never create a position.  Uses ``avg_price`` for the
        delta fill price (the execution event does not carry per-fill prices);
        this is an acceptable approximation and avoids over-complicating the event.
        """
        book_order_fills(
            portfolio_service=getattr(self._ctx, "portfolio_service", None),
            risk_engine=getattr(self._ctx, "risk_engine", None),
            booked_fills=self._booked_fills,
            order_id=order_id,
            instrument=instrument,
            side=side,
            strategy_id=strategy_id,
            filled_quantity=filled_quantity,
            avg_price=avg_price,
            state=self._state,
        )

    # ------------------------------------------------------------------
    # Mode validation
    # ------------------------------------------------------------------

    def _validate_mode(self) -> None:
        """Ensure the runner is only used in paper-safe modes.

        Raises:
            RuntimeConfigError: If mode is ``production`` without
                ``enable_live_trading``, or ``backtest``.
        """
        mode = self._config.system.mode
        if mode == "backtest":
            raise RuntimeConfigError(
                "Runtime cannot run in backtest mode. "
                "Use --mode paper or --mode development."
            )
        if mode == "production":
            if not self._config.angel_one.enable_live_trading:
                raise RuntimeConfigError(
                    "Live trading is not enabled. "
                    "Set angel_one.enable_live_trading=true to run in production mode."
                )

    # ------------------------------------------------------------------
    # Signal service setup
    # ------------------------------------------------------------------

    def _min_confidence(self) -> float:
        """Return the confidence threshold for the configured execution mode.

        PAPER/development use the (lower) ``paper_min_confidence`` bar; live
        modes keep the protected ``signals.min_confidence`` threshold.
        """
        return self._config.signals.effective_min_confidence(
            self._config.execution.mode
        )

    def _ensure_signal_service(self) -> None:
        """Create a SignalService with strategies if none exists.

        The bootstrap initializer may return ``None`` when no
        strategies are configured.  This method creates a working
        ``SignalService`` from the config when that happens.
        """
        if self._ctx.signal_service is not None:
            return

        strategies = _create_strategies(self._config)
        if not strategies:
            logger.warning(
                "No strategies enabled — runtime will fetch data but not generate signals"
            )
            return

        from alpha.intelligence.signals.service import SignalService

        self._ctx.signal_service = SignalService(
            strategies=strategies,
            event_bus=self._ctx.event_bus,
            audit_logger=self._ctx.audit_logger,
            min_confidence=self._min_confidence(),
            dedup_cooldown_minutes=self._config.signals.dedup_cooldown_minutes,
        )
        logger.info(
            "Signal service created",
            strategy_count=len(strategies),
        )

    # ------------------------------------------------------------------
    # Real-time market data feed
    # ------------------------------------------------------------------

    async def _start_market_feed(self) -> None:
        """Start the real-time market data feed for the runtime symbols.

        The feed publishes normalized ticks/completed candles on the event bus
        and exposes a serialisable feed state for monitoring and evidence.  It
        is best-effort: failures are logged and never stop the runtime.
        """
        feed = getattr(self._ctx, "market_data_feed", None)
        if not isinstance(feed, RealtimeFeed):
            return
        try:
            await feed.start(
                instruments=list(self._symbols),
                exchange=self._config.angel_one.exchange or "NSE",
            )
        except Exception:
            logger.exception("Failed to start market data feed")

    async def _stop_market_feed(self) -> None:
        """Gracefully stop the real-time market data feed (if running)."""
        feed = getattr(self._ctx, "market_data_feed", None)
        if not isinstance(feed, RealtimeFeed):
            return
        try:
            await feed.stop()
        except Exception:
            logger.exception("Failed to stop market data feed")

    def _feed_is_stale(self) -> bool:
        """True when the real-time feed has gone stale.

        The streaming feed never silently serves stale data: when it is stale
        this guard forces callers to log/surface the condition instead of
        treating the stream as fresh.
        """
        feed = getattr(self._ctx, "market_data_feed", None)
        if not isinstance(feed, RealtimeFeed):
            return False
        try:
            return feed.is_stale()
        except Exception:
            return True

    def _block_market_data(self, symbol: str, reason: str) -> None:
        """Record a P0-7 market-data block: NO TRADE, audited, broker never called."""
        self._state.market_data_blocks += 1
        logger.warning(
            "Market data gate blocked trading cycle",
            symbol=symbol,
            reason=reason,
        )
        audit = getattr(self._ctx, "audit_logger", None)
        if audit is None:
            return
        try:
            audit.record(
                event_type="market_data_blocked",
                symbol=symbol,
                reason=reason,
            )
        except Exception:
            logger.exception("Failed to record market-data block in audit log")

    # ------------------------------------------------------------------
    # Telegram command listener
    # ------------------------------------------------------------------

    def _start_telegram_bot(self) -> None:
        """Start the optional Telegram command listener when enabled.

        The bot polls for commands (``/start``, ``/next``, ...) in a
        background task and reuses the shared ``BootstrapContext``.
        """
        tg = self._config.notifications.telegram
        if not tg.enabled or not tg.bot_token or not tg.chat_id:
            logger.info("Telegram command listener disabled")
            return
        try:
            from alpha.notifications.telegram_bot import TelegramBot

            self._telegram_bot = TelegramBot(self._config, ctx=self._ctx)
            self._telegram_bot_task = asyncio.create_task(self._telegram_bot.run())
            logger.info("Telegram command listener started")
        except Exception:
            logger.exception("Failed to start Telegram command listener")

    # ------------------------------------------------------------------
    # Main cycle
    # ------------------------------------------------------------------

    async def _execute_cycle(self) -> None:
        """Execute one trading cycle.

        Steps:
            1. Check market status
            2. Fetch latest candles for each configured symbol
            3. Generate signals from candle data
            4. Evaluate each signal through the risk engine
            5. Execute approved/modified decisions
            6. Update portfolio with fills
            7. Send market update & execution Telegram notifications
            8. Log cycle summary
        """
        self._state.current_cycle += 1
        t0 = utc_now()

        if self._shutdown_event.is_set():
            return

        await self._run_health_check()

        ops = getattr(self._ctx, "operations", None)
        if ops is not None:
            try:
                ops.check_stale_market_data(is_stale=self._feed_is_stale())
            except Exception:
                logger.exception("Operational monitor stale-data check failed")

        if self._feed_is_stale():
            self._block_market_data(
                "all symbols", "market data feed is stale/disconnected"
            )
            if ops is not None:
                try:
                    ops.record_market_data_update(source=None, stale=True)
                except Exception:
                    logger.exception("Operational monitor stale-data record failed")
            return

        if self._session.is_market_closed():
            await self._handle_market_close()
            return

        market_open = self._session.is_market_open()
        market_status_str = "OPEN" if market_open else "CLOSED"
        market_data: list[dict[str, Any]] = []

        for symbol in self._symbols:
            entry: dict[str, Any] = {"symbol": symbol, "error": None, "price": None, "signal": None}
            try:
                candles = await self._fetch_candles(symbol)
                feed = (
                    self._ctx.market_data_feed
                    if isinstance(self._ctx.market_data_feed, RealtimeFeed)
                    else None
                )
                gate_result = self._market_data_gate.evaluate(
                    candles, feed=feed, now=utc_now()
                )
                if gate_result.blocked:
                    self._block_market_data(symbol, gate_result.reason)
                    entry["error"] = gate_result.reason
                    market_data.append(entry)
                    continue

                self._arm_circuit_breaker(symbol, candles)
                entry["price"] = candles[-1].close
                entry["indicators"] = _compute_market_snapshot(candles, self._config)

                # Refresh unrealized P&L for any open position in this symbol
                self._mark_to_market_positions(symbol, entry["price"])

                signals = await self._generate_signals(symbol, candles)
                signal_timeframe = "5m"

                # ML strategies are trained on daily candles — evaluate them on
                # the 1d series so their signals are on the model's own timeframe.
                ml_strategy_ids = self._ml_strategy_ids()
                if ml_strategy_ids:
                    d1_candles = await self._fetch_candles(symbol, interval=TimeFrame.D1)
                    if d1_candles:
                        signal_timeframe = "1d"
                        signals += await self._generate_signals(
                            symbol,
                            d1_candles,
                            timeframe="1d",
                            strategy_ids=ml_strategy_ids,
                        )

                for signal in signals:
                    if entry["signal"] is None:
                        action = (
                            signal.action.value
                            if hasattr(signal.action, "value")
                            else str(signal.action)
                        )
                        entry["signal"] = {
                            "action": action,
                            "confidence": signal.confidence,
                            "adjustments": signal.metadata.get("confidence_adjustments", []),
                        }

                    # Signal rejected by service (confidence/validation/dedup)
                    if getattr(signal, "rejected", False):
                        rejection_reason = getattr(signal, "rejection_reason", "unknown")
                        logger.info(
                            "Signal rejected by service",
                            symbol=symbol,
                            rejection_reason=rejection_reason,
                        )
                        self._record_signal_created(
                            signal, entry.get("indicators", {}), signal_timeframe,
                            accepted=False, rejection_reason=rejection_reason,
                        )
                        self._state.signals_rejected += 1
                        if entry["signal"] is not None:
                            entry["signal"]["rejected"] = True
                        continue

                    # Confidence gate: reject signals below minimum threshold
                    min_conf = self._min_confidence()
                    conf_pct = signal.confidence * 100.0
                    if conf_pct < min_conf:
                        logger.info(
                            "Signal rejected (confidence below threshold)",
                            symbol=symbol,
                            confidence=conf_pct,
                            min_confidence=min_conf,
                        )
                        self._record_signal_created(
                            signal, entry.get("indicators", {}), signal_timeframe,
                            accepted=False, rejection_reason="confidence_below_threshold",
                        )
                        self._state.signals_rejected += 1
                        if entry["signal"] is not None:
                            entry["signal"]["rejected"] = True
                        continue

                    self._record_signal_created(
                        signal, entry.get("indicators", {}), signal_timeframe,
                        accepted=True,
                    )

                    await self._send_signal_alert(symbol, signal)

                    decision = self._ctx.risk_engine.evaluate(signal)
                    self._record_risk_decision(signal, decision)
                    if decision.decision == RiskDecision.REJECTED:
                        self._state.signals_rejected += 1
                        self._state.signals_risk_rejected += 1
                        await self._send_risk_decision_alert(symbol, signal, decision)
                        if entry["signal"] is not None:
                            entry["signal"]["rejected"] = True
                        continue

                    # Patch the risk snapshot so the execution service builds
                    # an order for the correct instrument/strategy and the
                    # pre-trade gate can verify funds/exposure.
                    decision.risk_snapshot["instrument"] = symbol
                    decision.risk_snapshot["strategy_id"] = signal.strategy_id
                    if entry.get("price") is not None:
                        decision.risk_snapshot["current_price"] = entry["price"]

                    execution_event = await self._ctx.execution_service.execute(decision)
                    if execution_event is None:
                        self._record_execution_rejected(
                            signal, "execution_service_returned_no_fill"
                        )
                        continue

                    # An order whose broker outcome is undetermined must not be
                    # booked as a trade: it is resolved by order reconciliation,
                    # never by booking an unconfirmed fill.
                    if execution_event.status in (
                        EventOrderStatus.UNKNOWN,
                        EventOrderStatus.TIMEOUT,
                    ):
                        self._record_execution_rejected(
                            signal,
                            f"execution_outcome_{execution_event.status.value.lower()}",
                        )
                        continue

                    self._state.orders_placed += 1

                    self._book_fills_for_order(
                        order_id=execution_event.order_id,
                        instrument=execution_event.instrument,
                        side=(
                            TradeSide.BUY
                            if execution_event.side == SignalAction.BUY
                            else TradeSide.SELL
                        ),
                        strategy_id=signal.strategy_id,
                        filled_quantity=execution_event.filled_quantity,
                        avg_price=execution_event.avg_price,
                    )

                    # Compute SL/Target for analytics (mirrors _send_market_update)
                    indicators = entry.get("indicators", {})
                    price = entry.get("price")
                    signal_action = (
                        signal.action.value
                        if hasattr(signal.action, "value")
                        else str(signal.action)
                    )
                    sq = self._config.signal_quality
                    sl_val, target_val, target2_val, target3_val = None, None, None, None
                    if price is not None and indicators and signal_action:
                        atr_val = indicators.get("ATR", 0)
                        sl_val, target_val, target2_val, target3_val = _compute_sl_target_full(
                            price,
                            atr_val,
                            signal_action,
                            sl_multiplier=sq.sl_atr_multiplier,
                            target_rr_ratio=sq.target_rr_ratio,
                            target2_rr_ratio=sq.target2_rr_ratio,
                            target3_rr_ratio=sq.target3_rr_ratio,
                        )
                        # Track exit levels for live SL/TP monitoring
                        self._exit_levels[symbol] = {
                            "sl": sl_val,
                            "target1": target_val,
                            "target2": target2_val,
                            "target3": target3_val,
                            "entry": float(price) if price is not None else None,
                            "atr": float(atr_val) if atr_val else None,
                        }

                    # Rich Buy/Sell entry signal message (sent once per position)
                    entry_message = _format_entry_signal_message(
                        symbol=symbol,
                        side=signal_action,
                        entry=float(price) if price is not None else None,
                        sl=sl_val,
                        target1=target_val,
                        target2=target2_val,
                        target3=target3_val,
                        confidence_pct=(
                            signal.confidence * 100.0 if signal.confidence is not None else None
                        ),
                        rr_ratio=sq.target_rr_ratio,
                        trailing_enabled=sq.trail_enabled,
                        breakeven=sq.trail_enabled,
                    )
                    await self._notify_once(symbol, "entry", entry_message)

                    # Record trade for analytics
                    analytics_trade_id = ""
                    if self._ctx.trade_storage is not None:
                        analytics_trade_id = self._record_trade_for_analytics(
                            symbol=symbol,
                            signal=signal,
                            indicators=entry.get("indicators", {}),
                            execution_event=execution_event,
                            sl=sl_val,
                            target1=target_val,
                            target2=target2_val,
                            target3=target3_val,
                        )
                    self._record_entry(
                        signal,
                        execution_event,
                        sl_val,
                        target_val,
                        target2_val,
                        target3_val,
                        analytics_trade_id=analytics_trade_id,
                    )

                    await self._send_execution_alert(execution_event, decision)

                # Check SL/TP exits for any open position in this symbol
                if entry.get("price") is not None:
                    await self._monitor_exits(symbol, entry["price"])

            except Exception:
                self._state.errors += 1
                logger.exception("Cycle error", symbol=symbol)
                if not entry["error"]:
                    entry["error"] = "Cycle error"

            market_data.append(entry)

        await self._send_market_update(market_data, market_status_str)
        duration = (utc_now() - t0).total_seconds()
        self._log_cycle_summary(duration)

        ops = getattr(self._ctx, "operations", None)
        if ops is not None:
            try:
                ops.record_market_data_update(source="cycle", stale=False)
                ops.record_cycle(ok=True)
            except Exception:
                logger.exception("Operational monitor cycle record failed")

    def _arm_circuit_breaker(self, symbol: str, candles: list[Candle]) -> None:
        """Arm the circuit-breaker session-open baseline from today's first intraday candle.

        Idempotent per session: re-arming with the current session date does not
        clear an already-tripped breaker (the latch is only released by a new
        session), so a breach mid-day stays latched until the next session.
        """
        engine = self._ctx.risk_engine
        if engine is None or not candles:
            return
        try:
            session_date = MarketSession._to_ist(utc_now()).date()
            ordered = sorted(candles, key=lambda c: c.timestamp)
            today_open = next(
                (
                    c
                    for c in ordered
                    if MarketSession._to_ist(c.timestamp).date() == session_date and c.open > 0
                ),
                None,
            )
            if today_open is not None:
                engine.update_circuit_breaker_reference(symbol, session_date, today_open.open)
        except Exception:
            logger.exception("Failed to arm circuit breaker baseline", symbol=symbol)

    async def _fetch_candles(self, symbol: str, interval: TimeFrame = TimeFrame.M5) -> list[Candle]:
        """Fetch fresh candles for a symbol from the market data provider."""
        provider = self._ctx.market_data_provider
        if provider is None:
            return []

        to_dt = utc_now()
        from_dt = to_dt - datetime.timedelta(days=7)

        try:
            request = HistoricalCandleRequest(
                instrument=symbol,
                interval=interval,
                from_date=from_dt,
                to_date=to_dt,
            )
            candles = await provider.get_historical_candles(request)
            if self._feed_is_stale():
                logger.warning(
                    "Feed stale while fetching candles — data may be delayed",
                    symbol=symbol,
                )
            return cast("list[Candle]", candles)
        except Exception:
            logger.exception("Failed to fetch candles", symbol=symbol)
            return []

    async def _generate_signals(
        self,
        symbol: str,
        candles: list[Candle],
        timeframe: str = "5m",
        strategy_ids: set[str] | None = None,
    ) -> list[Any]:
        """Run the signal service to generate signals from candles."""
        service = self._ctx.signal_service
        if service is None:
            return []

        signals = await service.evaluate(
            candles=candles,
            instrument=symbol,
            timeframe=timeframe,
            strategy_ids=strategy_ids,
        )
        self._state.signals_generated += sum(
            1 for s in signals if not getattr(s, "rejected", False)
        )
        return signals  # type: ignore[no-any-return]

    def _ml_strategy_ids(self) -> set[str]:
        """IDs of the ML strategies registered on the signal service.

        ML models are trained on daily candles, so they are evaluated
        separately on the ``1d`` series rather than the runtime's 5m bars.
        """
        cfg = self._config.signals.ml
        if not (cfg.enabled and cfg.model_id):
            return set()
        return {f"ml_{cfg.model_id[:8]}"}

    def _record_trade_for_analytics(
        self,
        symbol: str,
        signal: Any,
        indicators: dict[str, Any],
        execution_event: Any,
        sl: float | None = None,
        target1: float | None = None,
        target2: float | None = None,
        target3: float | None = None,
    ) -> str:
        """Record a completed trade in the analytics trade storage.

        Returns the generated ``trade_id`` (empty string on failure) so
        the evidence journal can backfill exit data into the analytics
        record when the position closes.
        """
        try:
            side_str = (
                signal.action.value if hasattr(signal.action, "value") else str(signal.action)
            )
            confidence_pct = (
                signal.confidence * 100.0 if signal.confidence <= 1.0 else signal.confidence
            )

            atr_val = indicators.get("ATR")
            risk_reward = None
            if atr_val and atr_val > 0 and sl and target1:
                risk_reward = round(
                    (target1 - execution_event.avg_price) / abs(sl - execution_event.avg_price),
                    2,
                )

            trade_id = f"TRD-{utc_now().strftime('%Y%m%d%H%M%S')}-{symbol}"
            record = TradeRecord(
                trade_id=trade_id,
                symbol=symbol,
                strategy=signal.strategy_id,
                side=side_str,
                entry_price=execution_event.avg_price,
                entry_time=utc_now(),
                stop_loss=sl,
                target1=target1,
                target2=target2,
                target3=target3,
                confidence=round(confidence_pct, 1),
                grade=_compute_grade(confidence_pct),
                rsi=indicators.get("RSI"),
                adx=indicators.get("ADX"),
                volume_status="High" if (indicators.get("Vol_Ratio") or 0) >= 1.0 else "Low",
                vwap_status=(
                    "Above"
                    if (indicators.get("VWAP_Dev") or 0) > 0.2
                    else "Below"
                    if (indicators.get("VWAP_Dev") or 0) < -0.2
                    else "Near"
                ),
                htf_trend=(
                    "Bullish"
                    if (indicators.get("VWAP_Dev") or 0) > 0
                    else "Bearish"
                    if (indicators.get("VWAP_Dev") or 0) < 0
                    else "Neutral"
                ),
                risk_reward=risk_reward,
                quantity=execution_event.filled_quantity,
            )
            self._ctx.trade_storage.save_trade(record)
            return trade_id
        except Exception:
            logger.exception("Failed to record trade for analytics")
            return ""

    # ------------------------------------------------------------------
    # Evidence journal hooks
    # ------------------------------------------------------------------

    def _record_signal_created(
        self,
        signal: Any,
        indicators: dict[str, Any],
        timeframe: str,
        accepted: bool = True,
        rejection_reason: str = "",
    ) -> None:
        """Persist a generated signal's creation + accept/reject in the journal."""
        journal = self._ctx.evidence_journal
        if journal is None:
            return
        try:
            journal.record_signal_created(
                signal,
                indicators=indicators,
                timeframe=timeframe,
                accepted=accepted,
                rejection_reason=rejection_reason,
            )
        except Exception:
            logger.exception("Failed to record signal creation in evidence journal")

    def _record_risk_decision(self, signal: Any, decision: Any) -> None:
        journal = self._ctx.evidence_journal
        if journal is None:
            return
        try:
            journal.record_risk_decision(signal.event_id, decision)
        except Exception:
            logger.exception("Failed to record risk decision in evidence journal")

    def _record_execution_rejected(self, signal: Any, reason: str) -> None:
        journal = self._ctx.evidence_journal
        if journal is None:
            return
        try:
            journal.record_execution_rejected(signal.event_id, reason)
        except Exception:
            logger.exception("Failed to record execution rejection in evidence journal")

    def _record_entry(
        self,
        signal: Any,
        execution_event: Any,
        sl: float | None = None,
        target1: float | None = None,
        target2: float | None = None,
        target3: float | None = None,
        analytics_trade_id: str = "",
    ) -> None:
        journal = self._ctx.evidence_journal
        if journal is None:
            return
        try:
            journal.record_entry(
                signal.event_id,
                entry_price=execution_event.avg_price,
                quantity=execution_event.filled_quantity,
                stop_loss=sl,
                target1=target1,
                target2=target2,
                target3=target3,
                analytics_trade_id=analytics_trade_id,
            )
        except Exception:
            logger.exception("Failed to record entry in evidence journal")

    # ------------------------------------------------------------------
    # Mark-to-market and exits
    # ------------------------------------------------------------------

    def _mark_to_market_positions(self, symbol: str, price: float) -> None:
        """Refresh unrealized P&L for an open position (live MTM).

        Mirrors the backtest engine's per-bar ``mark_to_market`` call so
        the live runner tracks unrealized P&L and drawdown every cycle.
        """
        portfolio_service = self._ctx.portfolio_service
        if portfolio_service is None:
            return
        try:
            position = portfolio_service.portfolio.get_instrument_position(symbol)
        except Exception:
            return
        if position is None:
            return
        try:
            portfolio_service.mark_to_market(symbol, price)
        except Exception:
            logger.exception("Mark-to-market failed", symbol=symbol)

        journal = self._ctx.evidence_journal
        if journal is not None:
            try:
                journal.record_mtm(symbol, price)
                self._state.mtm_updates += 1
            except Exception:
                logger.exception("Evidence journal MTM failed", symbol=symbol)

    async def _monitor_exits(self, symbol: str, price: float) -> None:
        """Close an open position whose SL or TP level has been breached.

        Uses the SL/Target levels computed when the position was opened.
        Sends follow-up Telegram notifications as each target (Target 1/2/3)
        is hit and when the trailing or static stop is hit, then emits an exit
        order through the execution service and records the realized P&L with
        the risk engine (so daily-loss and cooldown rules apply live).

        Each notification is sent at most once per open position.
        """
        portfolio_service = self._ctx.portfolio_service
        if portfolio_service is None:
            return
        try:
            position = portfolio_service.portfolio.get_instrument_position(symbol)
        except Exception:
            return
        if position is None:
            return

        levels = self._exit_levels.get(symbol)
        if not levels:
            return

        sl = levels.get("sl")
        t1 = levels.get("target1")
        t2 = levels.get("target2")
        t3 = levels.get("target3")
        entry = levels.get("entry")
        side = position.side
        sq = self._config.signal_quality

        is_buy = side == TradeSide.BUY

        def crossed(target: float | None) -> bool:
            if target is None:
                return False
            return price >= target if is_buy else price <= target

        def sl_hit(stop: float | None) -> bool:
            if stop is None:
                return False
            return price <= stop if is_buy else price >= stop

        # Trailing stop + dynamic target extension.
        trailing = sq.trail_enabled and _apply_trailing(levels, price, side, sq)
        if trailing:
            final_is_t3 = bool(sq.use_target2_when_in_profit and t3 is not None)
            # Informational partial-target hits (each sent once).
            if crossed(t1):
                await self._notify_once(
                    symbol, "t1",
                    _format_target_hit_message(
                        symbol, side, "TARGET 1", entry, price, t1,
                        trailing_activated=True, new_sl=levels.get("sl"),
                        next_target=t2 if final_is_t3 else None,
                    ),
                )
            if final_is_t3 and crossed(t2):
                await self._notify_once(
                    symbol, "t2",
                    _format_target_hit_message(
                        symbol, side, "TARGET 2", entry, price, t2,
                        new_sl=levels.get("sl"), next_target=t3,
                    ),
                )
            # Exit decision: Target 3 (extended) or Target 1, or trailing stop.
            final_target = t3 if final_is_t3 else t1
            final_label = "TARGET 3" if final_is_t3 else "TARGET 1"
            if crossed(final_target):
                await self._notify_once(
                    symbol, "final_tp",
                    _format_final_target_message(
                        symbol, side, final_label, entry, price, final_target
                    ),
                )
                await self._close_position(symbol, price, ExitReason.TAKE_PROFIT)
                return
            if sl_hit(levels.get("sl")):
                await self._notify_once(
                    symbol, "trailing_sl",
                    _format_trailing_sl_hit_message(symbol, entry, price),
                )
                await self._close_position(symbol, price, ExitReason.TAKE_PROFIT)
                return
            return

        # Static SL / Target 1 behaviour (trailing disabled or unavailable).
        exit_reason = None
        if is_buy:
            if sl_hit(sl):
                exit_reason = ExitReason.STOP_LOSS
            elif crossed(t1):
                exit_reason = ExitReason.TAKE_PROFIT
        else:
            if sl_hit(sl):
                exit_reason = ExitReason.STOP_LOSS
            elif crossed(t1):
                exit_reason = ExitReason.TAKE_PROFIT

        if exit_reason is None:
            return

        if exit_reason == ExitReason.STOP_LOSS:
            await self._notify_once(
                symbol, "static_sl",
                _format_static_sl_hit_message(symbol, entry, price),
            )
        else:
            await self._notify_once(
                symbol, "static_tp",
                _format_target_hit_message(symbol, side, "TARGET 1", entry, price, t1),
            )
        await self._close_position(symbol, price, exit_reason)

    async def _close_position(
        self,
        symbol: str,
        price: float,
        exit_reason: ExitReason,
    ) -> None:
        """Close an open position at market with the given exit reason."""
        portfolio_service = self._ctx.portfolio_service
        if portfolio_service is None:
            return
        position = portfolio_service.portfolio.get_instrument_position(symbol)
        if position is None or position.quantity <= 0:
            return

        exit_side = TradeSide.SELL if position.side == TradeSide.BUY else TradeSide.BUY
        action = SignalAction.SELL if exit_side == TradeSide.SELL else SignalAction.BUY

        decision = RiskDecisionEvent(
            signal_id=f"exit-{symbol}-{utc_now().isoformat()}",
            decision=RiskDecision.APPROVED,
            approved_quantity=position.quantity,
            reason=f"Exit: {exit_reason.value}",
            signal_action=action,
            risk_snapshot={
                "instrument": symbol,
                "strategy_id": position.strategy_id,
                "current_price": price,
            },
        )

        try:
            execution_event = await self._ctx.execution_service.execute(decision)
        except Exception:
            logger.exception("Exit order failed", symbol=symbol, exit_reason=exit_reason.value)
            return
        if execution_event is None:
            logger.warning("Exit order not executed", symbol=symbol, exit_reason=exit_reason.value)
            return

        # A rejected/non-filled exit order carries no quantity; never book it.
        if execution_event.filled_quantity <= 0:
            logger.warning(
                "Exit order not filled; skipping trade booking",
                symbol=symbol,
                status=execution_event.status.value,
            )
            return

        self._state.orders_placed += 1

        realized_before = position.realized_pnl
        trade = Trade(
            instrument=symbol,
            side=exit_side,
            quantity=execution_event.filled_quantity,
            price=execution_event.avg_price,
            strategy_id=position.strategy_id,
        )
        try:
            portfolio_service.process_trade(trade)
        except Exception:
            logger.exception(
                "Failed to process exit trade",
                symbol=symbol,
                exit_reason=exit_reason.value,
            )
            return
        realized_pnl = position.realized_pnl - realized_before

        # Record realized P&L so daily-loss / cooldown rules apply live.
        if self._ctx.risk_engine is not None:
            try:
                self._ctx.risk_engine.record_trade_result(realized_pnl)
            except Exception:
                logger.exception("Failed to record risk trade result", symbol=symbol)

        self._exit_levels.pop(symbol, None)
        self._exit_notifications.pop(symbol, None)

        self._state.positions_closed += 1
        self._record_position_exit(
            symbol,
            execution_event,
            exit_reason,
            realized_pnl,
        )

        await self._send_telegram(
            f"Position Closed ({exit_reason.value})\n"
            f"{symbol}: {position.side.value} {execution_event.filled_quantity} @ "
            f"{execution_event.avg_price}\n"
            f"Realized P&L: {realized_pnl:+.2f}"
        )
        logger.info(
            "Position closed",
            symbol=symbol,
            exit_reason=exit_reason.value,
            realized_pnl=realized_pnl,
            run_id=self._state.start_time,
        )

    def _record_position_exit(
        self,
        symbol: str,
        execution_event: Any,
        exit_reason: ExitReason,
        realized_pnl: float,
    ) -> None:
        """Record a closed position in the evidence journal + analytics backfill."""
        journal = self._ctx.evidence_journal
        if journal is None:
            return
        try:
            record = journal.find_open_by_symbol(symbol)
            if record is None:
                return
            journal.record_exit(
                record.signal_id,
                exit_price=execution_event.avg_price,
                exit_reason=exit_reason.value,
                realized_pnl=realized_pnl,
            )
            # Backfill the legacy analytics TradeRecord exit fields so the
            # performance engine sees realized outcomes for closed trades.
            if self._ctx.trade_storage is not None and record.analytics_trade_id:
                self._ctx.trade_storage.update_record(
                    record.analytics_trade_id,
                    {
                        "exit_price": execution_event.avg_price,
                        "exit_time": utc_now().isoformat(),
                        "exit_reason": exit_reason.value,
                        "realized_pnl": round(realized_pnl, 2),
                    },
                )
        except Exception:
            logger.exception("Failed to record position exit in evidence journal", symbol=symbol)

    # ------------------------------------------------------------------
    # Telegram notifications
    # ------------------------------------------------------------------

    async def _send_telegram(self, text: str) -> None:
        """Send a Telegram message if the notifier is enabled."""
        if not self._ctx.notifier.enabled:
            return
        self._ctx.notifier.send_message(text)
        self._state.telegram_messages_sent += 1

    async def _notify_once(self, symbol: str, key: str, message: str) -> None:
        """Send a Telegram notification at most once per ``(symbol, key)``.

        Used for entry and per-target/stop follow-up notifications so a
        position cannot spam duplicate messages across monitor cycles.
        """
        sent = self._exit_notifications.setdefault(symbol, set())
        if key in sent:
            return
        sent.add(key)
        await self._send_telegram(message)

    async def _send_telegram_startup(self) -> None:
        msg = (
            "Project Alpha Runtime Started\n"
            f"Mode: {self._config.system.mode}\n"
            f"Symbols: {', '.join(self._symbols)}\n"
            f"Interval: {self._interval}s\n"
            f"Start: {utc_now().strftime('%H:%M:%S UTC')}"
        )
        await self._send_telegram(msg)

    async def _send_telegram_market_opened(self) -> None:
        await self._send_telegram("Market opened — runtime now active")

    async def _send_execution_alert(self, event: Any, decision: Any) -> None:
        if not self._ctx.notifier.enabled:
            return
        side = event.side.value if hasattr(event.side, "value") else str(event.side)
        decision_value = (
            decision.decision.value if hasattr(decision.decision, "value") else decision.decision
        )
        msg = (
            f"Trade Executed\n"
            f"{side} {event.filled_quantity} {event.instrument} @ {event.avg_price}\n"
            f"Decision: {decision_value}"
        )
        self._ctx.notifier.send_execution_alert(msg)
        self._state.telegram_messages_sent += 1

    async def _send_signal_alert(self, symbol: str, signal: Any) -> None:
        """Send a signal alert for an actionable (trade-ready) signal."""
        if not self._ctx.notifier.enabled:
            return
        action = signal.action.value if hasattr(signal.action, "value") else str(signal.action)
        confidence_pct = (
            round(signal.confidence * 100.0, 1)
            if signal.confidence <= 1.0
            else round(signal.confidence, 1)
        )
        msg = (
            f"Signal Alert ({symbol})\n"
            f"Action: {action}\n"
            f"Confidence: {confidence_pct}%\n"
            f"Strategy: {signal.strategy_id}\n"
            f"Reason: {getattr(signal, 'reason', '')}"
        )
        self._ctx.notifier.send_signal_alert(msg)
        self._state.telegram_messages_sent += 1

    async def _send_risk_decision_alert(self, symbol: str, signal: Any, decision: Any) -> None:
        """Send an alert when the risk engine rejects a trade-ready signal."""
        if not self._ctx.notifier.enabled:
            return
        action = signal.action.value if hasattr(signal.action, "value") else str(signal.action)
        reason = decision.reason if hasattr(decision, "reason") else ""
        msg = (
            f"Risk Rejection ({symbol})\n"
            f"Action: {action} {signal.quantity} {signal.instrument}\n"
            f"Reason: {reason}"
        )
        self._ctx.notifier.send_risk_decision_alert(msg)
        self._state.telegram_messages_sent += 1

    async def _send_market_update(
        self,
        market_data: list[dict[str, Any]],
        market_status: str,
    ) -> None:
        """Send a market update Telegram message per symbol.

        Args:
            market_data: List of dicts with keys ``symbol``, ``price``,
                ``signal`` (optional dict with ``action``, ``confidence``),
                and ``error`` (optional str).
            market_status: ``"OPEN"`` or ``"CLOSED"``.
        """
        if not self._ctx.notifier.enabled:
            return

        for entry in market_data:
            sig = entry.get("signal")
            sig_action = sig.get("action") if sig else None

            if sig_action not in ACTIONABLE_SIGNALS:
                logger.debug(
                    "Skipping Telegram send (non-actionable)",
                    symbol=entry.get("symbol"),
                    signal_action=sig_action,
                )
                continue

            indicators = entry.get("indicators", {})
            price = entry.get("price")

            # Compute SL/Target
            sl_val, target_val, target2_val = None, None, None
            if price is not None and indicators and sig_action:
                atr_val = indicators.get("ATR", 0)
                sq = self._config.signal_quality
                sl_val, target_val, target2_val = _compute_sl_target(
                    price, atr_val, sig_action,
                    sl_multiplier=sq.sl_atr_multiplier,
                    target_rr_ratio=sq.target_rr_ratio,
                    target2_rr_ratio=sq.target2_rr_ratio,
                )

            msg = format_market_update(
                symbol=entry["symbol"],
                market_status=market_status,
                price=price,
                signal_action=sig_action,
                signal_confidence=sig.get("confidence") if sig else None,
                error=entry.get("error"),
                indicators=indicators,
                mode=self._config.execution.mode,
                min_signal_confidence=self._min_confidence(),
                sl=sl_val,
                target=target_val,
                target2=target2_val,
                confidence_adjustments=sig.get("adjustments", []) if sig else [],
            )
            self._ctx.notifier.send_message(msg)
            self._state.telegram_messages_sent += 1

        logger.info(
            "Market update sent",
            symbol_count=len(market_data),
            market_status=market_status,
        )

    async def _send_end_of_day_summary(self) -> None:
        if not self._ctx.notifier.enabled:
            return
        snapshot = self._ctx.portfolio_service.snapshot() if self._ctx.portfolio_service else None
        lines = [
            "End-of-Day Summary",
            f"Total Cycles: {self._state.current_cycle}",
            f"Signals Generated: {self._state.signals_generated}",
            f"Orders Placed: {self._state.orders_placed}",
            f"Errors: {self._state.errors}",
        ]
        if snapshot:
            lines.extend([
                f"Portfolio Value: {snapshot.total_value:.2f}",
                f"Total P&L: {snapshot.total_pnl:.2f}",
                f"Return: {snapshot.return_pct:.2f}%",
                f"Open Positions: {snapshot.open_position_count}",
            ])
        self._ctx.notifier.send_portfolio_summary("\n".join(lines))
        self._state.telegram_messages_sent += 1

    # ------------------------------------------------------------------
    # Monitoring
    # ------------------------------------------------------------------

    async def _run_health_check(self) -> None:
        """Run periodic health checks through the MonitoringService.

        Throttled so the full health sweep runs at most once per
        ``HEALTH_CHECK_INTERVAL`` minutes.  Health checks are
        best-effort: failures are logged, never fatal.
        """
        if self._ctx.monitoring is None:
            return

        now = utc_now()
        if self._last_health_check_at is not None:
            elapsed_minutes = (now - self._last_health_check_at).total_seconds() / 60.0
            if elapsed_minutes < HEALTH_CHECK_INTERVAL_MINUTES:
                return

        self._last_health_check_at = now
        try:
            report = await self._ctx.monitoring.collect_health_report()
            logger.info(
                "Health check complete",
                overall_status=report.overall_status.value,
                warnings=report.warning_count,
                critical=report.critical_count,
            )
            ops = getattr(self._ctx, "operations", None)
            if ops is not None:
                try:
                    broker_health = next(
                        (c for c in report.components if c.component_name == "broker"),
                        None,
                    )
                    if broker_health is not None:
                        healthy = broker_health.status.value in ("OK", "WARNING")
                        ops.record_broker_health(healthy=healthy)
                    else:
                        ops.record_broker_health(healthy=True)
                except Exception:
                    logger.exception("Operational monitor broker-health record failed")
        except Exception:
            logger.exception("Health check failed")

    # ------------------------------------------------------------------
    # Market close / shutdown
    # ------------------------------------------------------------------

    async def _handle_market_close(self) -> None:
        """Handle market close — signal shutdown so scheduler exits."""
        self._state.market_status = "closed"
        logger.info("Market closed — stopping runtime")
        self._shutdown_event.set()

    async def _perform_shutdown(self) -> None:
        """Execute the full shutdown sequence.

        Sends end-of-day summary (if configured), stop message, and
        closes audit logger.
        """
        self._state.is_running = False
        self._state.market_status = "shutdown"

        if self._telegram_bot_task and not self._telegram_bot_task.done():
            self._telegram_bot_task.cancel()
            try:
                await self._telegram_bot_task
            except (asyncio.CancelledError, Exception):
                pass
            self._telegram_bot_task = None

        await self._stop_market_feed()

        # Release the broker session (idempotent, best-effort) so the live
        # broker session is logged out on shutdown.
        broker = getattr(self._ctx.execution_service, "_broker", None)
        if broker is not None:
            try:
                await broker.close()
            except Exception:
                logger.exception("Failed to close broker during shutdown")

        if self._config.runtime.send_daily_summary:
            await self._send_end_of_day_summary()

        await self._send_telegram("Project Alpha stopped.")

        journal = self._ctx.evidence_journal
        if journal is not None:
            try:
                finalized = journal.finalize_incomplete()
                if finalized:
                    logger.info(
                        "Evidence journal: finalized incomplete trades",
                        count=finalized,
                    )
            except Exception:
                logger.exception("Failed to finalize incomplete evidence trades")

        if self._ctx.audit_logger:
            try:
                self._ctx.audit_logger.close()
            except Exception:
                logger.exception("Failed to close audit logger during shutdown")

        # Flush the safety-state snapshot so the final portfolio/risk state is
        # recoverable on the next restart (req 8).  Failure must surface, not
        # silently drop the persisted state.
        persister = getattr(self._ctx, "safety_persister", None)
        if persister is not None:
            try:
                if not await persister.persist():
                    logger.warning(
                        "Safety-state flush on shutdown failed — restart recovery "
                        "state may be stale"
                    )
            except Exception:
                logger.exception("Failed to persist safety state during shutdown")

        # Stop the operational-health monitor (heartbeat/liveness closed).
        ops = getattr(self._ctx, "operations", None)
        if ops is not None:
            try:
                ops.stop()
            except Exception:
                logger.exception("Failed to stop operational monitor during shutdown")

        logger.info(
            "Runtime shutdown complete",
            cycles=self._state.current_cycle,
            signals=self._state.signals_generated,
            orders=self._state.orders_placed,
            errors=self._state.errors,
        )

    # ------------------------------------------------------------------
    # Signal handling
    # ------------------------------------------------------------------

    def _setup_shutdown_handlers(self) -> None:
        """Register signal handlers for graceful shutdown."""

        def _log_stop_error(task: asyncio.Task) -> None:
            if task.cancelled():
                return
            exc = task.exception()
            if exc:
                logger.exception("Shutdown task failed", exc_info=exc)

        def _handle_signal() -> None:
            logger.info("Shutdown signal received — stopping runtime")
            task = asyncio.create_task(self.stop())
            task.add_done_callback(_log_stop_error)

        try:
            loop = asyncio.get_event_loop()
            loop.add_signal_handler(signal.SIGINT, _handle_signal)
            loop.add_signal_handler(signal.SIGTERM, _handle_signal)
        except (NotImplementedError, RuntimeError):
            pass

    # ------------------------------------------------------------------
    # Cycle logging
    # ------------------------------------------------------------------

    def _log_cycle_summary(self, duration_seconds: float) -> None:
        """Log a structured summary of the completed cycle."""
        logger.info(
            "Cycle completed",
            cycle=self._state.current_cycle,
            symbols=self._symbols,
            signals=self._state.signals_generated,
            orders=self._state.orders_placed,
            errors=self._state.errors,
            duration_ms=round(duration_seconds * 1000, 2),
            market_status=self._state.market_status,
        )
