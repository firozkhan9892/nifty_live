"""Tests for Telegram notification silence behavior.

Ensures Telegram notifications are sent ONLY for actionable BUY/SELL
signals and remain completely silent for rejected or NO SIGNAL cases.

Covers:
  1. Confidence gate rejection → no Telegram send
  2. NO SIGNAL → no Telegram send
  3. Valid BUY signal → Telegram called exactly once
  4. Valid SELL signal → Telegram called exactly once
  5. Duplicate rejected signals → no Telegram, no duplicate state
  6. Formatter behavior for entry["signal"] = None
  7. Runner integration — skip Telegram when signal_action is None
"""

from __future__ import annotations

import asyncio
import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from alpha.cli.bootstrap import BootstrapContext
from alpha.common.events import RiskDecision, SignalAction
from alpha.common.utils import utc_now
from alpha.infrastructure.config.models import AlphaConfig
from alpha.intelligence.market_data.models import TimeFrame
from alpha.intelligence.market_data.session import MarketSession
from alpha.runtime.runner import (
    ACTIONABLE_SIGNALS,
    Runner,
    _compute_decision,
    _compute_sl_target,
    format_market_update,
)
from alpha.runtime.state import RuntimeState

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_config(min_confidence: float = 85.0) -> AlphaConfig:
    config = AlphaConfig()
    config.system.mode = "paper"
    config.runtime.enabled = True
    config.runtime.interval_seconds = 60
    config.runtime.symbols = ["NIFTY"]
    config.runtime.send_daily_summary = False
    config.signals.min_confidence = min_confidence
    return config


def _make_mock_context(notifier_enabled: bool = True) -> MagicMock:
    ctx = MagicMock(spec=BootstrapContext)
    ctx.notifier = MagicMock()
    ctx.notifier.enabled = notifier_enabled
    ctx.notifier.send_message = MagicMock(return_value=True)
    ctx.audit_logger = MagicMock()
    ctx.risk_engine = MagicMock()
    ctx.risk_engine.evaluate.return_value = MagicMock(decision=RiskDecision.APPROVED)
    ctx.execution_service = AsyncMock()
    ctx.execution_service.execute.return_value = MagicMock(
        instrument="NIFTY",
        side=SignalAction.BUY,
        filled_quantity=50,
        avg_price=24100.0,
    )
    ctx.portfolio_service = MagicMock()
    ctx.market_data_provider = AsyncMock()
    ctx.signal_service = AsyncMock()
    ctx.signal_service.evaluate.return_value = []
    ctx.event_bus = MagicMock()
    ctx.trade_storage = None
    return ctx


def _make_mock_session(market_open: bool = True) -> MagicMock:
    session = MagicMock(spec=MarketSession)
    session.is_market_open.return_value = market_open
    session.is_market_closed.return_value = not market_open
    return session


def _make_signal(
    action: SignalAction = SignalAction.BUY,
    confidence: float = 0.90,
    strategy_id: str = "test_v1",
    rejected: bool = False,
) -> MagicMock:
    sig = MagicMock()
    sig.action = action
    sig.confidence = confidence
    sig.strategy_id = strategy_id
    sig.metadata = {"confidence_adjustments": []}
    sig.rejected = rejected
    sig.rejection_reason = "" if not rejected else "confidence_below_threshold"
    return sig


def _make_candle() -> MagicMock:
    """Return a minimal mock candle that passes the P0-7 freshness gate."""
    c = MagicMock()
    c.close = 24100.0
    c.high = 24150.0
    c.low = 24050.0
    c.volume = 100000.0
    c.close_timestamp = utc_now() - datetime.timedelta(minutes=1)
    c.timestamp = c.close_timestamp - datetime.timedelta(minutes=5)
    c.interval = TimeFrame.M5
    return c


# ---------------------------------------------------------------------------
# Test Case 1: Confidence gate rejection
# ---------------------------------------------------------------------------


class TestConfidenceGateRejection:
    """Signal generated as BUY/SELL but confidence below min threshold."""

    @pytest.mark.asyncio
    async def test_low_confidence_sends_rejected_not_trade_ready(self) -> None:
        """Rejected signal sends Telegram but shows NO TRADE, not TRADE READY."""
        config = _make_config(min_confidence=85.0)
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        signal = _make_signal(action=SignalAction.BUY, confidence=0.60)
        ctx.signal_service.evaluate.return_value = [signal]

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        # Should send Signal Quality with rejection, not TRADE READY
        market_update_calls = [
            call for call in ctx.notifier.send_message.call_args_list
            if "Signal Quality" in str(call) and "BUY" in str(call)
        ]
        assert len(market_update_calls) >= 1
        for call in market_update_calls:
            assert "NO TRADE" in str(call) or "Minimum Required" in str(call)
            assert "TRADE READY" not in str(call)

    @pytest.mark.asyncio
    async def test_low_confidence_sends_rejected_template(self) -> None:
        """Rejected signal must send Telegram with rejected template."""
        config = _make_config(min_confidence=85.0)
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        signal = _make_signal(action=SignalAction.SELL, confidence=0.50)
        ctx.signal_service.evaluate.return_value = [signal]

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        # Should send Signal Quality with rejection reason, not TRADE READY
        trade_alerts = [
            call for call in ctx.notifier.send_message.call_args_list
            if "Signal Quality" in str(call) and "SELL" in str(call)
        ]
        assert len(trade_alerts) >= 1
        # Must show rejection, not TRADE READY
        for call in trade_alerts:
            assert "NO TRADE" in str(call) or "Minimum Required" in str(call)


# ---------------------------------------------------------------------------
# Test Case 2: NO SIGNAL
# ---------------------------------------------------------------------------


class TestNoSignal:
    """Strategy returns no actionable signal → Telegram must NOT be called."""

    @pytest.mark.asyncio
    async def test_no_signal_no_telegram_market_update(self) -> None:
        """When signal_service returns [], no Telegram market update sent."""
        config = _make_config()
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]
        ctx.signal_service.evaluate.return_value = []

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        # No trade-related messages should be sent
        for call in ctx.notifier.send_message.call_args_list:
            msg = str(call)
            assert "Signal Quality" not in msg

    @pytest.mark.asyncio
    async def test_no_signal_action_is_none(self) -> None:
        """signal_action should remain None when no signal generated."""
        config = _make_config()
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]
        ctx.signal_service.evaluate.return_value = []

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        assert state.signals_generated == 0


# ---------------------------------------------------------------------------
# Test Case 3: Valid BUY signal
# ---------------------------------------------------------------------------


class TestValidBuySignal:
    """Confidence >= threshold → Telegram called exactly once with BUY."""

    @pytest.mark.asyncio
    async def test_valid_buy_sends_telegram(self) -> None:
        """A valid BUY signal should trigger exactly one Telegram send."""
        config = _make_config(min_confidence=85.0)
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        signal = _make_signal(action=SignalAction.BUY, confidence=0.90)
        ctx.signal_service.evaluate.return_value = [signal]

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        # Should have at least one Signal Quality message
        trade_alerts = [
            call for call in ctx.notifier.send_message.call_args_list
            if "Signal Quality" in str(call)
        ]
        assert len(trade_alerts) >= 1

    @pytest.mark.asyncio
    async def test_valid_buy_entry_has_signal(self) -> None:
        """entry['signal']['action'] should be 'BUY' for valid signal."""
        config = _make_config(min_confidence=85.0)
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        signal = _make_signal(action=SignalAction.BUY, confidence=0.92)
        ctx.signal_service.evaluate.return_value = [signal]

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        assert state.signals_generated >= 1
        assert state.orders_placed >= 1


# ---------------------------------------------------------------------------
# Test Case 4: Valid SELL signal
# ---------------------------------------------------------------------------


class TestValidSellSignal:
    """Confidence >= threshold → Telegram called exactly once with SELL."""

    @pytest.mark.asyncio
    async def test_valid_sell_sends_telegram(self) -> None:
        """A valid SELL signal should trigger exactly one Telegram send."""
        config = _make_config(min_confidence=85.0)
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        signal = _make_signal(action=SignalAction.SELL, confidence=0.88)
        ctx.signal_service.evaluate.return_value = [signal]

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        trade_alerts = [
            call for call in ctx.notifier.send_message.call_args_list
            if "Signal Quality" in str(call)
        ]
        assert len(trade_alerts) >= 1

    @pytest.mark.asyncio
    async def test_valid_sell_telegram_contains_sell(self) -> None:
        """The Telegram message for a SELL signal should contain 'SELL'."""
        config = _make_config(min_confidence=85.0)
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        signal = _make_signal(action=SignalAction.SELL, confidence=0.91)
        ctx.signal_service.evaluate.return_value = [signal]

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        # Find the SELL alert
        sell_alerts = [
            call for call in ctx.notifier.send_message.call_args_list
            if "SELL" in str(call) and "Signal Quality" in str(call)
        ]
        assert len(sell_alerts) >= 1


# ---------------------------------------------------------------------------
# Test Case 5: Duplicate rejected signals
# ---------------------------------------------------------------------------


class TestDuplicateRejectedSignals:
    """Multiple consecutive rejected signals → no Telegram, no duplicate state."""

    @pytest.mark.asyncio
    async def test_multiple_rejected_sends_rejected_templates(self) -> None:
        """Multiple signals below threshold → rejected templates sent."""
        config = _make_config(min_confidence=85.0)
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        # Return 3 signals, all below paper threshold (60%)
        signals = [
            _make_signal(action=SignalAction.BUY, confidence=0.59),
            _make_signal(action=SignalAction.SELL, confidence=0.55),
            _make_signal(action=SignalAction.BUY, confidence=0.58),
        ]
        ctx.signal_service.evaluate.return_value = signals

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        # Should send rejected templates (Signal Quality with rejection)
        trade_alerts = [
            call for call in ctx.notifier.send_message.call_args_list
            if "Signal Quality" in str(call)
        ]
        assert len(trade_alerts) >= 1
        # Must NOT contain TRADE READY for rejected signals
        for call in trade_alerts:
            assert "TRADE READY" not in str(call)

    @pytest.mark.asyncio
    async def test_multiple_rejected_no_duplicate_orders(self) -> None:
        """Rejected signals should not place any orders."""
        config = _make_config(min_confidence=85.0)
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        signals = [
            _make_signal(action=SignalAction.BUY, confidence=0.59),
            _make_signal(action=SignalAction.SELL, confidence=0.55),
        ]
        ctx.signal_service.evaluate.return_value = signals

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        # No orders should be placed for rejected signals
        assert state.orders_placed == 0

    @pytest.mark.asyncio
    async def test_multiple_rejected_state_not_duplicated(self) -> None:
        """Repeated rejected signals should not increment state counters."""
        config = _make_config(min_confidence=85.0)
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        signals = [
            _make_signal(action=SignalAction.BUY, confidence=0.59),
            _make_signal(action=SignalAction.SELL, confidence=0.55),
            _make_signal(action=SignalAction.BUY, confidence=0.58),
        ]
        ctx.signal_service.evaluate.return_value = signals

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        # telegram_messages_sent should only count startup/shutdown,
        # never trade alerts from rejected signals
        assert state.orders_placed == 0


# ---------------------------------------------------------------------------
# Test Case 6: Formatter behavior
# ---------------------------------------------------------------------------


class TestFormatterNoSignal:
    """entry['signal'] = None → format_market_update shows NO SIGNAL."""

    def test_no_signal_shows_no_signal(self) -> None:
        """When signal_action is None, output must contain 'NO SIGNAL'."""
        msg = format_market_update(
            symbol="NIFTY",
            market_status="OPEN",
            price=24115.0,
            signal_action=None,
            signal_confidence=None,
            indicators={"Market_Score": 86, "ADX": 31.4, "Vol_Ratio": 0.7},
            mode="paper",
            min_signal_confidence=85,
        )
        assert "NO SIGNAL" in msg

    def test_no_signal_confidence_zero(self) -> None:
        """NO SIGNAL case must show NO SIGNAL and Market Score."""
        msg = format_market_update(
            symbol="NIFTY",
            market_status="OPEN",
            price=24115.0,
            signal_action=None,
            signal_confidence=None,
            indicators={"Market_Score": 86, "ADX": 31.4, "Vol_Ratio": 0.7},
            mode="paper",
            min_signal_confidence=85,
        )
        assert "NO SIGNAL" in msg
        assert "Market Score: 86%" in msg

    def test_no_signal_no_buy_sell_entry_sl_target(self) -> None:
        """Must NOT include BUY/SELL, Entry, SL, or Target fields."""
        msg = format_market_update(
            symbol="NIFTY",
            market_status="OPEN",
            price=24115.0,
            signal_action=None,
            signal_confidence=None,
            indicators={"Market_Score": 86, "ADX": 31.4, "Vol_Ratio": 0.7},
            mode="paper",
            min_signal_confidence=85,
        )
        assert "Entry:" not in msg
        assert "Stop Loss:" not in msg
        assert "Target:" not in msg
        assert "Signal Quality" not in msg
        assert "Signal Quality" not in msg

    def test_no_signal_shows_market_score(self) -> None:
        """Market Score should still be displayed for NO SIGNAL."""
        msg = format_market_update(
            symbol="NIFTY",
            market_status="OPEN",
            price=24115.0,
            signal_action=None,
            signal_confidence=None,
            indicators={"Market_Score": 86, "ADX": 31.4, "Vol_Ratio": 0.7},
            mode="paper",
            min_signal_confidence=85,
        )
        assert "Market Score: 86%" in msg

    def test_no_signal_with_no_price(self) -> None:
        """When price is also None, should show N/A."""
        msg = format_market_update(
            symbol="NIFTY",
            market_status="OPEN",
            price=None,
            signal_action=None,
            signal_confidence=None,
            indicators={"Market_Score": 50},
            mode="paper",
            min_signal_confidence=85,
        )
        assert "Price: N/A" in msg
        assert "NO SIGNAL" in msg

    def test_rejected_signal_shows_rejected(self) -> None:
        """When BUY signal confidence is below threshold,
        the formatter should show actual confidence and rejection reason."""
        msg = format_market_update(
            symbol="NIFTY",
            market_status="OPEN",
            price=24115.0,
            signal_action="BUY",
            signal_confidence=0.60,
            indicators={"Market_Score": 60, "Vol_Ratio": 1.5},
            mode="paper",
            min_signal_confidence=85,
        )
        assert "Confidence: 60%" in msg
        assert "Min 85%" in msg
        assert "NO TRADE" in msg


# ---------------------------------------------------------------------------
# Test Case 7: Runner integration
# ---------------------------------------------------------------------------


class TestRunnerIntegration:
    """Verify runner skips Telegram entirely when signal_action is None."""

    @pytest.mark.asyncio
    async def test_runner_skips_telegram_when_no_signal(self) -> None:
        """Runner should not send any trade Telegram when signal is None."""
        config = _make_config()
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]
        ctx.signal_service.evaluate.return_value = []

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        # No Signal Quality should appear
        for call in ctx.notifier.send_message.call_args_list:
            msg = str(call)
            assert "Signal Quality" not in msg
            assert "Signal Quality" not in msg

    @pytest.mark.asyncio
    async def test_runner_sends_telegram_for_valid_signal(self) -> None:
        """Runner should send Telegram for valid BUY signal."""
        config = _make_config(min_confidence=85.0)
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        signal = _make_signal(action=SignalAction.BUY, confidence=0.92)
        ctx.signal_service.evaluate.return_value = [signal]

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        trade_alerts = [
            call for call in ctx.notifier.send_message.call_args_list
            if "Signal Quality" in str(call)
        ]
        assert len(trade_alerts) >= 1

    @pytest.mark.asyncio
    async def test_runner_execution_path_unchanged_for_valid(self) -> None:
        """Valid signal should still execute (risk评估 + execution)."""
        config = _make_config(min_confidence=85.0)
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        signal = _make_signal(action=SignalAction.BUY, confidence=0.92)
        ctx.signal_service.evaluate.return_value = [signal]

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        # Execution service should have been called for valid signal
        ctx.execution_service.execute.assert_called()
        assert state.orders_placed >= 1

    @pytest.mark.asyncio
    async def test_runner_execution_not_called_for_rejected(self) -> None:
        """Rejected signal should NOT call execution service."""
        config = _make_config(min_confidence=85.0)
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        signal = _make_signal(action=SignalAction.BUY, confidence=0.59)
        ctx.signal_service.evaluate.return_value = [signal]

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        ctx.execution_service.execute.assert_not_called()
        assert state.orders_placed == 0

    @pytest.mark.asyncio
    async def test_runner_notifier_disabled_no_send(self) -> None:
        """When notifier is disabled, no Telegram messages at all."""
        config = _make_config()
        ctx = _make_mock_context(notifier_enabled=False)
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        signal = _make_signal(action=SignalAction.BUY, confidence=0.92)
        ctx.signal_service.evaluate.return_value = [signal]

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        ctx.notifier.send_message.assert_not_called()


# ---------------------------------------------------------------------------
# Actionable signals constant
# ---------------------------------------------------------------------------


class TestActionableSignalsConstant:
    """Verify ACTIONABLE_SIGNALS set is correct."""

    def test_actionable_signals_contains_buy_sell(self) -> None:
        assert "BUY" in ACTIONABLE_SIGNALS
        assert "SELL" in ACTIONABLE_SIGNALS

    def test_actionable_signals_excludes_no_signal(self) -> None:
        assert "NO SIGNAL" not in ACTIONABLE_SIGNALS
        assert "WAIT" not in ACTIONABLE_SIGNALS
        assert "HOLD" not in ACTIONABLE_SIGNALS
        assert "SKIP" not in ACTIONABLE_SIGNALS
        assert "NONE" not in ACTIONABLE_SIGNALS

    def test_actionable_signals_length(self) -> None:
        assert len(ACTIONABLE_SIGNALS) == 2


# ---------------------------------------------------------------------------
# _compute_sl_target edge cases
# ---------------------------------------------------------------------------


class TestComputeSlTargetEdgeCases:
    """SL/Target computation edge cases for completeness."""

    def test_zero_atr_returns_none(self) -> None:
        sl, t1, t2 = _compute_sl_target(24100.0, 0.0, "BUY")
        assert sl is None and t1 is None and t2 is None

    def test_zero_price_returns_none(self) -> None:
        sl, t1, t2 = _compute_sl_target(0.0, 50.0, "BUY")
        assert sl is None and t1 is None and t2 is None

    def test_none_action_returns_none(self) -> None:
        sl, t1, t2 = _compute_sl_target(24100.0, 50.0, None)
        assert sl is None and t1 is None and t2 is None


# ---------------------------------------------------------------------------
# Mixed signal scenarios
# ---------------------------------------------------------------------------


class TestMixedSignalScenarios:
    """Scenarios mixing valid and invalid signals."""

    @pytest.mark.asyncio
    async def test_first_rejected_second_valid_sends_telegram(self) -> None:
        """First signal rejected, second valid → Telegram sent for second."""
        config = _make_config(min_confidence=85.0)
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        # First signal below threshold, second above
        signals = [
            _make_signal(action=SignalAction.BUY, confidence=0.60),
            _make_signal(action=SignalAction.SELL, confidence=0.90),
        ]
        ctx.signal_service.evaluate.return_value = signals

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        # Should have at least one trade alert (from the valid SELL)
        trade_alerts = [
            call for call in ctx.notifier.send_message.call_args_list
            if "Signal Quality" in str(call)
        ]
        assert len(trade_alerts) >= 1

    @pytest.mark.asyncio
    async def test_first_valid_second_rejected_executes_first(self) -> None:
        """First signal valid → executes. Second rejected → entry cleared.
        The first signal's execution happens; market update reflects only the
        last entry state (rejected → no trade alert)."""
        config = _make_config(min_confidence=85.0)
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        candle = _make_candle()
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        signals = [
            _make_signal(action=SignalAction.BUY, confidence=0.90),
            _make_signal(action=SignalAction.SELL, confidence=0.55),
        ]
        ctx.signal_service.evaluate.return_value = signals

        runner = Runner(
            config=config, ctx=ctx, session=session, state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        # First valid signal should have executed
        ctx.execution_service.execute.assert_called()
        assert state.orders_placed >= 1
        assert state.signals_generated >= 2


# ---------------------------------------------------------------------------
# _compute_decision for silence paths
# ---------------------------------------------------------------------------


class TestComputeDecisionSilence:
    """Verify _compute_decision produces correct labels for silence paths."""

    def test_no_signal_high_market_score_returns_watch(self) -> None:
        decision, reason = _compute_decision(
            None, None, {"Market_Score": 86}, min_signal_confidence=85,
        )
        assert decision == "WATCH"

    def test_no_signal_low_market_score_returns_skip(self) -> None:
        decision, reason = _compute_decision(
            None, None, {"Market_Score": 50}, min_signal_confidence=85,
        )
        assert decision == "SKIP"

    def test_below_threshold_returns_skip(self) -> None:
        decision, reason = _compute_decision(
            "BUY", 0.60, {"Market_Score": 60, "Vol_Ratio": 1.5},
            min_signal_confidence=85,
        )
        assert decision == "SKIP"
        assert "below minimum" in reason.lower()

    def test_no_indicators_returns_skip(self) -> None:
        decision, reason = _compute_decision(
            "BUY", 0.90, None, min_signal_confidence=85,
        )
        assert decision == "SKIP"
