"""Tests for trailing stop-loss and dynamic target exit logic in the runner.

Covers:
- Trailing stop ratchets the SL up once price advances (long & short).
- Target 1 is extended to Target 2 (let-winners-run) when trailing is armed.
- Trailing stop hit is closed as TAKE_PROFIT (profit protection, not a loss).
- Trailing disabled keeps static SL / Target 1 behaviour.
- Backward compatibility: positions without entry/atr fall back to static logic.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

from alpha.cli.bootstrap import BootstrapContext
from alpha.common.events import SignalAction
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.intelligence.market_data.session import MarketSession
from alpha.portfolio.models import Trade, TradeSide
from alpha.portfolio.service import PortfolioService
from alpha.runtime.runner import Runner, _apply_trailing
from alpha.runtime.state import RuntimeState

logger = get_logger(__name__)


def _make_config(mode: str = "development") -> AlphaConfig:
    config = AlphaConfig()
    config.system.mode = mode
    config.runtime.enabled = True
    config.runtime.interval_seconds = 60
    config.runtime.symbols = ["NIFTY"]
    return config


def _make_real_ctx() -> MagicMock:
    ctx = MagicMock(spec=BootstrapContext)
    ctx.notifier = MagicMock()
    ctx.notifier.enabled = False
    ctx.audit_logger = AuditLogger(audit_dir="logs/test_audit")
    ctx.event_bus = EventBus()
    ctx.portfolio_service = PortfolioService(
        event_bus=ctx.event_bus,
        audit_logger=ctx.audit_logger,
        config=AlphaConfig(),
        run_id="test-run",
    )
    ctx.execution_service = AsyncMock()
    ctx.risk_engine = MagicMock()
    ctx.market_data_provider = AsyncMock()
    ctx.signal_service = AsyncMock()
    ctx.trade_storage = None
    return ctx


def _make_mock_session(market_open: bool = True) -> MagicMock:
    session = MagicMock(spec=MarketSession)
    session.is_market_open.return_value = market_open
    session.is_market_closed.return_value = not market_open
    return session


def _open_position(ctx: MagicMock, side: TradeSide = TradeSide.BUY, price: float = 100.0) -> None:
    ctx.portfolio_service.process_trade(
        Trade(instrument="NIFTY", side=side, quantity=10, price=price)
    )


def _runner_with_levels(
    ctx: MagicMock, levels: dict[str, float | None], config: AlphaConfig | None = None
) -> Runner:
    runner = Runner(
        config=config or _make_config(),
        ctx=ctx,
        session=_make_mock_session(),
        state=RuntimeState(),
        interval_seconds=1,
    )
    runner._exit_levels["NIFTY"] = levels
    ctx.execution_service.execute.return_value = MagicMock(
        instrument="NIFTY",
        side=SignalAction.SELL,
        filled_quantity=10,
        avg_price=95.0,
    )
    return runner


# Long levels: entry 100, atr 2 -> activation 102, trailed sl distance 4.
# Final target extends to target3 (130) when trailing is armed.
LONG_LEVELS: dict[str, float | None] = {
    "sl": 95.0,
    "target1": 110.0,
    "target2": 120.0,
    "target3": 130.0,
    "entry": 100.0,
    "atr": 2.0,
}


class TestApplyTrailingPure:
    def test_no_entry_no_atr_returns_false(self) -> None:
        levels: dict[str, float | None] = {"sl": 95.0, "target1": 110.0}
        cfg = _make_config().signal_quality
        assert _apply_trailing(levels, 105.0, TradeSide.BUY, cfg) is False

    def test_below_activation_returns_false(self) -> None:
        levels: dict[str, float | None] = dict(LONG_LEVELS)
        cfg = _make_config().signal_quality
        assert _apply_trailing(levels, 101.0, TradeSide.BUY, cfg) is False
        # SL must not have ratcheted
        assert levels["sl"] == 95.0

    def test_above_activation_ratchets_sl_up(self) -> None:
        levels: dict[str, float | None] = dict(LONG_LEVELS)
        cfg = _make_config().signal_quality
        assert _apply_trailing(levels, 105.0, TradeSide.BUY, cfg) is True
        # trailed sl = 105 - 2.0*2 = 101
        assert levels["sl"] == 101.0

    def test_short_side_ratchets_sl_down(self) -> None:
        levels: dict[str, float | None] = {
            "sl": 105.0,
            "target1": 90.0,
            "target2": 80.0,
            "entry": 100.0,
            "atr": 2.0,
        }
        cfg = _make_config().signal_quality
        # short: activation when price <= entry - 1.0*atr = 98
        assert _apply_trailing(levels, 95.0, TradeSide.SELL, cfg) is True
        # trailed sl = 95 + 2.0*2 = 99
        assert levels["sl"] == 99.0


class TestTrailingRunner:
    @pytest.mark.asyncio
    async def test_arm_no_exit_ratchets_sl(self) -> None:
        ctx = _make_real_ctx()
        _open_position(ctx)
        runner = _runner_with_levels(ctx, dict(LONG_LEVELS))
        await runner._monitor_exits("NIFTY", 105.0)
        # armed, ratcheted to 101, no close
        assert ctx.execution_service.execute.await_count == 0
        assert ctx.portfolio_service.portfolio.get_instrument_position("NIFTY") is not None
        assert runner._exit_levels["NIFTY"]["sl"] == 101.0

    @pytest.mark.asyncio
    async def test_target1_extends_to_target2_no_close(self) -> None:
        ctx = _make_real_ctx()
        _open_position(ctx)
        runner = _runner_with_levels(ctx, dict(LONG_LEVELS))
        # price at target1 (110); with trailing armed it must NOT close here
        await runner._monitor_exits("NIFTY", 110.0)
        assert ctx.execution_service.execute.await_count == 0
        assert ctx.portfolio_service.portfolio.get_instrument_position("NIFTY") is not None

    @pytest.mark.asyncio
    async def test_target2_hit_is_informational_no_close(self) -> None:
        ctx = _make_real_ctx()
        _open_position(ctx)
        runner = _runner_with_levels(ctx, dict(LONG_LEVELS))
        # price at target2 (120); with trailing armed it must NOT close here
        # (only a follow-up notification is sent).
        await runner._monitor_exits("NIFTY", 120.0)
        assert ctx.execution_service.execute.await_count == 0
        assert ctx.portfolio_service.portfolio.get_instrument_position("NIFTY") is not None

    @pytest.mark.asyncio
    async def test_target3_hit_closes_take_profit(self) -> None:
        ctx = _make_real_ctx()
        _open_position(ctx)
        ctx.execution_service.execute.return_value = MagicMock(
            instrument="NIFTY", side=SignalAction.SELL, filled_quantity=10, avg_price=131.0
        )
        runner = _runner_with_levels(ctx, dict(LONG_LEVELS))
        # price at target3 (130); trailing armed -> final target reached -> close.
        await runner._monitor_exits("NIFTY", 131.0)
        assert ctx.execution_service.execute.await_count == 1
        assert ctx.portfolio_service.portfolio.get_instrument_position("NIFTY") is None

    @pytest.mark.asyncio
    async def test_trailing_stop_hit_closes_profit_take_profit(self) -> None:
        ctx = _make_real_ctx()
        _open_position(ctx)
        ctx.execution_service.execute.return_value = MagicMock(
            instrument="NIFTY", side=SignalAction.SELL, filled_quantity=10, avg_price=103.0
        )
        runner = _runner_with_levels(ctx, dict(LONG_LEVELS))
        # advance to 108 -> sl ratchets to 104
        await runner._monitor_exits("NIFTY", 108.0)
        assert ctx.execution_service.execute.await_count == 0
        # pull back to 103 -> <= trailed sl 104 -> exit (profit, price>entry)
        await runner._monitor_exits("NIFTY", 103.0)
        assert ctx.execution_service.execute.await_count == 1
        assert ctx.portfolio_service.portfolio.get_instrument_position("NIFTY") is None


class TestTrailingDisabled:
    @pytest.mark.asyncio
    async def test_trail_disabled_static_target1_close(self) -> None:
        config = _make_config()
        config.signal_quality.trail_enabled = False
        ctx = _make_real_ctx()
        _open_position(ctx)
        ctx.execution_service.execute.return_value = MagicMock(
            instrument="NIFTY", side=SignalAction.SELL, filled_quantity=10, avg_price=110.0
        )
        runner = _runner_with_levels(ctx, dict(LONG_LEVELS), config=config)
        # price at target1 with trailing off -> static TAKE_PROFIT close
        await runner._monitor_exits("NIFTY", 110.0)
        assert ctx.execution_service.execute.await_count == 1
        assert ctx.portfolio_service.portfolio.get_instrument_position("NIFTY") is None

    @pytest.mark.asyncio
    async def test_trail_disabled_static_stop_loss(self) -> None:
        config = _make_config()
        config.signal_quality.trail_enabled = False
        ctx = _make_real_ctx()
        _open_position(ctx)
        ctx.execution_service.execute.return_value = MagicMock(
            instrument="NIFTY", side=SignalAction.SELL, filled_quantity=10, avg_price=95.0
        )
        runner = _runner_with_levels(ctx, dict(LONG_LEVELS), config=config)
        await runner._monitor_exits("NIFTY", 95.0)
        assert ctx.execution_service.execute.await_count == 1


class TestTrailingBackwardCompat:
    @pytest.mark.asyncio
    async def test_no_entry_atr_falls_back_static(self) -> None:
        ctx = _make_real_ctx()
        _open_position(ctx)
        # Legacy levels without entry/atr
        runner = _runner_with_levels(
            ctx, {"sl": 95.0, "target1": 110.0, "target2": 120.0}
        )
        # price within bands -> no exit, SL unchanged (no ratchet)
        await runner._monitor_exits("NIFTY", 102.0)
        assert ctx.execution_service.execute.await_count == 0
        assert runner._exit_levels["NIFTY"]["sl"] == 95.0

    @pytest.mark.asyncio
    async def test_no_entry_atr_static_stop_still_works(self) -> None:
        ctx = _make_real_ctx()
        _open_position(ctx)
        ctx.execution_service.execute.return_value = MagicMock(
            instrument="NIFTY", side=SignalAction.SELL, filled_quantity=10, avg_price=95.0
        )
        runner = _runner_with_levels(
            ctx, {"sl": 95.0, "target1": 110.0, "target2": 120.0}
        )
        await runner._monitor_exits("NIFTY", 95.0)
        assert ctx.execution_service.execute.await_count == 1
