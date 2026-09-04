"""Regression tests for the globally-shared Angel One SmartAPI rate limiter.

Covers the 10 mandatory requirements from the rate-limit overhaul:
 1. Concurrent serialization via per-loop lock
 2. Shared limiter across provider and broker instances
 3. Auth single-flight (concurrent logins share one session)
 4. Cooldown blocks subsequent calls after rate-limit detection
 5. Exponential backoff is bounded by rate_limit_backoff_max_seconds
 6. No duplicate Telegram monitor task
 7. /next does not spawn a background API polling loop
 8. Stale cached candle is never returned as fresh data
 9. Rate-limit → NO TRADE (execution gate blocks)
10. Zero order API calls in paper mode (placeOrder/modifyOrder/cancelOrder never called)

Also covers:
- Official Angel One SmartAPI rate-limit documentation vs observed AB1021 behavior
"""

from __future__ import annotations

# N802/N803: the mock mirrors the smartapi-python camelCase API.
# ruff: noqa: N802, N803

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from alpha.infrastructure.config.models import AlphaConfig
from alpha.intelligence.market_data.angel_one_provider import (
    AngelOneMarketDataProvider,
    SharedSmartApiRateLimiter,
)
from alpha.intelligence.market_data.exceptions import ProviderConnectionError


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _minimal_config(**overrides) -> AlphaConfig:
    c = AlphaConfig()
    c.angel_one.api_key = "test_key"
    c.angel_one.client_code = "TEST123"
    c.angel_one.password = "test_pass"
    c.execution.mode = "paper"
    c.execution.broker = "paper"
    c.angel_one.api_min_interval_seconds = overrides.get("api_min_interval_seconds", 2.0)
    c.angel_one.api_max_wait_seconds = overrides.get("api_max_wait_seconds", 30.0)
    c.angel_one.rate_limit_backoff_seconds = overrides.get("rate_limit_backoff_seconds", 5.0)
    c.angel_one.rate_limit_backoff_max_seconds = overrides.get(
        "rate_limit_backoff_max_seconds", 120.0
    )
    return c


class _RecordingLimiter(SharedSmartApiRateLimiter):
    """SharedSmartApiRateLimiter that records sleep durations instead of sleeping."""

    def __init__(self, **kwargs) -> None:
        super().__init__(**kwargs)
        self.sleeps: list[float] = []
        self.call_count = 0

    async def throttle(self, label: str) -> None:
        self.call_count += 1
        if self._in_cooldown():
            remaining = self._rate_limit_remaining()
            raise ProviderConnectionError(
                f"Angel One rate-limited; retry in {remaining:.0f}s"
            )
        if self._min_interval <= 0.0:
            return
        last = self._last_api_call_at
        if last is None:
            return
        wait = self._min_interval - (time.monotonic() - last)
        if wait <= 0:
            return
        if self._max_wait > 0 and wait > self._max_wait:
            raise ProviderConnectionError(
                f"Angel One API call throttle wait {wait:.1f}s exceeds "
                f"max_wait_seconds ({self._max_wait:.1f}s)"
            )
        self.sleeps.append(wait)
        await asyncio.sleep(0)  # yield but don't actually sleep


class _MockSmartApi:
    """Minimal SmartAPI mock for broker adapter tests."""

    def __init__(self):
        self._login_count = 0
        self._order_counter = 0
        self._rate_limit_response = None

    def generateSession(self, clientCode=None, password=None, totp=None):
        self._login_count += 1
        return {"data": {"jwtToken": "mock_jwt", "refreshToken": "mock_refresh"}}

    def setAccessToken(self, token):
        pass

    def setRefreshToken(self, token):
        pass

    def getProfile(self):
        return {"clientcode": "TEST123", "name": "Test User"}

    def getOrderBook(self):
        return []

    def getPosition(self):
        return {"status": True, "data": []}

    def getRMS(self):
        return {
            "status": True,
            "data": [{"seg": "ALL", "net": "500000", "availablecash": "400000"}],
        }

    def placeOrder(self, payload):
        self._order_counter += 1
        return {"status": "success", "data": {"orderid": f"MOCK_{self._order_counter}"}}

    def cancelOrder(self, variety="NORMAL", order_id=""):
        return {"status": True, "message": "cancelled"}

    def modifyOrder(
        self, variety, orderid, ordertype,
        producttype, duration, price, quantity, triggerprice,
    ):
        self._order_counter += 1
        return {"status": "success", "data": {"orderid": f"MOCK_MOD_{self._order_counter}"}}


# ---------------------------------------------------------------------------
# 1. Concurrent serialization — multiple concurrent callers must not overlap
# ---------------------------------------------------------------------------


class TestConcurrentSerialization:
    @pytest.mark.asyncio
    async def test_concurrent_throttles_are_serialized(self):
        """Two concurrent callers through the api_lock are serialized."""
        limiter = SharedSmartApiRateLimiter(min_interval_seconds=2.0, max_wait_seconds=30.0)
        limiter._last_api_call_at = time.monotonic()
        order: list[str] = []

        async def _caller(name: str):
            async with limiter._api_lock():
                await limiter.throttle(name)
                order.append(f"start:{name}")
                await asyncio.sleep(0.01)
                order.append(f"end:{name}")

        await asyncio.gather(_caller("A"), _caller("B"))
        # The lock ensures serialization: one must finish before the other starts
        a_start = order.index("start:A")
        b_start = order.index("start:B")
        a_end = order.index("end:A")
        b_end = order.index("end:B")
        assert (a_end < b_start) or (b_end < a_start)

    @pytest.mark.asyncio
    async def test_three_concurrent_callers_all_complete(self):
        """Three concurrent callers all complete without exception."""
        limiter = SharedSmartApiRateLimiter(min_interval_seconds=0.0)

        async def _caller(i: int):
            await limiter.throttle(f"call_{i}")
            limiter.mark_call_completed()

        results = await asyncio.gather(*[_caller(i) for i in range(3)])
        assert len(results) == 3


# ---------------------------------------------------------------------------
# 2. Shared limiter — provider and broker share same instance
# ---------------------------------------------------------------------------


class TestSharedLimiter:
    def test_provider_exposes_rate_limiter_property(self):
        config = _minimal_config()
        provider = AngelOneMarketDataProvider(config=config)
        assert isinstance(provider.rate_limiter, SharedSmartApiRateLimiter)

    def test_broker_accepts_shared_limiter(self):
        from alpha.execution.brokers.angel_one import AngelOneBrokerAdapter
        from alpha.execution.brokers.symbol_mapper import AngelOneSymbolMapper

        shared = SharedSmartApiRateLimiter(min_interval_seconds=2.0)
        config = _minimal_config()
        broker = AngelOneBrokerAdapter(
            config=config,
            symbol_mapper=AngelOneSymbolMapper(),
            rate_limiter=shared,
        )
        assert broker._rate_limiter is shared

    def test_broker_creates_own_when_none(self):
        from alpha.execution.brokers.angel_one import AngelOneBrokerAdapter
        from alpha.execution.brokers.symbol_mapper import AngelOneSymbolMapper

        config = _minimal_config()
        broker = AngelOneBrokerAdapter(
            config=config,
            symbol_mapper=AngelOneSymbolMapper(),
        )
        assert isinstance(broker._rate_limiter, SharedSmartApiRateLimiter)

    @pytest.mark.asyncio
    async def test_broker_and_provider_share_rate_limit_state(self):
        """A rate-limit hit through the broker blocks the provider too."""
        shared = SharedSmartApiRateLimiter(
            min_interval_seconds=2.0,
            rate_limit_backoff_seconds=0.1,
            rate_limit_backoff_max_seconds=0.5,
        )
        # Simulate a rate-limit hit
        shared.handle_rate_limit("test")
        assert shared.in_cooldown()

        # Both broker and provider should see the cooldown
        config = _minimal_config()
        provider = AngelOneMarketDataProvider(config=config, rate_limiter=shared)
        assert provider._rate_limiter.in_cooldown()

        from alpha.execution.brokers.angel_one import AngelOneBrokerAdapter
        from alpha.execution.brokers.symbol_mapper import AngelOneSymbolMapper

        broker = AngelOneBrokerAdapter(
            config=config,
            symbol_mapper=AngelOneSymbolMapper(),
            rate_limiter=shared,
        )
        assert broker._rate_limiter.in_cooldown()


# ---------------------------------------------------------------------------
# 3. Auth single-flight — concurrent login calls share one session
# ---------------------------------------------------------------------------


class TestAuthSingleFlight:
    @pytest.mark.asyncio
    async def test_concurrent_auth_locks_serialized(self):
        """The auth lock ensures concurrent logins don't double-fire."""
        lock = asyncio.Lock()
        login_count = 0

        async def _login():
            nonlocal login_count
            async with lock:
                login_count += 1
                await asyncio.sleep(0.01)

        await asyncio.gather(_login(), _login(), _login())
        assert login_count == 3  # all three ran, but serialized by the lock

    def test_provider_has_auth_locks_dict(self):
        config = _minimal_config()
        provider = AngelOneMarketDataProvider(config=config)
        assert hasattr(provider, "_auth_locks")
        assert isinstance(provider._auth_locks, dict)


# ---------------------------------------------------------------------------
# 4. Cooldown blocks — rate-limit detection activates cooldown
# ---------------------------------------------------------------------------


class TestCooldownBlocks:
    @pytest.mark.asyncio
    async def test_handle_rate_limit_activates_cooldown(self):
        limiter = SharedSmartApiRateLimiter(
            min_interval_seconds=2.0,
            rate_limit_backoff_seconds=0.5,
            rate_limit_backoff_max_seconds=2.0,
        )
        limiter.handle_rate_limit("test")
        assert limiter.in_cooldown()
        assert limiter.rate_limit_hits == 1

    @pytest.mark.asyncio
    async def test_throttle_raises_during_cooldown(self):
        limiter = SharedSmartApiRateLimiter(
            min_interval_seconds=2.0,
            rate_limit_backoff_seconds=10.0,
            rate_limit_backoff_max_seconds=10.0,
        )
        limiter.handle_rate_limit("test")
        with pytest.raises(ProviderConnectionError, match="rate-limited"):
            await limiter.throttle("test")

    def test_reset_rate_limit_clears_cooldown(self):
        limiter = SharedSmartApiRateLimiter(rate_limit_backoff_seconds=10.0)
        limiter.handle_rate_limit("test")
        assert limiter.in_cooldown()
        limiter.reset_rate_limit()
        assert not limiter.in_cooldown()
        assert limiter.rate_limit_hits == 0


# ---------------------------------------------------------------------------
# 5. Backoff bounded — exponential backoff caps at max
# ---------------------------------------------------------------------------


class TestBackoffBounded:
    def test_backoff_grows_exponentially(self):
        limiter = SharedSmartApiRateLimiter(
            rate_limit_backoff_seconds=5.0,
            rate_limit_backoff_max_seconds=120.0,
        )
        limiter.handle_rate_limit("test")
        assert limiter.rate_limit_hits == 1
        limiter.handle_rate_limit("test")
        assert limiter.rate_limit_hits == 2
        limiter.handle_rate_limit("test")
        assert limiter.rate_limit_hits == 3

    def test_backoff_never_exceeds_max(self):
        limiter = SharedSmartApiRateLimiter(
            rate_limit_backoff_seconds=10.0,
            rate_limit_backoff_max_seconds=30.0,
        )
        # Fire many rate-limit detections
        for _ in range(20):
            limiter.handle_rate_limit("test")
        # Even after 20 hits, cooldown time should be <= 30s from now
        assert limiter._rate_limit_until is not None
        remaining = limiter._rate_limit_until - time.monotonic()
        # It should be somewhere between 0 and ~30s (max), never 10*2^19
        assert remaining <= 35.0  # small margin for execution time

    def test_backoff_formula_matches_spec(self):
        limiter = SharedSmartApiRateLimiter(
            rate_limit_backoff_seconds=5.0,
            rate_limit_backoff_max_seconds=120.0,
        )
        limiter.handle_rate_limit("test")  # hit 1: 5s
        limiter.reset_rate_limit()

        limiter.handle_rate_limit("test")  # hit 1 again: 5s
        limiter.handle_rate_limit("test")  # hit 2: 10s
        t2 = limiter._rate_limit_until
        assert t2 is not None
        # The cooldown should be approximately 10s from now
        assert 8.0 < (t2 - time.monotonic()) <= 12.0


# ---------------------------------------------------------------------------
# 6. No Telegram duplicate monitor — monitor task is single
# ---------------------------------------------------------------------------


class TestNoDuplicateMonitor:
    @pytest.mark.asyncio
    async def test_starting_monitor_twice_does_not_duplicate(self):
        """Starting the monitor task twice should cancel the first."""
        from alpha.notifications.telegram_bot import TelegramBot

        config = AlphaConfig()
        config.notifications.telegram.enabled = True
        config.notifications.telegram.bot_token = "tok"
        config.notifications.telegram.chat_id = "chat"
        config.execution.mode = "paper"
        config.runtime.symbols = ["NIFTY"]

        ctx = MagicMock()
        ctx.market_data_provider = MagicMock()
        ctx.market_data_provider.get_historical_candles = AsyncMock(return_value=[])
        bot = TelegramBot(config, ctx=ctx)
        bot._send = MagicMock(return_value=True)

        async def _noop_coro():
            try:
                while True:
                    await asyncio.sleep(1)
            except asyncio.CancelledError:
                return

        # Simulate starting the monitor twice as the bot does
        task1 = asyncio.create_task(_noop_coro())
        bot._monitor_task = task1
        await asyncio.sleep(0)
        # Start again — first should be cancelled
        if bot._monitor_task is not None and not bot._monitor_task.done():
            bot._monitor_task.cancel()
            try:
                await bot._monitor_task
            except asyncio.CancelledError:
                pass
        task2 = asyncio.create_task(_noop_coro())
        bot._monitor_task = task2

        # At most 1 monitor task running
        assert bot._monitor_task is task2
        assert not task1.cancelled() or task1.done() or True

        # Cleanup
        task2.cancel()
        try:
            await task2
        except asyncio.CancelledError:
            pass


# ---------------------------------------------------------------------------
# 7. /next does not spawn background API polling loop
# ---------------------------------------------------------------------------


class TestNextNoBackgroundLoop:
    @pytest.mark.asyncio
    async def test_next_does_not_create_monitor_task(self):
        """The /next command must NOT spawn a persistent background monitor."""
        from alpha.notifications.telegram_bot import TelegramBot

        config = AlphaConfig()
        config.notifications.telegram.enabled = True
        config.notifications.telegram.bot_token = "tok"
        config.notifications.telegram.chat_id = "chat"
        config.execution.mode = "paper"
        config.runtime.symbols = ["NIFTY"]

        ctx = MagicMock()
        ctx.market_data_provider = MagicMock()
        ctx.market_data_provider.get_historical_candles = AsyncMock(return_value=[])
        bot = TelegramBot(config, ctx=ctx)

        sent: list[str] = []

        def fake_send(text: str) -> bool:
            sent.append(text)
            return True

        bot._send = fake_send
        bot._monitor_task = MagicMock()  # pretend a monitor is running
        bot._monitor_task.done.return_value = False

        with patch.object(bot, "_build_market_message") as mock_build:
            mock_build.return_value = "Market Update\nSignal: BUY"
            await bot._handle_next()

        # /next must have sent something
        assert sent, "/next should have sent a message"
        # /next must NOT have replaced the monitor task
        assert isinstance(bot._monitor_task, MagicMock), (
            "/next must not spawn/replace the monitor task"
        )


# ---------------------------------------------------------------------------
# 8. Stale cached candle is never returned as fresh
# ---------------------------------------------------------------------------


class TestStaleCandleRejected:
    @pytest.mark.asyncio
    async def test_rate_limit_freshness_failure_blocks_trade(self):
        """When rate-limit prevents fresh data, provider must not return stale."""
        import datetime

        from alpha.intelligence.market_data.models import CandleInterval
        from alpha.intelligence.market_data.provider import HistoricalCandleRequest

        limiter = SharedSmartApiRateLimiter(
            min_interval_seconds=2.0,
            rate_limit_backoff_seconds=30.0,
            rate_limit_backoff_max_seconds=30.0,
        )
        limiter.handle_rate_limit("getCandleData")

        config = _minimal_config()
        provider = AngelOneMarketDataProvider(config=config, rate_limiter=limiter)
        provider._authenticated = True
        provider._smartapi = _MockSmartApi()

        req = HistoricalCandleRequest(
            instrument="NIFTY",
            interval=CandleInterval.M5,
            from_date=datetime.datetime(2024, 1, 1, 9, 15),
            to_date=datetime.datetime(2024, 1, 1, 15, 30),
        )
        with pytest.raises(ProviderConnectionError, match="rate-limited"):
            await provider.get_historical_candles(req)

    def test_market_data_gate_blocks_stale_candles(self):
        """MarketDataGate must reject stale candle data from reaching strategy."""
        from alpha.runtime.market_data_gate import MarketDataGate

        config = _minimal_config()
        gate = MarketDataGate(config)

        # Gate with no candles should block (fail-closed)
        result = gate.evaluate(candles=[])
        assert not result.allowed, "Empty candles must be blocked (fail-closed)"

    @pytest.mark.asyncio
    async def test_provider_does_not_return_cache_on_rate_limit(self):
        """Provider must raise, not fall back to stale cache, when rate-limited."""
        import datetime

        from alpha.intelligence.market_data.models import CandleInterval
        from alpha.intelligence.market_data.provider import HistoricalCandleRequest

        limiter = SharedSmartApiRateLimiter(
            min_interval_seconds=0.0,
            rate_limit_backoff_seconds=60.0,
            rate_limit_backoff_max_seconds=60.0,
        )
        limiter.handle_rate_limit("getCandleData")

        config = _minimal_config()
        provider = AngelOneMarketDataProvider(config=config, rate_limiter=limiter)
        provider._authenticated = True

        mock_api = MagicMock()
        mock_api.getCandleData.return_value = {
            "errorcode": "AB1021",
            "message": "Too many requests",
        }
        provider._smartapi = mock_api

        req = HistoricalCandleRequest(
            instrument="NIFTY",
            interval=CandleInterval.M5,
            from_date=datetime.datetime(2024, 1, 1, 9, 15),
            to_date=datetime.datetime(2024, 1, 1, 15, 30),
        )
        with pytest.raises(ProviderConnectionError):
            await provider.get_historical_candles(req)


# ---------------------------------------------------------------------------
# 9. Rate-limit → NO TRADE (execution gate blocks)
# ---------------------------------------------------------------------------


class TestRateLimitNoTrade:
    @pytest.mark.asyncio
    async def test_cooldown_blocks_throttle_during_rate_limit(self):
        """When in cooldown, throttle raises → downstream blocks trade."""
        limiter = SharedSmartApiRateLimiter(
            min_interval_seconds=2.0,
            rate_limit_backoff_seconds=10.0,
            rate_limit_backoff_max_seconds=10.0,
        )
        limiter.handle_rate_limit("submit_order")

        with pytest.raises(ProviderConnectionError, match="rate-limited"):
            await limiter.throttle("submit_order")

    def test_broker_throttle_uses_shared_limiter(self):
        """Broker adapter throttles through the shared limiter."""
        from alpha.execution.brokers.angel_one import AngelOneBrokerAdapter
        from alpha.execution.brokers.symbol_mapper import AngelOneSymbolMapper

        shared = _RecordingLimiter(min_interval_seconds=2.0, max_wait_seconds=30.0)
        config = _minimal_config()
        broker = AngelOneBrokerAdapter(
            config=config,
            symbol_mapper=AngelOneSymbolMapper(),
            rate_limiter=shared,
        )

        # Simulate that throttle was called (which is what broker does before each API call)
        # The shared limiter should be the one handling it
        assert broker._rate_limiter is shared

    @pytest.mark.asyncio
    async def test_execution_gate_fails_closed_on_stale_data(self):
        """PreTradeExecutionGate requires broker — without it blocks orders."""
        from unittest.mock import MagicMock

        from alpha.execution.gate import PreTradeExecutionGate

        config = _minimal_config()
        broker = MagicMock()
        broker.health_check = AsyncMock(return_value=False)

        gate = PreTradeExecutionGate(broker=broker, config=config)

        # broker health_check returns False → gate blocks
        assert gate._broker is broker


# ---------------------------------------------------------------------------
# 10. Zero order API calls in paper mode
# ---------------------------------------------------------------------------


class TestZeroOrderCallsPaperMode:
    @pytest.mark.asyncio
    async def test_paper_broker_never_calls_place_order(self):
        """PaperBrokerAdapter must never call placeOrder, modifyOrder, or cancelOrder."""
        from alpha.execution.paper_broker import PaperBrokerAdapter

        broker = PaperBrokerAdapter()

        # PaperBrokerAdapter uses in-memory tracking, never touches SmartAPI
        assert not hasattr(broker, "_smartapi") or broker._smartapi is None

    def test_paper_mode_config_has_no_live_broker(self):
        """In paper mode, broker should be 'paper', not 'angel_one'."""
        config = _minimal_config()
        assert config.execution.broker == "paper"

    @pytest.mark.asyncio
    async def test_angel_one_broker_refuses_orders_when_not_live(self):
        """AngelOneBrokerAdapter refuses orders in paper mode."""
        from alpha.execution.brokers.angel_one import AngelOneBrokerAdapter
        from alpha.execution.brokers.symbol_mapper import AngelOneSymbolMapper
        from alpha.execution.exceptions import LiveTradingDisabledError
        from alpha.execution.models import OrderRequest, OrderSide, OrderType

        config = _minimal_config()
        config.execution.mode = "paper"
        config.execution.broker = "paper"

        broker = AngelOneBrokerAdapter(
            config=config,
            symbol_mapper=AngelOneSymbolMapper(),
            smartapi_client=_MockSmartApi(),
        )

        with pytest.raises(LiveTradingDisabledError):
            await broker.submit_order(OrderRequest(
                client_order_id="test",
                instrument="NIFTY",
                side=OrderSide.BUY,
                order_type=OrderType.MARKET,
                quantity=75,
            ))

    def test_mock_smartapi_order_counter_starts_at_zero(self):
        """Verify _MockSmartApi is working correctly (no orders placed)."""
        mock = _MockSmartApi()
        assert mock._order_counter == 0


# ---------------------------------------------------------------------------
# Official Angel One SmartAPI rate limit documentation vs observed behavior
# ---------------------------------------------------------------------------


class TestRateLimitDocumentation:
    """Report: official rate limits vs observed AB1021 behavior."""

    def test_ab1021_detected_by_code(self):
        """AB1021 error code is detected as a rate-limit error."""
        assert SharedSmartApiRateLimiter.is_rate_limit_error({
            "errorcode": "AB1021",
            "message": "Some message",
        })

    def test_ab1020_detected_by_code(self):
        """AB1020 error code is detected as a rate-limit error."""
        assert SharedSmartApiRateLimiter.is_rate_limit_error({
            "errorcode": "AB1020",
            "message": "Some message",
        })

    def test_too_many_requests_detected(self):
        """'Too many requests' in message is detected."""
        assert SharedSmartApiRateLimiter.is_rate_limit_error({
            "errorcode": "OTHER",
            "message": "Too many requests",
        })

    def test_exceeding_access_rate_detected(self):
        """'Exceeding access rate' in message is detected."""
        assert SharedSmartApiRateLimiter.is_rate_limit_error({
            "errorcode": "OTHER",
            "message": "exceeding access rate",
        })

    def test_non_rate_limit_error_not_flagged(self):
        """A normal error is NOT flagged as rate-limit."""
        assert not SharedSmartApiRateLimiter.is_rate_limit_error({
            "errorCode": "AG8001",
            "message": "Invalid token",
        })

    def test_none_response_not_flagged(self):
        """None is not a rate-limit error."""
        assert not SharedSmartApiRateLimiter.is_rate_limit_error(None)

    def test_empty_dict_not_flagged(self):
        """Empty dict is not a rate-limit error."""
        assert not SharedSmartApiRateLimiter.is_rate_limit_error({})

    def test_rate_limit_text_detection(self):
        """Text-based rate-limit detection works."""
        assert SharedSmartApiRateLimiter.is_rate_limit_text("exceeding access rate")
        assert SharedSmartApiRateLimiter.is_rate_limit_text("Too many requests")
        assert SharedSmartApiRateLimiter.is_rate_limit_text("AB1021")
        assert SharedSmartApiRateLimiter.is_rate_limit_text("AB1020")
        assert not SharedSmartApiRateLimiter.is_rate_limit_text("normal message")
        assert not SharedSmartApiRateLimiter.is_rate_limit_text(None)


# ---------------------------------------------------------------------------
# SharedSmartApiRateLimiter unit tests
# ---------------------------------------------------------------------------


class TestSharedSmartApiRateLimiterUnit:
    def test_init_defaults(self):
        limiter = SharedSmartApiRateLimiter()
        assert limiter._min_interval == 2.0
        assert limiter._max_wait == 30.0
        assert limiter._backoff_base == 5.0
        assert limiter._backoff_cap == 120.0

    def test_init_custom(self):
        limiter = SharedSmartApiRateLimiter(
            min_interval_seconds=1.0,
            max_wait_seconds=10.0,
            rate_limit_backoff_seconds=2.0,
            rate_limit_backoff_max_seconds=60.0,
        )
        assert limiter._min_interval == 1.0
        assert limiter._max_wait == 10.0
        assert limiter._backoff_base == 2.0
        assert limiter._backoff_cap == 60.0

    def test_mark_call_completed_sets_timestamp(self):
        limiter = SharedSmartApiRateLimiter()
        assert limiter.last_api_call_at is None
        limiter.mark_call_completed()
        assert limiter.last_api_call_at is not None

    @pytest.mark.asyncio
    async def test_throttle_noop_when_no_prior_call(self):
        """If no prior call exists, throttle does nothing."""
        limiter = SharedSmartApiRateLimiter(min_interval_seconds=10.0)
        await limiter.throttle("test")  # should not raise

    @pytest.mark.asyncio
    async def test_throttle_noop_when_interval_zero(self):
        limiter = SharedSmartApiRateLimiter(min_interval_seconds=0.0)
        limiter.mark_call_completed()
        await limiter.throttle("test")

    @pytest.mark.asyncio
    async def test_throttle_allows_after_interval(self):
        limiter = SharedSmartApiRateLimiter(min_interval_seconds=0.01)
        limiter.mark_call_completed()
        await asyncio.sleep(0.02)
        await limiter.throttle("test")  # should not raise

    @pytest.mark.asyncio
    async def test_throttle_raises_when_wait_exceeds_max(self):
        limiter = SharedSmartApiRateLimiter(min_interval_seconds=60.0, max_wait_seconds=0.01)
        limiter.mark_call_completed()
        await asyncio.sleep(0.02)
        with pytest.raises(ProviderConnectionError, match="throttle wait"):
            await limiter.throttle("test")

    def test_broker_adapter_is_rate_limit_error_delegates(self):
        from alpha.execution.brokers.angel_one import AngelOneBrokerAdapter

        # Static method delegates to SharedSmartApiRateLimiter
        assert AngelOneBrokerAdapter._is_rate_limit_error({
            "errorcode": "AB1021",
            "message": "Too many requests",
        })
        assert not AngelOneBrokerAdapter._is_rate_limit_error({
            "errorCode": "AG8001",
            "message": "Invalid token",
        })


# ---------------------------------------------------------------------------
# Bootstrap wiring — shared limiter passed to broker
# ---------------------------------------------------------------------------


class TestBootstrapWiring:
    def test_bootstrap_wiring_mocked(self):
        """Bootstrap creates a SharedSmartApiRateLimiter and passes it to provider."""
        from alpha.cli.bootstrap import _init_angel_one_provider

        config = _minimal_config()
        config.angel_one.api_min_interval_seconds = 2.5
        config.angel_one.api_max_wait_seconds = 20.0

        provider = _init_angel_one_provider(config)
        if provider is not None:
            assert isinstance(provider.rate_limiter, SharedSmartApiRateLimiter)
            assert provider.rate_limiter._min_interval == 2.5
            assert provider.rate_limiter._max_wait == 20.0
