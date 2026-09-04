"""P0-13 tests: /next fails closed on stale / previous-session / invalid market data.

Every blocked scenario asserts:
- no signal/trade decision is generated (signal_service.evaluate not awaited),
- the message is a clear NO TRADE / MARKET DATA UNAVAILABLE response,
- the market status is derived from MarketSession, never hardcoded "OPEN".
"""

from __future__ import annotations

import datetime
from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from alpha.common.events import SignalAction
from alpha.infrastructure.config.models import AlphaConfig
from alpha.intelligence.market_data.models import Candle, TimeFrame
from alpha.intelligence.market_data.session import MarketSession
from alpha.notifications.telegram_bot import (
    TelegramBot,
    _next_blocked_message,
    _next_freshness_status,
)
from alpha.runtime.runner import format_market_update

OPEN_NOW = datetime.datetime(2026, 8, 17, 4, 0, 0, tzinfo=datetime.timezone.utc)  # Mon 09:30 IST
PRE_NOW = datetime.datetime(2026, 8, 17, 3, 40, 0, tzinfo=datetime.timezone.utc)  # Mon 09:10 IST
POST_NOW = datetime.datetime(2026, 8, 17, 10, 5, 0, tzinfo=datetime.timezone.utc)  # Mon 15:35 IST
CLOSED_NOW = datetime.datetime(2026, 8, 16, 18, 0, 0, tzinfo=datetime.timezone.utc)  # Sun 23:30 IST

FRIDAY_LAST_TS = datetime.datetime(2026, 8, 14, 9, 55, 0)  # 15:25 IST bar start; closes 10:00 UTC
NEXT_OPEN = datetime.datetime(2026, 8, 17, 3, 45, 0, tzinfo=datetime.timezone.utc)  # Mon 09:15 IST


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_config() -> AlphaConfig:
    config = AlphaConfig()
    config.execution.mode = "paper"
    config.runtime.symbols = ["NIFTY"]
    return config


def _make_bot(config: AlphaConfig | None = None) -> TelegramBot:
    return TelegramBot(config or _make_config(), ctx=MagicMock())


def _series(close: float, last_timestamp: datetime.datetime, count: int = 80) -> list[Candle]:
    """M5 candle series ending exactly at *last_timestamp* (UTC-naive)."""
    last_ts = last_timestamp.replace(tzinfo=None)
    candles: list[Candle] = []
    ts = last_ts - datetime.timedelta(minutes=5 * (count - 1))
    for i in range(count):
        is_last = i == count - 1
        c = close if is_last else close - 2.0
        candles.append(
            Candle(
                instrument="NIFTY",
                interval=TimeFrame.M5,
                open=round(c - 1.0, 2),
                high=round(c + 2.0, 2),
                low=round(c - 2.0, 2),
                close=c,
                volume=1500,
                timestamp=ts,
            )
        )
        ts += datetime.timedelta(minutes=5)
    return candles


def _fresh_series(now: datetime.datetime = OPEN_NOW) -> list[Candle]:
    """Current-session candles whose last bar completes exactly at *now*."""
    return _series(close=24366.0, last_timestamp=now - datetime.timedelta(minutes=5))


def _friday_24366_series() -> list[Candle]:
    """The confirmed reproduction: Friday 15:25 IST close 24366.00."""
    return _series(close=24366.0, last_timestamp=FRIDAY_LAST_TS)


def _make_ctx(candles: list[Candle], signal: object | None = None) -> MagicMock:
    ctx = MagicMock()
    provider = AsyncMock()
    provider.get_historical_candles.return_value = candles
    ctx.market_data_provider = provider
    service = AsyncMock()
    service.evaluate.return_value = [signal] if signal is not None else []
    ctx.signal_service = service
    return ctx


def _buy_signal() -> MagicMock:
    return MagicMock(action=SignalAction.BUY, confidence=0.9, metadata={})


class _FakeSession:
    def __init__(
        self,
        *,
        open_: bool = False,
        pre: bool = False,
        post: bool = False,
        next_open: datetime.datetime | None = None,
    ) -> None:
        self._open = open_
        self._pre = pre
        self._post = post
        self._next_open = next_open

    def is_market_open(self, dt: datetime.datetime | None = None) -> bool:
        return self._open

    def is_pre_market(self, dt: datetime.datetime | None = None) -> bool:
        return self._pre

    def is_post_market(self, dt: datetime.datetime | None = None) -> bool:
        return self._post

    def next_market_open(self, after: datetime.datetime | None = None) -> datetime.datetime | None:
        return self._next_open


class _RaisingSession:
    def is_market_open(self, dt: datetime.datetime | None = None) -> bool:
        raise RuntimeError("boom")


# ---------------------------------------------------------------------------
# Gate-level tests (_next_freshness_status)
# ---------------------------------------------------------------------------


class TestNextFreshnessGate:
    def test_fresh_current_session_candle_allowed(self) -> None:
        reason, status = _next_freshness_status(
            _fresh_series(), _make_config(), now=OPEN_NOW, session=MarketSession()
        )
        assert reason is None
        assert status == "OPEN"

    def test_stale_friday_candle_market_closed_blocked(self) -> None:
        reason, status = _next_freshness_status(
            _friday_24366_series(), _make_config(), now=CLOSED_NOW, session=MarketSession()
        )
        assert reason is not None
        assert "Market closed" in reason
        assert status == "CLOSED"

    def test_stale_friday_candle_pre_market_blocked(self) -> None:
        reason, status = _next_freshness_status(
            _friday_24366_series(), _make_config(), now=PRE_NOW, session=MarketSession()
        )
        assert reason is not None
        assert "Market pre-market" in reason
        assert status == "PRE-MARKET"

    def test_stale_friday_candle_post_market_blocked(self) -> None:
        reason, status = _next_freshness_status(
            _fresh_series(now=POST_NOW), _make_config(), now=POST_NOW, session=MarketSession()
        )
        assert reason is not None
        assert "Market post-market" in reason
        assert status == "POST-MARKET"

    def test_previous_session_candle_while_open_blocked_as_stale(self) -> None:
        reason, status = _next_freshness_status(
            _friday_24366_series(), _make_config(), now=OPEN_NOW, session=MarketSession()
        )
        assert reason is not None
        assert "stale candle" in reason
        assert status == "OPEN"

    def test_missing_candles_blocked(self) -> None:
        reason, status = _next_freshness_status(
            [], _make_config(), now=OPEN_NOW, session=MarketSession()
        )
        assert reason is not None
        assert "no candles fetched" in reason
        assert status == "OPEN"

    def test_missing_candle_timestamp_blocked(self) -> None:
        candle = MagicMock()
        candle.close = 24366.0
        candle.timestamp = None
        candle.close_timestamp = None
        candle.interval = TimeFrame.M5
        reason, _status = _next_freshness_status(
            [candle], _make_config(), now=OPEN_NOW, session=MarketSession()
        )
        assert reason is not None
        assert "timestamp" in reason

    def test_unknown_session_state_blocked(self) -> None:
        reason, status = _next_freshness_status(
            _fresh_series(), _make_config(), now=OPEN_NOW, session=_RaisingSession()
        )
        assert reason is not None
        assert "unknown market session state" in reason
        assert status == "UNKNOWN"

    def test_cached_old_candle_still_rejected(self) -> None:
        """A cached old candle is just a stale candle — the gate rejects it."""
        reason, status = _next_freshness_status(
            _friday_24366_series(), _make_config(), now=OPEN_NOW, session=MarketSession()
        )
        assert reason is not None
        assert status == "OPEN"

    def test_recovery_stale_then_fresh(self) -> None:
        config = _make_config()
        session = MarketSession()

        stale_reason, _ = _next_freshness_status(
            _friday_24366_series(), config, now=OPEN_NOW, session=session
        )
        assert stale_reason is not None

        fresh_reason, status = _next_freshness_status(
            _fresh_series(), config, now=OPEN_NOW, session=session
        )
        assert fresh_reason is None
        assert status == "OPEN"


# ---------------------------------------------------------------------------
# Integration tests through _build_market_message
# ---------------------------------------------------------------------------


class TestNextIntegration:
    @pytest.mark.asyncio
    async def test_fresh_current_session_signal_generated(self) -> None:
        bot = _make_bot()
        ctx = _make_ctx(_fresh_series(), signal=_buy_signal())
        with (
            patch(
                "alpha.notifications.telegram_bot.MarketSession",
                return_value=_FakeSession(open_=True),
            ),
            patch("alpha.notifications.telegram_bot.utc_now", return_value=OPEN_NOW),
        ):
            msg = await bot._build_market_message("NIFTY", ctx)

        ctx.signal_service.evaluate.assert_awaited_once()
        assert "Signal: BUY" in msg
        assert "Market: OPEN" in msg

    @pytest.mark.asyncio
    async def test_stale_friday_market_closed_blocks_no_signal(self) -> None:
        bot = _make_bot()
        ctx = _make_ctx(_friday_24366_series(), signal=_buy_signal())
        with (
            patch(
                "alpha.notifications.telegram_bot.MarketSession",
                return_value=_FakeSession(open_=False, next_open=NEXT_OPEN),
            ),
            patch("alpha.notifications.telegram_bot.utc_now", return_value=CLOSED_NOW),
        ):
            msg = await bot._build_market_message("NIFTY", ctx)

        ctx.signal_service.evaluate.assert_not_awaited()
        assert "Decision: NO TRADE" in msg
        assert "Market closed" in msg
        assert "Market: CLOSED" in msg
        assert "Last valid candle: 15:25 IST" in msg
        assert "Next session: 2026-08-17 09:15 IST" in msg
        assert "Signal: BUY" not in msg

    @pytest.mark.asyncio
    async def test_24366_reproduction_does_not_produce_buy_signal(self) -> None:
        """Friday 15:25 close 24366.00 must not produce the old BUY signal."""
        bot = _make_bot()
        ctx = _make_ctx(_friday_24366_series(), signal=_buy_signal())
        with (
            patch(
                "alpha.notifications.telegram_bot.MarketSession",
                return_value=_FakeSession(open_=False, next_open=NEXT_OPEN),
            ),
            patch("alpha.notifications.telegram_bot.utc_now", return_value=CLOSED_NOW),
        ):
            msg = await bot._build_market_message("NIFTY", ctx)

        ctx.signal_service.evaluate.assert_not_awaited()
        assert "24366" not in msg
        assert "BUY" not in msg
        assert "Decision: NO TRADE" in msg
        assert "Market: CLOSED" in msg

    @pytest.mark.asyncio
    async def test_missing_candles_blocks_no_signal(self) -> None:
        """Empty candle fetch is fail-closed: no signal evaluation is reached."""
        bot = _make_bot()
        ctx = _make_ctx([], signal=_buy_signal())
        with (
            patch(
                "alpha.notifications.telegram_bot.MarketSession",
                return_value=_FakeSession(open_=True),
            ),
            patch("alpha.notifications.telegram_bot.utc_now", return_value=OPEN_NOW),
        ):
            msg = await bot._build_market_message("NIFTY", ctx)

        ctx.signal_service.evaluate.assert_not_awaited()
        assert "Market data not available for NIFTY" in msg

    @pytest.mark.asyncio
    async def test_previous_session_candle_while_open_blocks(self) -> None:
        bot = _make_bot()
        ctx = _make_ctx(_friday_24366_series(), signal=_buy_signal())
        with (
            patch(
                "alpha.notifications.telegram_bot.MarketSession",
                return_value=_FakeSession(open_=True),
            ),
            patch("alpha.notifications.telegram_bot.utc_now", return_value=OPEN_NOW),
        ):
            msg = await bot._build_market_message("NIFTY", ctx)

        ctx.signal_service.evaluate.assert_not_awaited()
        assert "stale candle" in msg
        assert "Decision: NO TRADE" in msg
        assert "Market: OPEN" in msg

    @pytest.mark.asyncio
    async def test_recovery_stale_then_fresh(self) -> None:
        bot = _make_bot()
        ctx = _make_ctx(_friday_24366_series(), signal=_buy_signal())
        with (
            patch(
                "alpha.notifications.telegram_bot.MarketSession",
                return_value=_FakeSession(open_=True),
            ),
            patch("alpha.notifications.telegram_bot.utc_now", return_value=OPEN_NOW),
        ):
            msg = await bot._build_market_message("NIFTY", ctx)
        assert "Decision: NO TRADE" in msg
        ctx.signal_service.evaluate.assert_not_awaited()

        ctx.market_data_provider.get_historical_candles.return_value = _fresh_series()
        with (
            patch(
                "alpha.notifications.telegram_bot.MarketSession",
                return_value=_FakeSession(open_=True),
            ),
            patch("alpha.notifications.telegram_bot.utc_now", return_value=OPEN_NOW),
        ):
            msg2 = await bot._build_market_message("NIFTY", ctx)
        assert "Signal: BUY" in msg2
        ctx.signal_service.evaluate.assert_awaited()

    @pytest.mark.asyncio
    async def test_blocked_paths_never_call_broker_or_signal(self) -> None:
        """Safety: every blocked condition produces no signal evaluation."""
        bot = _make_bot()
        scenarios = [
            (_make_ctx([], signal=_buy_signal()), _FakeSession(open_=True), OPEN_NOW),
            (
                _make_ctx(_friday_24366_series(), signal=_buy_signal()),
                _FakeSession(open_=True),
                OPEN_NOW,
            ),
            (
                _make_ctx(_friday_24366_series(), signal=_buy_signal()),
                _FakeSession(open_=False, next_open=NEXT_OPEN),
                CLOSED_NOW,
            ),
        ]
        for ctx, session, now in scenarios:
            with (
                patch("alpha.notifications.telegram_bot.MarketSession", return_value=session),
                patch("alpha.notifications.telegram_bot.utc_now", return_value=now),
            ):
                msg = await bot._build_market_message("NIFTY", ctx)
            ctx.signal_service.evaluate.assert_not_awaited()
            assert "Market data not available" in msg or "NO TRADE" in msg

    @pytest.mark.asyncio
    async def test_provider_error_still_blocks(self) -> None:
        bot = _make_bot()
        from alpha.intelligence.market_data.exceptions import ProviderConnectionError

        ctx = MagicMock()
        provider = AsyncMock()
        provider.get_historical_candles.side_effect = ProviderConnectionError("down")
        ctx.market_data_provider = provider
        ctx.signal_service = AsyncMock()

        msg = await bot._build_market_message("NIFTY", ctx)
        ctx.signal_service.evaluate.assert_not_awaited()
        assert "MARKET DATA UNAVAILABLE" in msg
        assert "Decision: NO TRADE" in msg


# ---------------------------------------------------------------------------
# Market-status formatting (no hardcoded OPEN)
# ---------------------------------------------------------------------------


class TestNextMarketStatus:
    @pytest.mark.asyncio
    async def test_pre_market_message_reports_pre_market_and_next_open(self) -> None:
        bot = _make_bot()
        ctx = _make_ctx(_friday_24366_series(), signal=_buy_signal())
        with (
            patch(
                "alpha.notifications.telegram_bot.MarketSession",
                return_value=_FakeSession(open_=False, pre=True, next_open=NEXT_OPEN),
            ),
            patch("alpha.notifications.telegram_bot.utc_now", return_value=PRE_NOW),
        ):
            msg = await bot._build_market_message("NIFTY", ctx)

        assert "Market: PRE-MARKET" in msg
        assert "Next session: 2026-08-17 09:15 IST" in msg
        assert "Market: OPEN" not in msg

    def test_blocked_message_omits_next_open_when_open(self) -> None:
        msg = _next_blocked_message("NIFTY", "stale candle: latest close is 1000s old", "OPEN")
        assert "Market: OPEN" in msg
        assert "Next session:" not in msg

    def test_blocked_message_includes_next_open_when_closed(self) -> None:
        session = MarketSession()
        msg = _next_blocked_message(
            "NIFTY",
            "market not currently active; latest candle is from a previous session",
            "CLOSED",
            now=CLOSED_NOW,
            session=session,
        )
        assert "Market: CLOSED" in msg
        assert "Next session:" in msg
        assert "Decision: NO TRADE" in msg

    def test_format_market_update_displays_passed_status(self) -> None:
        msg = format_market_update(
            symbol="NIFTY",
            market_status="CLOSED",
            price=24115.0,
            signal_action=None,
            signal_confidence=None,
            indicators={"Market_Score": 50},
            mode="paper",
            min_signal_confidence=85,
        )
        assert "Market: CLOSED" in msg

    def test_format_market_update_signal_message_displays_status(self) -> None:
        msg = format_market_update(
            symbol="NIFTY",
            market_status="OPEN",
            price=24366.0,
            signal_action="BUY",
            signal_confidence=0.33,
            indicators={"Market_Score": 33},
            mode="paper",
            min_signal_confidence=85,
        )
        assert "Market: OPEN" in msg
        assert "Decision: NO TRADE (Paper)" in msg
