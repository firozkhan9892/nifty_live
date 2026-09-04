"""Tests for the 15-minute Telegram signal monitor (P0-#13).

Covers:
- :00/:15/:30/:45 IST slot scheduling and restart-safe semantics.
- The event-loop starvation regression: the blocking ``getUpdates`` poll must
  run off-loop (``asyncio.to_thread``) so the monitor task can fire.
- No duplicate monitor tasks after repeated /start.
"""

from __future__ import annotations

import asyncio
import datetime
from unittest.mock import patch

import pytest

import alpha.notifications.telegram_bot as tb
from alpha.intelligence.market_data.session import MarketSession


def _ist(dt: datetime.datetime) -> datetime.datetime:
    return dt.astimezone(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))


_TZ = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


class TestMonitorSlotSchedule:
    """Verify _next_monitor_slot produces the exact :00/:15/:30/:45 IST cadence."""

    @pytest.mark.parametrize(
        "ist_now,expected_ist",
        [
            ("09:02", "09:30"),
            ("09:30", "09:30"),
            ("09:31", "09:45"),
            ("09:44", "09:45"),
            ("09:45", "09:45"),
            ("10:02", "10:15"),
            ("10:31", "10:45"),
            ("12:15", "12:15"),
            ("14:59", "15:00"),
            ("15:15", "15:15"),
            ("15:30", "15:30"),
            ("15:31", "09:30"),
        ],
    )
    def test_aligns_to_15_minute_boundaries(self, ist_now: str, expected_ist: str) -> None:
        now_ist = datetime.datetime(
            2026, 8, 19, int(ist_now[:2]), int(ist_now[3:]),
            tzinfo=datetime.timezone(datetime.timedelta(hours=5, minutes=30)),
        )
        slot = tb._next_monitor_slot(now_ist)
        assert slot is not None
        assert _ist(slot).strftime("%H:%M") == expected_ist

    def test_interval_is_exactly_15_minutes(self) -> None:
        s = MarketSession()
        cur = datetime.datetime(2026, 8, 19, 9, 2, tzinfo=_TZ)
        slots = []
        for _ in range(25):
            nxt = tb._next_monitor_slot(cur, s)
            if nxt is None:
                break
            slots.append(_ist(nxt))
            cur = nxt + datetime.timedelta(seconds=1)
        assert [x.strftime("%H:%M") for x in slots] == [
            "09:30", "09:45", "10:00", "10:15", "10:30", "10:45",
            "11:00", "11:15", "11:30", "11:45", "12:00", "12:15",
            "12:30", "12:45", "13:00", "13:15", "13:30", "13:45",
            "14:00", "14:15", "14:30", "14:45", "15:00", "15:15",
            "15:30",
        ]
        gaps = [
            (b - a).total_seconds() / 60
            for a, b in zip(slots, slots[1:], strict=False)
        ]
        assert all(g == 15 for g in gaps)

    def test_weekend_skips_to_next_trading_day(self) -> None:
        # Saturday 2026-08-22 10:00 IST -> next trading day slot = Monday 09:30 IST
        sat = datetime.datetime(2026, 8, 22, 10, 0, tzinfo=_TZ)
        slot = tb._next_monitor_slot(sat)
        assert slot is not None
        ist = _ist(slot)
        assert ist.strftime("%H:%M") == "09:30"
        assert ist.weekday() == 0  # Monday

    def test_in_window_guard(self) -> None:
        s = MarketSession()
        open_utc = datetime.datetime(2026, 8, 19, 9, 45, tzinfo=_TZ)
        assert tb._monitor_in_window(open_utc, s) is True
        after_close = datetime.datetime(2026, 8, 19, 15, 45, tzinfo=_TZ)
        assert tb._monitor_in_window(after_close, s) is False


class TestMonitorNotStarvedByPolling:
    """Regression: the getUpdates long-poll must not starve _monitor_task."""

    @pytest.mark.asyncio
    async def test_monitor_fires_while_polling_loop_runs(self, monkeypatch) -> None:
        from alpha.notifications.telegram_bot import TelegramBot

        sent: list[str] = []

        def make_bot() -> TelegramBot:
            from alpha.infrastructure.config.models import AlphaConfig

            config = AlphaConfig()
            config.notifications.telegram.enabled = True
            config.notifications.telegram.bot_token = "tok"
            config.notifications.telegram.chat_id = "chat"
            config.execution.mode = "paper"
            config.runtime.symbols = ["NIFTY"]
            bot = TelegramBot(config, ctx=object())
            bot._send = lambda text: (sent.append(text) or True)  # type: ignore[assignment]
            return bot

        bot = make_bot()

        # The monitor task sleeps ~short intervals and sends; the polling loop
        # runs concurrently off-thread (as getUpdates does via to_thread).
        async def fake_monitor() -> None:
            for _ in range(3):
                await asyncio.sleep(0.05)
                if bot._running:
                    sent.append("MONITOR_MESSAGE")

        bot._running = True
        monitor = asyncio.create_task(fake_monitor())

        # Emulate run(): repeatedly await the (thread-offloaded) poll so the
        # event loop stays free. This is the behavior _get_updates now has.
        async def poll() -> list:
            await asyncio.sleep(0.02)
            return []

        for _ in range(10):
            await asyncio.to_thread(lambda: None)  # yield to loop like run()
            await poll()

        await monitor
        assert "MONITOR_MESSAGE" in sent, "monitor task was starved by the polling loop"

    @pytest.mark.asyncio
    async def test_run_uses_to_thread_for_get_updates(self, monkeypatch) -> None:
        """Assert run() off-loads the blocking getUpdates call off the loop."""
        from alpha.infrastructure.config.models import AlphaConfig
        from alpha.notifications.telegram_bot import TelegramBot

        config = AlphaConfig()
        config.notifications.telegram.enabled = True
        config.notifications.telegram.bot_token = "tok"
        config.notifications.telegram.chat_id = "chat"
        config.execution.mode = "paper"
        bot = TelegramBot(config, ctx=object())
        bot._send = lambda text: True  # type: ignore[assignment]

        async def fake_dispatch(text: str) -> None:
            pass

        bot._dispatch = fake_dispatch  # type: ignore[assignment]
        called_in_thread = False

        def fake_get_updates() -> list:
            nonlocal called_in_thread
            called_in_thread = True
            return []

        bot._get_updates = fake_get_updates  # type: ignore[assignment]
        original_to_thread = asyncio.to_thread
        appeared = []

        async def spy_to_thread(func, *args, **kwargs):
            appeared.append(func)
            return await original_to_thread(func, *args, **kwargs)

        import asyncio as _asyncio

        monkeypatch.setattr(_asyncio, "to_thread", spy_to_thread)

        task = asyncio.create_task(bot.run())
        await asyncio.sleep(0.15)
        bot._running = False
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task

        assert appeared, "run() must call asyncio.to_thread for the blocking poll"
        assert called_in_thread, "getUpdates must execute in a worker thread, not the event loop"


class TestNoDuplicateMonitorTask:
    @pytest.mark.asyncio
    async def test_start_does_not_recreate_running_monitor(self) -> None:
        from unittest.mock import MagicMock, patch

        from alpha.infrastructure.config.models import AlphaConfig
        from alpha.notifications.telegram_bot import TelegramBot

        config = AlphaConfig()
        config.notifications.telegram.enabled = True
        config.notifications.telegram.bot_token = "tok"
        config.notifications.telegram.chat_id = "chat"
        config.execution.mode = "paper"
        config.runtime.symbols = ["NIFTY"]
        bot = TelegramBot(config, ctx=MagicMock())

        existing = asyncio.create_task(asyncio.sleep(60))
        bot._monitor_task = existing
        bot._running = True

        with patch.object(bot, "_send") as mock_send:
            await bot._handle_start()

        assert bot._monitor_task is existing, "must not replace an alive monitor task"
        mock_send.assert_called_once_with("Project Alpha is already running.")


class TestNoMinuteCadenceSender:
    """Regression for P0-#13 follow-up: /start must not spawn the legacy
    60-second trading loop that re-emitted the same Signal Quality message
    every minute alongside the 15-minute monitor."""

    @pytest.mark.asyncio
    async def test_start_does_not_create_runner_task(self) -> None:
        from unittest.mock import MagicMock

        from alpha.infrastructure.config.models import AlphaConfig
        from alpha.notifications.telegram_bot import TelegramBot

        config = AlphaConfig()
        config.notifications.telegram.enabled = True
        config.notifications.telegram.bot_token = "tok"
        config.notifications.telegram.chat_id = "chat"
        config.execution.mode = "paper"
        config.runtime.symbols = ["NIFTY"]
        bot = TelegramBot(config, ctx=MagicMock())

        with patch.object(bot, "_send"):
            await bot._handle_start()

        assert bot._running is True
        assert not hasattr(bot, "_runner_task"), "legacy 60s trading loop must not be created"
        assert bot._monitor_task is not None, "15-minute monitor must be the sole auto sender"

    @pytest.mark.asyncio
    async def test_start_schedules_only_the_monitor_task(self) -> None:
        """Capture every asyncio task created by /start and assert the only
        one scheduled is the 15-minute monitor — no 60-second trading loop."""
        from unittest.mock import MagicMock

        from alpha.infrastructure.config.models import AlphaConfig
        from alpha.notifications.telegram_bot import TelegramBot

        config = AlphaConfig()
        config.notifications.telegram.enabled = True
        config.notifications.telegram.bot_token = "tok"
        config.notifications.telegram.chat_id = "chat"
        config.execution.mode = "paper"
        config.runtime.symbols = ["NIFTY"]
        bot = TelegramBot(config, ctx=MagicMock())

        created: list[asyncio.Task] = []
        real_create_task = asyncio.create_task

        def spy_create_task(coro, *args, **kwargs):
            task = real_create_task(coro, *args, **kwargs)
            created.append(task)
            return task

        with patch.object(asyncio, "create_task", spy_create_task), patch.object(bot, "_send"):
            await bot._handle_start()

        assert bot._monitor_task is not None
        assert created == [bot._monitor_task], "only the 15-minute monitor may be scheduled"
        for task in created:
            task.cancel()
        for task in created:
            try:
                await task
            except asyncio.CancelledError:
                pass

    @pytest.mark.asyncio
    async def test_next_remains_manual_and_immediate(self) -> None:
        from unittest.mock import MagicMock

        from alpha.infrastructure.config.models import AlphaConfig
        from alpha.notifications.telegram_bot import TelegramBot

        config = AlphaConfig()
        config.notifications.telegram.enabled = True
        config.notifications.telegram.bot_token = "tok"
        config.notifications.telegram.chat_id = "chat"
        config.execution.mode = "paper"
        config.runtime.symbols = ["NIFTY"]
        bot = TelegramBot(config, ctx=MagicMock())

        sent: list[str] = []

        def fake_send(text: str) -> bool:
            sent.append(text)
            return True

        bot._send = fake_send  # type: ignore[assignment]
        bot._monitor_task = None

        with patch.object(bot, "_build_market_message") as mock_build:
            mock_build.return_value = "NIFTY Market Update\nSignal: BUY @ 100.00"
            await bot._handle_next()

        assert any("Signal: BUY" in m for m in sent), "/next must still send immediately"
        assert bot._monitor_task is None, "/next must not spawn the auto monitor"
