"""Tests for improved Telegram trading signal messages.

Covers the rich BUY/SELL entry message (Entry / SL / Target 1 / 2 / 3) and the
follow-up notifications emitted when each target or the trailing/static stop is
hit.  Verifies:

- 3-target SL/TP computation (``_compute_sl_target_full``) for long & short.
- Entry message contains all four levels + confidence/trend/R:R/trailing.
- Target 1 / 2 / 3 hit messages have the correct structure.
- Trailing-SL-hit and static-SL-hit messages read correctly.
- Notifications are sent at most once per event (``_notify_once`` + monitor).
- No live order side-effects change: exits still place exactly one exit order.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from alpha.cli.bootstrap import BootstrapContext
from alpha.common.events import SignalAction
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.intelligence.market_data.session import MarketSession
from alpha.portfolio.models import Trade, TradeSide
from alpha.portfolio.service import PortfolioService
from alpha.runtime.runner import (
    Runner,
    _compute_sl_target,
    _compute_sl_target_full,
    _fmt_money,
    _format_entry_signal_message,
    _format_final_target_message,
    _format_static_sl_hit_message,
    _format_target_hit_message,
    _format_trailing_sl_hit_message,
)
from alpha.runtime.state import RuntimeState

logger = get_logger(__name__)


# ---------------------------------------------------------------------------
# SL / TP computation
# ---------------------------------------------------------------------------

def test_compute_sl_target_full_buy() -> None:
    sl, t1, t2, t3 = _compute_sl_target_full(
        100.0, 2.0, "BUY",
        sl_multiplier=1.5, target_rr_ratio=2.0, target2_rr_ratio=3.5, target3_rr_ratio=5.0,
    )
    assert sl == 97.0
    assert t1 == 106.0
    assert t2 == 110.5
    assert t3 == 115.0


def test_compute_sl_target_full_sell() -> None:
    sl, t1, t2, t3 = _compute_sl_target_full(
        100.0, 2.0, "SELL",
        sl_multiplier=1.5, target_rr_ratio=2.0, target2_rr_ratio=3.5, target3_rr_ratio=5.0,
    )
    assert sl == 103.0
    assert t1 == 94.0
    assert t2 == 89.5
    assert t3 == 85.0


def test_compute_sl_target_full_invalid() -> None:
    assert (None, None, None, None) == _compute_sl_target_full(100.0, 0.0, "BUY")
    assert (None, None, None, None) == _compute_sl_target_full(0.0, 2.0, "BUY")


def test_compute_sl_target_backward_compat_3tuple() -> None:
    sl, t1, t2 = _compute_sl_target(100.0, 2.0, "BUY")
    assert sl == 97.0
    assert t1 == 106.0
    assert t2 == 110.5


# ---------------------------------------------------------------------------
# Entry signal message
# ---------------------------------------------------------------------------

def test_entry_message_buy_has_all_levels() -> None:
    msg = _format_entry_signal_message(
        symbol="NIFTY",
        side="BUY",
        entry=100.0,
        sl=97.0,
        target1=106.0,
        target2=110.5,
        target3=115.0,
        confidence_pct=82.0,
        rr_ratio=2.0,
        trailing_enabled=True,
        breakeven=True,
    )
    assert "Nifty" in msg
    assert "BUY" in msg
    assert "Entry: " in msg and "100" in msg
    assert "Stop Loss: " in msg and "97" in msg
    assert "Target 1: " in msg and "106" in msg
    assert "Target 2: " in msg and "110.5" in msg
    assert "Target 3: " in msg and "115" in msg
    assert "Confidence: 82%" in msg
    assert "Risk/Reward: 1:2" in msg
    assert "Trailing: Activates after Target 1" in msg
    assert "Breakeven protection: ON" in msg


def test_entry_message_sell_flips_levels() -> None:
    msg = _format_entry_signal_message(
        symbol="BANKNIFTY",
        side="SELL",
        entry=100.0,
        sl=103.0,
        target1=94.0,
        target2=89.5,
        target3=85.0,
        confidence_pct=None,
        rr_ratio=2.0,
        trailing_enabled=False,
        breakeven=False,
    )
    assert "SELL" in msg
    assert "Trailing: OFF" in msg
    assert "Breakeven protection: OFF" in msg
    assert "Stop Loss: " in msg and "103" in msg
    assert "Target 3: " in msg and "85" in msg


def test_entry_message_rupee_formatting() -> None:
    msg = _format_entry_signal_message(
        symbol="NIFTY", side="BUY", entry=100.0, sl=97.0,
        target1=106.0, target2=110.5, target3=115.0,
        confidence_pct=50.0, rr_ratio=2.0,
        trailing_enabled=True, breakeven=True,
    )
    assert "\u20b9100" in msg  # ₹100


# ---------------------------------------------------------------------------
# Target / stop hit messages
# ---------------------------------------------------------------------------

def test_target1_hit_message_shows_trailing_activation() -> None:
    msg = _format_target_hit_message(
        "NIFTY", "BUY", "TARGET 1", entry=100.0, current=106.0, target=106.0,
        trailing_activated=True, new_sl=100.0, next_target=110.5,
    )
    assert "TARGET 1 HIT" in msg
    assert "Trailing SL ACTIVATED" in msg
    assert "New SL: " in msg and "100" in msg
    assert "Next Target: " in msg and "110.5" in msg


def test_target2_hit_message_shows_next_target() -> None:
    msg = _format_target_hit_message(
        "NIFTY", "BUY", "TARGET 2", entry=100.0, current=110.5, target=110.5,
        new_sl=104.0, next_target=115.0,
    )
    assert "TARGET 2 HIT" in msg
    assert "Profit protected" in msg
    assert "Next Target: " in msg and "115" in msg
    assert "Trailing SL: " in msg and "104" in msg


def test_target3_hit_message_final() -> None:
    msg = _format_target_hit_message(
        "NIFTY", "BUY", "TARGET 3", entry=100.0, current=115.0, target=115.0,
    )
    assert "TARGET 3 HIT" in msg
    assert "Final target reached" in msg
    assert "Trade completed" in msg


def test_final_target_message() -> None:
    msg = _format_final_target_message(
        "NIFTY", "BUY", "TARGET 3", entry=100.0, price=115.0, target=115.0,
    )
    assert "TARGET 3 HIT (FINAL)" in msg
    assert "Trade completed" in msg


def test_trailing_sl_hit_message() -> None:
    msg = _format_trailing_sl_hit_message("NIFTY", entry=100.0, exit_price=104.0)
    assert "TRAILING SL HIT" in msg
    assert "Profit protected" in msg
    assert "Result: PROFIT" in msg


def test_static_sl_hit_message() -> None:
    msg = _format_static_sl_hit_message("NIFTY", entry=100.0, exit_price=97.0)
    assert "STOP LOSS HIT" in msg
    assert "Trade closed" in msg
    assert "Result: LOSS" in msg


# ---------------------------------------------------------------------------
# Notification dedup via _notify_once
# ---------------------------------------------------------------------------

def _runner_with_notifier(enabled: bool = True) -> tuple[Runner, MagicMock]:
    config = AlphaConfig()
    config.runtime.symbols = ["NIFTY"]
    ctx = MagicMock(spec=BootstrapContext)
    ctx.notifier = MagicMock()
    ctx.notifier.enabled = enabled
    ctx.notifier.send_message = MagicMock()
    ctx.notifier.send_execution_alert = MagicMock()
    runner = Runner(
        config=config, ctx=ctx, session=MagicMock(spec=MarketSession),
        state=RuntimeState(), interval_seconds=1,
    )
    return runner, ctx.notifier


@pytest.mark.asyncio
async def test_notify_once_sends_only_once_per_key() -> None:
    runner, notifier = _runner_with_notifier()
    await runner._notify_once("NIFTY", "entry", "first entry")
    await runner._notify_once("NIFTY", "entry", "duplicate entry")
    assert notifier.send_message.call_count == 1
    assert notifier.send_message.call_args[0][0] == "first entry"


@pytest.mark.asyncio
async def test_notify_once_disabled_sends_nothing() -> None:
    runner, notifier = _runner_with_notifier(enabled=False)
    await runner._notify_once("NIFTY", "entry", "msg")
    assert notifier.send_message.call_count == 0


# ---------------------------------------------------------------------------
# Monitor exit follow-up notifications (with notifier enabled, capturing)
# ---------------------------------------------------------------------------

def _real_ctx_with_notifier() -> MagicMock:
    ctx = MagicMock(spec=BootstrapContext)
    ctx.notifier = MagicMock()
    ctx.notifier.enabled = True
    ctx.notifier.send_message = MagicMock()
    ctx.notifier.send_execution_alert = MagicMock()
    ctx.audit_logger = AuditLogger(audit_dir="logs/test_audit")
    ctx.event_bus = EventBus()
    ctx.portfolio_service = PortfolioService(
        event_bus=ctx.event_bus, audit_logger=ctx.audit_logger,
        config=AlphaConfig(), run_id="test-run",
    )
    ctx.execution_service = AsyncMock()
    ctx.risk_engine = MagicMock()
    ctx.market_data_provider = AsyncMock()
    ctx.signal_service = AsyncMock()
    ctx.trade_storage = None
    return ctx


def _open(runner: Runner, side: TradeSide = TradeSide.BUY, price: float = 100.0) -> None:
    runner._ctx.portfolio_service.process_trade(
        Trade(instrument="NIFTY", side=side, quantity=10, price=price)
    )


LEVELS_T3: dict[str, float | None] = {
    "sl": 95.0, "target1": 110.0, "target2": 120.0, "target3": 130.0,
    "entry": 100.0, "atr": 2.0,
}


def _runner_for_monitor(levels: dict[str, float | None]) -> Runner:
    config = AlphaConfig()
    config.runtime.symbols = ["NIFTY"]
    ctx = _real_ctx_with_notifier()
    ctx.execution_service.execute.return_value = MagicMock(
        instrument="NIFTY", side=SignalAction.SELL, filled_quantity=10, avg_price=131.0,
    )
    runner = Runner(
        config=config, ctx=ctx, session=MagicMock(spec=MarketSession),
        state=RuntimeState(), interval_seconds=1,
    )
    runner._exit_levels["NIFTY"] = dict(levels)
    return runner


@pytest.mark.asyncio
async def test_monitor_sends_t1_t2_informational_then_t3_close() -> None:
    runner = _runner_for_monitor(LEVELS_T3)
    _open(runner)
    # Advance through T1, T2, then T3 in separate cycles.
    await runner._monitor_exits("NIFTY", 111.0)  # T1 hit (informational)
    await runner._monitor_exits("NIFTY", 121.0)  # T2 hit (informational)
    await runner._monitor_exits("NIFTY", 131.0)  # T3 hit -> close
    texts = [c.args[0] for c in runner._ctx.notifier.send_message.call_args_list]
    assert any("TARGET 1 HIT" in t for t in texts)
    assert any("TARGET 2 HIT" in t for t in texts)
    assert any("TARGET 3 HIT (FINAL)" in t for t in texts)
    assert runner._ctx.execution_service.execute.await_count == 1


@pytest.mark.asyncio
async def test_monitor_t1_informational_sent_once() -> None:
    runner = _runner_for_monitor(LEVELS_T3)
    _open(runner)
    await runner._monitor_exits("NIFTY", 111.0)
    await runner._monitor_exits("NIFTY", 112.0)  # still past T1, must NOT resend
    t1_count = sum(
        1 for c in runner._ctx.notifier.send_message.call_args_list
        if "TARGET 1 HIT" in c.args[0]
    )
    assert t1_count == 1
    assert runner._ctx.execution_service.execute.await_count == 0


@pytest.mark.asyncio
async def test_monitor_trailing_sl_sends_profit_message() -> None:
    runner = _runner_for_monitor(LEVELS_T3)
    _open(runner)
    await runner._monitor_exits("NIFTY", 108.0)  # arm + ratchet sl to 104
    await runner._monitor_exits("NIFTY", 103.0)  # pull back <= 104 -> trailing SL
    texts = [c.args[0] for c in runner._ctx.notifier.send_message.call_args_list]
    assert any("TRAILING SL HIT" in t for t in texts)
    assert any("Result: PROFIT" in t for t in texts)
    assert runner._ctx.execution_service.execute.await_count == 1


@pytest.mark.asyncio
async def test_monitor_static_sl_sends_loss_message() -> None:
    config = AlphaConfig()
    config.signal_quality.trail_enabled = False
    runner = _runner_for_monitor(LEVELS_T3)
    runner._config = config
    runner._ctx.execution_service.execute.return_value = MagicMock(
        instrument="NIFTY", side=SignalAction.SELL, filled_quantity=10, avg_price=95.0,
    )
    _open(runner)
    await runner._monitor_exits("NIFTY", 95.0)  # <= sl
    texts = [c.args[0] for c in runner._ctx.notifier.send_message.call_args_list]
    assert any("STOP LOSS HIT" in t for t in texts)
    assert any("Result: LOSS" in t for t in texts)
    assert runner._ctx.execution_service.execute.await_count == 1


@pytest.mark.asyncio
async def test_monitor_static_t1_sends_target1_message() -> None:
    config = AlphaConfig()
    config.signal_quality.trail_enabled = False
    runner = _runner_for_monitor(LEVELS_T3)
    runner._config = config
    runner._ctx.execution_service.execute.return_value = MagicMock(
        instrument="NIFTY", side=SignalAction.SELL, filled_quantity=10, avg_price=110.0,
    )
    _open(runner)
    await runner._monitor_exits("NIFTY", 110.0)  # >= target1
    texts = [c.args[0] for c in runner._ctx.notifier.send_message.call_args_list]
    assert any("TARGET 1 HIT" in t for t in texts)
    assert runner._ctx.execution_service.execute.await_count == 1


@pytest.mark.asyncio
async def test_notifications_cleared_after_close() -> None:
    runner = _runner_for_monitor(LEVELS_T3)
    _open(runner)
    await runner._monitor_exits("NIFTY", 131.0)  # T3 -> close
    assert "NIFTY" not in runner._exit_notifications
    assert runner._ctx.execution_service.execute.await_count == 1
