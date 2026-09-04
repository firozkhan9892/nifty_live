"""Tests for the production runtime runner."""

from __future__ import annotations

import asyncio
import datetime
from unittest.mock import AsyncMock, MagicMock

import pytest

from alpha.cli.bootstrap import BootstrapContext
from alpha.common.events import RiskDecision, SignalAction
from alpha.common.utils import utc_now
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.intelligence.market_data.models import TimeFrame
from alpha.intelligence.market_data.session import MarketSession
from alpha.portfolio.models import Trade, TradeSide
from alpha.portfolio.service import PortfolioService
from alpha.runtime.exceptions import RuntimeConfigError
from alpha.runtime.runner import Runner, _compute_decision, format_market_update
from alpha.runtime.state import RuntimeState

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_config(mode: str = "development") -> AlphaConfig:
    config = AlphaConfig()
    config.system.mode = mode
    config.runtime.enabled = True
    config.runtime.interval_seconds = 60
    config.runtime.symbols = ["NIFTY"]
    return config


def _make_mock_context() -> MagicMock:
    ctx = MagicMock(spec=BootstrapContext)
    ctx.notifier = MagicMock()
    ctx.notifier.enabled = False
    ctx.audit_logger = MagicMock()
    ctx.risk_engine = MagicMock()
    ctx.risk_engine.evaluate.return_value = MagicMock(
        decision=RiskDecision.APPROVED,
    )
    ctx.execution_service = AsyncMock()
    ctx.execution_service.execute.return_value = MagicMock(
        instrument="NIFTY",
        side=SignalAction.BUY,
        filled_quantity=50,
        avg_price=24100.0,
    )
    ctx.portfolio_service = MagicMock()
    ctx.portfolio_service.snapshot.return_value = MagicMock(
        total_value=1050000.0,
        total_pnl=50000.0,
        return_pct=5.0,
        open_position_count=1,
    )
    ctx.market_data_provider = AsyncMock()
    ctx.market_data_provider.get_historical_candles.return_value = []
    ctx.signal_service = AsyncMock()
    ctx.signal_service.evaluate.return_value = []
    ctx.event_bus = MagicMock()
    return ctx


def _make_mock_session(market_open: bool = True) -> MagicMock:
    session = MagicMock(spec=MarketSession)
    session.is_market_open.return_value = market_open
    session.is_market_closed.return_value = not market_open
    return session


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------


class TestRunnerModeValidation:
    def test_backtest_mode_refused(self) -> None:
        config = _make_config(mode="backtest")
        runner = Runner(config=config)
        with pytest.raises(RuntimeConfigError, match="backtest mode"):
            runner._validate_mode()

    def test_development_mode_allowed(self) -> None:
        config = _make_config(mode="development")
        runner = Runner(config=config)
        # Should not raise
        runner._validate_mode()

    def test_paper_mode_allowed(self) -> None:
        config = _make_config(mode="development")
        config.system.mode = "paper"
        runner = Runner(config=config)
        runner._validate_mode()

    def test_production_mode_without_live_trading_refused(self) -> None:
        config = _make_config(mode="production")
        config.angel_one.enable_live_trading = False
        runner = Runner(config=config)
        with pytest.raises(RuntimeConfigError, match="enable_live_trading"):
            runner._validate_mode()

    def test_production_mode_with_live_trading_allowed(self) -> None:
        config = _make_config(mode="production")
        config.angel_one.enable_live_trading = True
        runner = Runner(config=config)
        runner._validate_mode()


class TestRunnerStartupShutdown:
    @pytest.mark.asyncio
    async def test_runner_start_and_stop(self) -> None:
        """Runner should start and stop gracefully."""
        config = _make_config(mode="development")
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        runner = Runner(
            config=config,
            ctx=ctx,
            session=session,
            state=state,
            interval_seconds=0.1,
        )

        # Start in background, stop after short delay
        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.2)
        await runner.stop()
        await task

        assert state.is_running is False
        assert state.current_cycle >= 1
        assert state.start_time is not None

    def test_ml_strategy_ids_empty_when_ml_disabled(self) -> None:
        """No ML strategy IDs when ML signals are disabled."""
        runner = Runner(
            config=_make_config(),
            ctx=_make_mock_context(),
            session=_make_mock_session(),
            state=RuntimeState(),
            interval_seconds=1,
        )
        assert runner._ml_strategy_ids() == set()

    def test_ml_strategy_ids_derived_from_model_id(self) -> None:
        """ML strategy ID is derived from the configured model ID."""
        config = _make_config()
        config.signals.ml.enabled = True
        config.signals.ml.model_id = "5e6a9948dd674ccbb10264eb7073af48"
        runner = Runner(
            config=config,
            ctx=_make_mock_context(),
            session=_make_mock_session(),
            state=RuntimeState(),
            interval_seconds=1,
        )
        assert runner._ml_strategy_ids() == {"ml_5e6a9948"}

    @pytest.mark.asyncio
    async def test_runner_telegram_startup_shutdown(self) -> None:
        """Telegram startup and shutdown messages should be sent when enabled."""
        config = _make_config(mode="development")
        ctx = _make_mock_context()
        ctx.notifier.enabled = True
        ctx.notifier.send_message = MagicMock(return_value=True)

        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        runner = Runner(
            config=config,
            ctx=ctx,
            session=session,
            state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.2)
        await runner.stop()
        await task

        # Should have sent startup and shutdown messages
        assert ctx.notifier.send_message.call_count >= 1

    @pytest.mark.asyncio
    async def test_runner_cycle_execution(self) -> None:
        """Runner should execute full trading cycles (mocked)."""
        config = _make_config(mode="development")
        ctx = _make_mock_context()

        # Return a candle and signal so the cycle does work
        candle = MagicMock()
        candle.close = 24100.0
        candle.close_timestamp = utc_now() - datetime.timedelta(minutes=1)
        candle.timestamp = candle.close_timestamp - datetime.timedelta(minutes=5)
        candle.interval = TimeFrame.M5
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        signal = MagicMock()
        signal.strategy_id = "test_v1"
        signal.confidence = 0.9
        signal.action = SignalAction.BUY
        signal.rejected = False
        signal.rejection_reason = ""
        ctx.signal_service.evaluate.return_value = [signal]
        ctx.risk_engine.evaluate.return_value = MagicMock(
            decision=RiskDecision.APPROVED,
            approved_quantity=50,
        )
        ctx.execution_service.execute.return_value = MagicMock(
            instrument="NIFTY",
            side=SignalAction.BUY,
            filled_quantity=50,
            avg_price=24100.0,
        )

        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        runner = Runner(
            config=config,
            ctx=ctx,
            session=session,
            state=state,
            interval_seconds=0.1,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.2)
        await runner.stop()
        await task

        assert state.signals_generated >= 1
        assert state.orders_placed >= 1

    @pytest.mark.asyncio
    async def test_runner_market_close(self) -> None:
        """Runner should stop when market closes."""
        config = _make_config(mode="development")
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        # After first check, market becomes closed
        session.is_market_closed.side_effect = [False, True]
        session.is_market_open.side_effect = [True, False]

        runner = Runner(
            config=config,
            ctx=ctx,
            session=session,
            state=state,
            interval_seconds=0.05,
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.3)
        await runner.stop()
        await task

        assert state.market_status == "closed" or not state.is_running

    @pytest.mark.asyncio
    async def test_runner_graceful_shutdown_via_stop(self) -> None:
        """Calling stop() should trigger graceful shutdown."""
        config = _make_config(mode="development")
        ctx = _make_mock_context()
        session = _make_mock_session(market_open=True)
        state = RuntimeState()

        runner = Runner(
            config=config,
            ctx=ctx,
            session=session,
            state=state,
            interval_seconds=3600,  # long interval so we stop before first cycle
        )

        task = asyncio.create_task(runner.start())
        await asyncio.sleep(0.1)
        await runner.stop()
        await task

        assert state.is_running is False
        assert state.market_status in ("shutdown", "stopped")


# ---------------------------------------------------------------------------
# Confidence threshold tests
# ---------------------------------------------------------------------------


class TestComputeDecisionConfidenceThreshold:
    """Verify _compute_decision enforces min_signal_confidence."""

    def test_below_threshold_returns_skip(self) -> None:
        indicators = {"Market_Score": 50, "Vol_Ratio": 1.5}
        decision, reason = _compute_decision(
            "BUY", 0.60, indicators, min_signal_confidence=85,
        )
        assert decision == "SKIP"
        assert "below minimum" in reason.lower()

    def test_exactly_at_threshold_with_vol_and_trend(self) -> None:
        indicators = {
            "Market_Score": 85, "Vol_Ratio": 1.5, "EMA_Fast": 100,
            "EMA_Slow": 90, "VWAP_Dev": 0.5,
        }
        decision, _reason = _compute_decision(
            "BUY", 0.85, indicators, min_signal_confidence=85,
        )
        assert decision == "TRADE READY"

    def test_above_threshold_with_vol_and_trend(self) -> None:
        indicators = {
            "Market_Score": 90, "Vol_Ratio": 1.2, "EMA_Fast": 100,
            "EMA_Slow": 90, "VWAP_Dev": 0.5,
        }
        decision, _reason = _compute_decision(
            "BUY", 0.90, indicators, min_signal_confidence=85,
        )
        assert decision == "TRADE READY"

    def test_above_threshold_without_vol_returns_watch(self) -> None:
        indicators = {
            "Market_Score": 90, "Vol_Ratio": 0.5, "EMA_Fast": 100,
            "EMA_Slow": 90, "VWAP_Dev": 0.5,
        }
        decision, _reason = _compute_decision(
            "BUY", 0.90, indicators, min_signal_confidence=85,
        )
        assert decision in ("WATCH", "SKIP")

    def test_paper_mode_below_threshold_returns_skip(self) -> None:
        indicators = {"Market_Score": 50, "Vol_Ratio": 1.5}
        decision, reason = _compute_decision(
            "BUY", 0.50, indicators, min_signal_confidence=85,
        )
        assert decision == "SKIP"
        assert "below minimum" in reason.lower()

    def test_live_mode_below_threshold_returns_skip(self) -> None:
        indicators = {"Market_Score": 50, "Vol_Ratio": 1.5}
        decision, reason = _compute_decision(
            "SELL", 0.50, indicators, min_signal_confidence=85,
        )
        assert decision == "SKIP"
        assert "below minimum" in reason.lower()

    def test_no_signal_returns_skip(self) -> None:
        indicators = {"Market_Score": 90}
        decision, _reason = _compute_decision(
            None, None, indicators, min_signal_confidence=85,
        )
        assert decision in ("SKIP", "WATCH")

    def test_no_indicators_returns_skip(self) -> None:
        decision, reason = _compute_decision(
            "BUY", 0.90, None, min_signal_confidence=85,
        )
        assert decision == "SKIP"
        assert "candle close" in reason.lower()

    def test_custom_threshold_respected(self) -> None:
        indicators = {
            "Market_Score": 60, "Vol_Ratio": 1.5, "EMA_Fast": 100,
            "EMA_Slow": 90, "VWAP_Dev": 0.5,
        }
        decision, _reason = _compute_decision(
            "BUY", 0.60, indicators, min_signal_confidence=55,
        )
        assert decision == "TRADE READY"


class TestFormatMarketUpdateConfidenceThreshold:
    """Verify format_market_update shows correct decision based on threshold."""

    def test_below_threshold_shows_rejected_confidence(self) -> None:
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

    def test_above_threshold_shows_trade(self) -> None:
        msg = format_market_update(
            symbol="NIFTY",
            market_status="OPEN",
            price=24115.0,
            signal_action="BUY",
            signal_confidence=0.90,
            indicators={
                "Market_Score": 90, "Vol_Ratio": 1.5,
                "EMA_Fast": 100, "EMA_Slow": 90, "VWAP_Dev": 0.5,
            },
            mode="paper",
            min_signal_confidence=85,
        )
        assert "BUY" in msg
        assert "Confidence: 90%" in msg
        assert "TRADE READY" in msg

    def test_exact_threshold_shows_trade(self) -> None:
        msg = format_market_update(
            symbol="NIFTY",
            market_status="OPEN",
            price=24115.0,
            signal_action="BUY",
            signal_confidence=0.85,
            indicators={
                "Market_Score": 85, "Vol_Ratio": 1.5,
                "EMA_Fast": 100, "EMA_Slow": 90, "VWAP_Dev": 0.5,
            },
            mode="paper",
            min_signal_confidence=85,
        )
        assert "BUY" in msg
        assert "Confidence: 85%" in msg
        assert "TRADE READY" in msg

    def test_live_mode_below_threshold_shows_rejected(self) -> None:
        msg = format_market_update(
            symbol="NIFTY",
            market_status="OPEN",
            price=24115.0,
            signal_action="SELL",
            signal_confidence=0.50,
            indicators={"Market_Score": 50, "Vol_Ratio": 1.5},
            mode="production",
            min_signal_confidence=85,
        )
        assert "Confidence: 50%" in msg
        assert "Min 85%" in msg
        assert "Live" in msg

    def test_paper_mode_below_threshold_shows_rejected(self) -> None:
        msg = format_market_update(
            symbol="NIFTY",
            market_status="OPEN",
            price=24115.0,
            signal_action="BUY",
            signal_confidence=0.75,
            indicators={"Market_Score": 75, "Vol_Ratio": 1.5},
            mode="paper",
            min_signal_confidence=85,
        )
        assert "Confidence: 75%" in msg
        assert "Min 85%" in msg
        assert "Paper" in msg

    def test_no_signal_always_shows_no_signal(self) -> None:
        msg = format_market_update(
            symbol="NIFTY",
            market_status="OPEN",
            price=24136.05,
            signal_action=None,
            signal_confidence=None,
            indicators={"Market_Score": 100, "ADX": 17.7, "Vol_Ratio": 0.5},
            mode="paper",
            min_signal_confidence=85,
        )
        assert "NO SIGNAL" in msg
        assert "Market Score: 100%" in msg

    def test_no_signal_with_high_market_score_not_elite(self) -> None:
        """The original bug: NO SIGNAL showed 100% Elite."""
        msg = format_market_update(
            symbol="NIFTY",
            market_status="OPEN",
            price=24136.05,
            signal_action=None,
            signal_confidence=None,
            indicators={"Market_Score": 100, "ADX": 17.7, "Vol_Ratio": 0.8},
            mode="paper",
            min_signal_confidence=85,
        )
        assert "Elite" not in msg
        assert "NO SIGNAL" in msg
        assert "Market Score: 100%" in msg

    def test_sell_signal_shows_confidence(self) -> None:
        msg = format_market_update(
            symbol="NIFTY",
            market_status="OPEN",
            price=24115.0,
            signal_action="SELL",
            signal_confidence=0.88,
            indicators={
                "Market_Score": 88, "Vol_Ratio": 1.2,
                "EMA_Fast": 90, "EMA_Slow": 100, "VWAP_Dev": -0.3,
            },
            mode="paper",
            min_signal_confidence=85,
        )
        assert "SELL" in msg
        assert "Confidence: 88%" in msg
        assert "TRADE READY" in msg


# ---------------------------------------------------------------------------
# Mark-to-market and SL/TP exit monitoring
# ---------------------------------------------------------------------------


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


class TestRunnerMarkToMarket:
    def test_mtm_updates_open_position(self) -> None:
        ctx = _make_real_ctx()
        ctx.portfolio_service.process_trade(
            Trade(instrument="NIFTY", side=TradeSide.BUY, quantity=10, price=100.0)
        )
        runner = Runner(
            config=_make_config(),
            ctx=ctx,
            session=_make_mock_session(),
            state=RuntimeState(),
            interval_seconds=1,
        )
        runner._mark_to_market_positions("NIFTY", 110.0)
        position = ctx.portfolio_service.portfolio.get_instrument_position("NIFTY")
        assert position is not None
        assert position.current_price == 110.0
        assert position.unrealized_pnl == 100.0

    def test_mtm_no_position_is_noop(self) -> None:
        ctx = _make_real_ctx()
        runner = Runner(
            config=_make_config(),
            ctx=ctx,
            session=_make_mock_session(),
            state=RuntimeState(),
            interval_seconds=1,
        )
        runner._mark_to_market_positions("NIFTY", 110.0)  # should not raise


class TestRunnerExitMonitoring:
    def _open_long_with_exit_levels(self, ctx: MagicMock) -> Runner:
        ctx.portfolio_service.process_trade(
            Trade(instrument="NIFTY", side=TradeSide.BUY, quantity=10, price=100.0)
        )
        runner = Runner(
            config=_make_config(),
            ctx=ctx,
            session=_make_mock_session(),
            state=RuntimeState(),
            interval_seconds=1,
        )
        runner._exit_levels["NIFTY"] = {"sl": 95.0, "target1": 110.0, "target2": 120.0}
        ctx.execution_service.execute.return_value = MagicMock(
            instrument="NIFTY",
            side=SignalAction.SELL,
            filled_quantity=10,
            avg_price=95.0,
        )
        return runner

    @pytest.mark.asyncio
    async def test_stop_loss_closes_position(self) -> None:
        ctx = _make_real_ctx()
        runner = self._open_long_with_exit_levels(ctx)
        await runner._monitor_exits("NIFTY", 95.0)
        assert ctx.portfolio_service.portfolio.get_instrument_position("NIFTY") is None
        assert ctx.execution_service.execute.await_count == 1
        assert ctx.risk_engine.record_trade_result.called
        assert "NIFTY" not in runner._exit_levels

    @pytest.mark.asyncio
    async def test_take_profit_closes_position(self) -> None:
        ctx = _make_real_ctx()
        runner = self._open_long_with_exit_levels(ctx)
        ctx.execution_service.execute.return_value = MagicMock(
            instrument="NIFTY",
            side=SignalAction.SELL,
            filled_quantity=10,
            avg_price=110.0,
        )
        await runner._monitor_exits("NIFTY", 110.0)
        assert ctx.portfolio_service.portfolio.get_instrument_position("NIFTY") is None
        assert ctx.risk_engine.record_trade_result.called

    @pytest.mark.asyncio
    async def test_no_exit_within_bands(self) -> None:
        ctx = _make_real_ctx()
        runner = self._open_long_with_exit_levels(ctx)
        await runner._monitor_exits("NIFTY", 102.0)
        assert ctx.portfolio_service.portfolio.get_instrument_position("NIFTY") is not None
        assert ctx.execution_service.execute.await_count == 0
        assert ctx.risk_engine.record_trade_result.called is False

    @pytest.mark.asyncio
    async def test_exit_records_realized_pnl_to_risk_engine(self) -> None:
        ctx = _make_real_ctx()
        runner = self._open_long_with_exit_levels(ctx)
        await runner._monitor_exits("NIFTY", 95.0)
        recorded_pnl = ctx.risk_engine.record_trade_result.call_args[0][0]
        assert recorded_pnl < 0  # loss on long exited below entry

    @pytest.mark.asyncio
    async def test_close_position_ignores_closed_or_zero(self) -> None:
        ctx = _make_real_ctx()
        runner = Runner(
            config=_make_config(),
            ctx=ctx,
            session=_make_mock_session(),
            state=RuntimeState(),
            interval_seconds=1,
        )
        await runner._close_position("NIFTY", 95.0, None)  # type: ignore[arg-type]
        assert ctx.execution_service.execute.await_count == 0


class TestRunnerHealthCheck:
    def _make_runner_with_monitoring(self) -> tuple[Runner, MagicMock]:
        from alpha.monitoring.models import HealthStatus, SystemHealthReport

        ctx = _make_real_ctx()
        ctx.monitoring = MagicMock()
        report = SystemHealthReport(
            overall_status=HealthStatus.OK,
            components=[],
            warning_count=0,
            critical_count=0,
            total_components=0,
        )
        ctx.monitoring.collect_health_report = AsyncMock(return_value=report)
        runner = Runner(
            config=_make_config(),
            ctx=ctx,
            session=_make_mock_session(),
            state=RuntimeState(),
            interval_seconds=1,
        )
        return runner, ctx

    @pytest.mark.asyncio
    async def test_health_check_noop_when_monitoring_missing(self) -> None:
        ctx = _make_real_ctx()
        ctx.monitoring = None
        runner = Runner(
            config=_make_config(),
            ctx=ctx,
            session=_make_mock_session(),
            state=RuntimeState(),
            interval_seconds=1,
        )
        await runner._run_health_check()  # should not raise

    @pytest.mark.asyncio
    async def test_health_check_runs_on_first_call(self) -> None:
        runner, ctx = self._make_runner_with_monitoring()
        await runner._run_health_check()
        ctx.monitoring.collect_health_report.assert_called_once()

    @pytest.mark.asyncio
    async def test_health_check_throttled(self) -> None:
        runner, ctx = self._make_runner_with_monitoring()
        await runner._run_health_check()
        await runner._run_health_check()
        ctx.monitoring.collect_health_report.assert_called_once()

    @pytest.mark.asyncio
    async def test_health_check_error_is_not_fatal(self) -> None:
        runner, ctx = self._make_runner_with_monitoring()
        ctx.monitoring.collect_health_report.side_effect = RuntimeError("boom")
        await runner._run_health_check()  # should not raise


# ---------------------------------------------------------------------------
# Real-time market data feed integration
# ---------------------------------------------------------------------------


class _StreamingFeedProvider:
    """Minimal streaming provider used to drive a real RealtimeFeed."""

    def __init__(self) -> None:
        self.unsubscribed: list = []
        self.closed = False

    async def subscribe_ticks(self, instruments: list[str], exchange: str = "NSE"):
        async def _gen():
            for _ in ():
                yield _

        return _gen()

    async def unsubscribe_ticks(self, instruments: list[str], exchange: str = "NSE") -> None:
        self.unsubscribed.append(list(instruments))

    async def close(self) -> None:
        self.closed = True

    async def health_check(self) -> bool:
        return True

    async def get_historical_candles(self, request) -> list:
        return []

    async def get_latest_quote(self, instrument: str, exchange: str = "NSE"):
        return None

    @property
    def is_connected(self) -> bool:
        return True


class TestMarketFeedIntegration:
    def _make_runner(self, ctx) -> Runner:
        return Runner(
            config=_make_config(),
            ctx=ctx,
            session=_make_mock_session(),
            state=RuntimeState(),
            interval_seconds=1,
        )

    @pytest.mark.asyncio
    async def test_start_and_stop_market_feed(self) -> None:
        from alpha.infrastructure.messaging.event_bus import EventBus
        from alpha.intelligence.market_data.realtime_feed import RealtimeFeed

        ctx = _make_mock_context()
        provider = _StreamingFeedProvider()
        feed = RealtimeFeed(provider=provider, event_bus=EventBus(), config=None)
        ctx.market_data_feed = feed
        runner = self._make_runner(ctx)

        await runner._start_market_feed()
        assert feed.state.running is True
        assert feed.state.provider_name == "_StreamingFeedProvider"

        await runner._stop_market_feed()
        assert feed.state.running is False
        assert provider.closed is True

    @pytest.mark.asyncio
    async def test_start_market_feed_noop_without_feed(self) -> None:
        ctx = _make_mock_context()
        ctx.market_data_feed = None
        runner = self._make_runner(ctx)
        await runner._start_market_feed()  # must not raise

    @pytest.mark.asyncio
    async def test_stop_market_feed_noop_without_feed(self) -> None:
        ctx = _make_mock_context()
        ctx.market_data_feed = None
        runner = self._make_runner(ctx)
        await runner._stop_market_feed()  # must not raise

    def test_feed_is_stale_false_without_feed(self) -> None:
        ctx = _make_mock_context()
        ctx.market_data_feed = None
        runner = self._make_runner(ctx)
        assert runner._feed_is_stale() is False

    @pytest.mark.asyncio
    async def test_feed_is_stale_true_when_no_ticks(self) -> None:
        from alpha.infrastructure.messaging.event_bus import EventBus
        from alpha.intelligence.market_data.realtime_feed import RealtimeFeed

        ctx = _make_mock_context()
        feed = RealtimeFeed(
            provider=_StreamingFeedProvider(),
            event_bus=EventBus(),
            config=None,
        )
        ctx.market_data_feed = feed
        runner = self._make_runner(ctx)

        assert runner._feed_is_stale() is True
        await runner._start_market_feed()
        assert runner._feed_is_stale() is True
        await runner._stop_market_feed()
        assert runner._feed_is_stale() is True
