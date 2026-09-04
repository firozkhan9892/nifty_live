import asyncio
from unittest.mock import AsyncMock

import pytest

from alpha.runtime.scheduler import Scheduler


class TestScheduler:
    def test_interval_validation(self) -> None:
        with pytest.raises(ValueError, match="interval_seconds must be > 0"):
            Scheduler(interval_seconds=0, callback=AsyncMock())
        with pytest.raises(ValueError, match="interval_seconds must be > 0"):
            Scheduler(interval_seconds=-1, callback=AsyncMock())

    def test_properties(self) -> None:
        cb = AsyncMock()
        s = Scheduler(interval_seconds=60, callback=cb)
        assert s.interval == 60
        assert s.is_running is False

    @pytest.mark.asyncio
    async def test_start_and_stop(self) -> None:
        call_count = 0

        async def cb() -> None:
            nonlocal call_count
            call_count += 1

        s = Scheduler(interval_seconds=0.01, callback=cb)
        assert s.is_running is False

        # Start in a task so we can stop it
        task = asyncio.create_task(s.start())
        await asyncio.sleep(0.05)

        await s.stop()
        await task

        assert call_count >= 1
        assert s.is_running is False

    @pytest.mark.asyncio
    async def test_stop_before_start(self) -> None:
        """Stopping a scheduler that hasn't started is a no-op."""
        s = Scheduler(interval_seconds=60, callback=AsyncMock())
        await s.stop()
        assert s.is_running is False

    @pytest.mark.asyncio
    async def test_callback_error_isolation(self) -> None:
        """An exception in the callback should not crash the scheduler."""
        call_count = 0

        async def cb() -> None:
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise ValueError("test error")

        s = Scheduler(interval_seconds=0.01, callback=cb)
        task = asyncio.create_task(s.start())
        await asyncio.sleep(0.05)
        await s.stop()
        await task

        assert call_count >= 2
