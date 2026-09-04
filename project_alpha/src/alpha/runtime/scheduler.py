from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable
from typing import Any

from alpha.infrastructure.logging.app_logger import get_logger
from alpha.runtime.exceptions import RuntimeCycleError

logger = get_logger(__name__)

Callback = Callable[[], Awaitable[Any]]


class Scheduler:
    """Async scheduler that runs a callback at a configurable interval.

    The callback is awaited, then the scheduler sleeps for
    ``max(0, interval - elapsed)`` to maintain consistent pacing.

    ``stop()`` breaks the loop immediately (interrupting the sleep).
    """

    def __init__(self, interval_seconds: float, callback: Callback) -> None:
        if interval_seconds <= 0:
            raise ValueError("interval_seconds must be > 0")
        self._interval = interval_seconds
        self._callback = callback
        self._running = False
        self._wake_event: asyncio.Event = asyncio.Event()

    @property
    def interval(self) -> float:
        return self._interval

    @property
    def is_running(self) -> bool:
        return self._running

    async def start(self) -> None:
        """Run the callback loop until ``stop()`` is called."""
        self._running = True
        self._wake_event.clear()
        while self._running:
            t0 = time.monotonic()
            try:
                await self._callback()
            except asyncio.CancelledError:
                break
            except RuntimeCycleError:
                pass
            except Exception:
                logger.exception("Scheduler callback raised an unexpected error — continuing loop")
            elapsed = time.monotonic() - t0
            sleep_for = max(0.0, self._interval - elapsed)
            if sleep_for > 0 and self._running:
                try:
                    await asyncio.wait_for(
                        self._wake_event.wait(),
                        timeout=sleep_for,
                    )
                except asyncio.TimeoutError:
                    pass
            self._wake_event.clear()

    async def stop(self) -> None:
        """Signal the loop to exit after the current iteration."""
        self._running = False
        self._wake_event.set()
