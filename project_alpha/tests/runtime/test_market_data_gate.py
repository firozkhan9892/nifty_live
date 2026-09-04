"""P0-7 tests: market-data gate fails closed before strategy evaluation.

Every scenario asserts the runner's fail-closed behaviour: no signal
evaluation, no risk evaluation, no execution service calls, and a
market-data block is audited.
"""

from __future__ import annotations

import datetime
import math
from unittest.mock import AsyncMock, MagicMock

import pytest

from alpha.cli.bootstrap import BootstrapContext
from alpha.common.events import RiskDecision, SignalAction
from alpha.common.utils import utc_now
from alpha.infrastructure.config.models import AlphaConfig
from alpha.intelligence.market_data.models import Candle, TimeFrame
from alpha.intelligence.market_data.realtime_feed import RealtimeFeed
from alpha.intelligence.market_data.session import MarketSession
from alpha.runtime.market_data_gate import MarketDataGate, candle_close_time
from alpha.runtime.runner import Runner
from alpha.runtime.state import RuntimeState

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_config() -> AlphaConfig:
    config = AlphaConfig()
    config.system.mode = "paper"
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
    ctx.risk_engine.evaluate.return_value = MagicMock(decision=RiskDecision.APPROVED)
    ctx.execution_service = AsyncMock()
    ctx.execution_service.execute.return_value = MagicMock(
        instrument="NIFTY",
        side=SignalAction.BUY,
        filled_quantity=50,
        avg_price=24100.0,
        status="FILLED",
    )
    ctx.portfolio_service = MagicMock()
    ctx.market_data_provider = AsyncMock()
    ctx.signal_service = AsyncMock()
    ctx.signal_service.evaluate.return_value = []
    ctx.event_bus = MagicMock()
    return ctx


def _make_mock_session(market_open: bool = True) -> MagicMock:
    session = MagicMock(spec=MarketSession)
    session.is_market_open.return_value = market_open
    session.is_market_closed.return_value = not market_open
    return session


def _fresh_candle(
    *,
    close: float = 24100.0,
    age_seconds: float = 60.0,
    now: datetime.datetime | None = None,
    interval: TimeFrame = TimeFrame.M5,
) -> Candle:
    """A real, fresh candle that passes the P0-7 gate."""
    now = now or utc_now()
    close_ts = now - datetime.timedelta(seconds=age_seconds)
    open_ts = close_ts - datetime.timedelta(seconds=age_seconds)
    return Candle(
        instrument="NIFTY",
        interval=interval,
        open=24100.0,
        high=24110.0,
        low=24090.0,
        close=close,
        volume=1000,
        timestamp=open_ts,
        close_timestamp=close_ts,
    )


def _stale_candle(
    *,
    close: float = 24100.0,
    now: datetime.datetime | None = None,
) -> Candle:
    return _fresh_candle(close=close, age_seconds=3600.0, now=now)


class _FakeFeed(RealtimeFeed):
    """A controllable RealtimeFeed subclass (passes isinstance checks)."""

    def __init__(
        self,
        *,
        is_stale_result: bool = False,
        provider_health: str = "ok",
    ) -> None:
        self._is_stale_result = is_stale_result
        self._provider_health = provider_health

    def is_stale(self) -> bool:
        return self._is_stale_result

    @property
    def state(self) -> MagicMock:
        s = MagicMock()
        s.provider_health = self._provider_health
        return s


# ---------------------------------------------------------------------------
# MarketDataGate unit tests
# ---------------------------------------------------------------------------


class TestMarketDataGate:
    def _gate(self) -> MarketDataGate:
        return MarketDataGate(_make_config())

    def _now(self) -> datetime.datetime:
        return utc_now()

    def test_fresh_candle_allowed(self) -> None:
        result = self._gate().evaluate(
            [_fresh_candle(now=self._now())], now=self._now()
        )
        assert result.allowed is True
        assert result.blocked is False

    def test_empty_candles_blocked(self) -> None:
        result = self._gate().evaluate([], now=self._now())
        assert result.allowed is False
        assert "no candles fetched" in result.reason

    def test_missing_candle_blocked(self) -> None:
        result = self._gate().evaluate([None], now=self._now())
        assert result.blocked is True
        assert "latest candle is missing" in result.reason

    def test_stale_candle_blocked(self) -> None:
        result = self._gate().evaluate(
            [_stale_candle(now=self._now())], now=self._now()
        )
        assert result.blocked is True
        assert "stale candle" in result.reason

    def test_non_finite_close_blocked(self) -> None:
        candle = _fresh_candle(now=self._now())
        candle.close = math.nan
        result = self._gate().evaluate([candle], now=self._now())
        assert result.blocked is True
        assert "not a finite number" in result.reason

    def test_non_positive_close_blocked(self) -> None:
        candle = _fresh_candle(now=self._now(), close=0.0)
        result = self._gate().evaluate([candle], now=self._now())
        assert result.blocked is True
        assert "not positive" in result.reason

    def test_missing_timestamp_blocked(self) -> None:
        candle = MagicMock()
        candle.close = 24100.0
        candle.timestamp = None
        candle.close_timestamp = None
        candle.interval = TimeFrame.M5
        result = self._gate().evaluate([candle], now=self._now())
        assert result.blocked is True
        assert "missing candle timestamp" in result.reason

    def test_stale_feed_blocks_even_with_fresh_candles(self) -> None:
        feed = _FakeFeed(is_stale_result=True)
        result = self._gate().evaluate(
            [_fresh_candle(now=self._now())], feed=feed, now=self._now()
        )
        assert result.blocked is True
        assert "stale/disconnected" in result.reason

    def test_disconnected_provider_blocks(self) -> None:
        feed = _FakeFeed(is_stale_result=False, provider_health="down")
        result = self._gate().evaluate(
            [_fresh_candle(now=self._now())], feed=feed, now=self._now()
        )
        assert result.blocked is True
        assert "disconnected" in result.reason

    def test_feed_check_exception_blocks(self) -> None:
        feed = MagicMock()
        feed.is_stale.side_effect = RuntimeError("boom")
        result = self._gate().evaluate(
            [_fresh_candle(now=self._now())], feed=feed, now=self._now()
        )
        assert result.blocked is True
        assert "state unknown" in result.reason

    def test_feed_ok_and_fresh_allowed(self) -> None:
        feed = _FakeFeed(is_stale_result=False, provider_health="ok")
        result = self._gate().evaluate(
            [_fresh_candle(now=self._now())], feed=feed, now=self._now()
        )
        assert result.allowed is True

    def test_recovery_stale_then_fresh(self) -> None:
        gate = self._gate()
        now = self._now()
        stale_result = gate.evaluate([_stale_candle(now=now)], now=now)
        assert stale_result.blocked is True
        fresh_result = gate.evaluate([_fresh_candle(now=now)], now=now)
        assert fresh_result.allowed is True

    def test_candle_close_time_prefers_close_timestamp(self) -> None:
        now = self._now()
        candle = _fresh_candle(now=now, age_seconds=60.0)
        assert candle_close_time(candle) == candle.close_timestamp

    def test_candle_close_time_naive_timestamp_is_utc(self) -> None:
        naive = datetime.datetime(2026, 8, 15, 10, 0, 0)
        candle = Candle(
            instrument="NIFTY",
            interval=TimeFrame.M5,
            open=24100.0,
            high=24110.0,
            low=24090.0,
            close=24100.0,
            volume=1000,
            timestamp=naive,
        )
        close_time = candle_close_time(candle)
        assert close_time is not None
        assert close_time.tzinfo is not None
        assert close_time == datetime.datetime(2026, 8, 15, 10, 5, 0, tzinfo=datetime.timezone.utc)


# ---------------------------------------------------------------------------
# Runner integration: fail-closed before strategy evaluation
# ---------------------------------------------------------------------------


class TestRunnerMarketDataSafety:
    def _make_runner(
        self, ctx: MagicMock, state: RuntimeState
    ) -> Runner:
        return Runner(
            config=_make_config(),
            ctx=ctx,
            session=_make_mock_session(market_open=True),
            state=state,
            interval_seconds=1,
        )

    @pytest.mark.asyncio
    async def test_stale_feed_blocks_whole_cycle(self) -> None:
        ctx = _make_mock_context()
        ctx.market_data_feed = _FakeFeed(is_stale_result=True)
        state = RuntimeState()
        runner = self._make_runner(ctx, state)

        await runner._execute_cycle()

        assert state.market_data_blocks == 1
        ctx.signal_service.evaluate.assert_not_awaited()
        ctx.risk_engine.evaluate.assert_not_called()
        ctx.execution_service.execute.assert_not_awaited()
        ctx.audit_logger.record.assert_called()
        assert (
            ctx.audit_logger.record.call_args.kwargs["event_type"]
            == "market_data_blocked"
        )

    @pytest.mark.asyncio
    async def test_missing_candles_block_cycle(self) -> None:
        ctx = _make_mock_context()
        ctx.market_data_feed = _FakeFeed(is_stale_result=False)
        ctx.market_data_provider.get_historical_candles.return_value = []
        state = RuntimeState()
        runner = self._make_runner(ctx, state)

        await runner._execute_cycle()

        assert state.market_data_blocks == 1
        ctx.signal_service.evaluate.assert_not_awaited()
        ctx.execution_service.execute.assert_not_awaited()
        assert (
            ctx.audit_logger.record.call_args.kwargs["event_type"]
            == "market_data_blocked"
        )

    @pytest.mark.asyncio
    async def test_stale_candle_blocks_cycle(self) -> None:
        ctx = _make_mock_context()
        ctx.market_data_feed = _FakeFeed(is_stale_result=False)
        ctx.market_data_provider.get_historical_candles.return_value = [
            _stale_candle(now=utc_now())
        ]
        state = RuntimeState()
        runner = self._make_runner(ctx, state)

        await runner._execute_cycle()

        assert state.market_data_blocks == 1
        ctx.signal_service.evaluate.assert_not_awaited()
        ctx.execution_service.execute.assert_not_awaited()
        assert "stale candle" in ctx.audit_logger.record.call_args.kwargs["reason"]

    @pytest.mark.asyncio
    async def test_invalid_candle_blocks_cycle(self) -> None:
        ctx = _make_mock_context()
        ctx.market_data_feed = _FakeFeed(is_stale_result=False)
        ctx.market_data_provider.get_historical_candles.return_value = [
            _fresh_candle(now=utc_now(), close=0.0)
        ]
        state = RuntimeState()
        runner = self._make_runner(ctx, state)

        await runner._execute_cycle()

        assert state.market_data_blocks == 1
        ctx.signal_service.evaluate.assert_not_awaited()
        ctx.execution_service.execute.assert_not_awaited()
        assert "not positive" in ctx.audit_logger.record.call_args.kwargs["reason"]

    @pytest.mark.asyncio
    async def test_disconnected_provider_blocks_cycle(self) -> None:
        ctx = _make_mock_context()
        ctx.market_data_feed = _FakeFeed(
            is_stale_result=False, provider_health="down"
        )
        ctx.market_data_provider.get_historical_candles.return_value = [
            _fresh_candle(now=utc_now())
        ]
        state = RuntimeState()
        runner = self._make_runner(ctx, state)

        await runner._execute_cycle()

        assert state.market_data_blocks == 1
        ctx.signal_service.evaluate.assert_not_awaited()
        ctx.execution_service.execute.assert_not_awaited()
        assert "disconnected" in ctx.audit_logger.record.call_args.kwargs["reason"]

    @pytest.mark.asyncio
    async def test_fresh_data_still_executes_in_paper_mode(self) -> None:
        ctx = _make_mock_context()
        ctx.market_data_feed = _FakeFeed(is_stale_result=False)
        candle = _fresh_candle(now=utc_now())
        ctx.market_data_provider.get_historical_candles.return_value = [candle]

        signal = MagicMock()
        signal.strategy_id = "test_v1"
        signal.confidence = 0.9
        signal.action = SignalAction.BUY
        signal.rejected = False
        signal.rejection_reason = ""
        signal.metadata = {}
        ctx.signal_service.evaluate.return_value = [signal]

        state = RuntimeState()
        runner = self._make_runner(ctx, state)

        await runner._execute_cycle()

        assert state.market_data_blocks == 0
        ctx.signal_service.evaluate.assert_awaited()
        ctx.execution_service.execute.assert_awaited()
        ctx.audit_logger.record.assert_not_called()

    @pytest.mark.asyncio
    async def test_recovery_stale_feed_then_fresh(self) -> None:
        ctx = _make_mock_context()
        feed = _FakeFeed(is_stale_result=True)
        ctx.market_data_feed = feed

        signal = MagicMock()
        signal.strategy_id = "test_v1"
        signal.confidence = 0.9
        signal.action = SignalAction.BUY
        signal.rejected = False
        signal.rejection_reason = ""
        signal.metadata = {}
        ctx.signal_service.evaluate.return_value = [signal]
        ctx.market_data_provider.get_historical_candles.return_value = [
            _fresh_candle(now=utc_now())
        ]

        state = RuntimeState()
        runner = self._make_runner(ctx, state)

        await runner._execute_cycle()
        assert state.market_data_blocks == 1
        ctx.execution_service.execute.assert_not_awaited()

        feed._is_stale_result = False
        await runner._execute_cycle()
        assert state.market_data_blocks == 1
        ctx.execution_service.execute.assert_awaited()

    @pytest.mark.asyncio
    async def test_zero_broker_submits_on_all_stale_paths(self) -> None:
        """No stale/invalid path may ever reach the execution service."""
        nan_candle = _fresh_candle(now=utc_now())
        nan_candle.close = math.nan
        scenarios: list[tuple[MagicMock, object]] = [
            (_make_mock_context(), []),
            (_make_mock_context(), [_stale_candle(now=utc_now())]),
            (_make_mock_context(), [_fresh_candle(now=utc_now(), close=0.0)]),
            (_make_mock_context(), [nan_candle]),
        ]
        for ctx, candles in scenarios:
            ctx.market_data_feed = _FakeFeed(is_stale_result=False)
            ctx.market_data_provider.get_historical_candles.return_value = candles
            state = RuntimeState()
            runner = self._make_runner(ctx, state)

            await runner._execute_cycle()

            assert state.market_data_blocks == 1
            ctx.execution_service.execute.assert_not_awaited()
            assert (
                ctx.audit_logger.record.call_args.kwargs["event_type"]
                == "market_data_blocked"
            )

        # Whole-cycle stale feed also must not reach the broker.
        ctx = _make_mock_context()
        ctx.market_data_feed = _FakeFeed(is_stale_result=True)
        state = RuntimeState()
        runner = self._make_runner(ctx, state)
        await runner._execute_cycle()
        assert state.market_data_blocks == 1
        ctx.execution_service.execute.assert_not_awaited()
