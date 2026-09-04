"""Market lifecycle orchestration.

Handles waiting for market open, running during market hours,
and graceful shutdown after market close.
"""

from __future__ import annotations

import asyncio
import logging

from alpha.infrastructure.config.models import AlphaConfig
from alpha.intelligence.market_data.session import MarketSession
from alpha.runtime.state import RuntimeState

logger = logging.getLogger(__name__)


class MarketLifecycle:
    """Orchestrates the market-aware runtime lifecycle.

    Phases:
        1. **Wait** — sleep until market opens (checking periodically)
        2. **Run** — market is open, execute trading cycles
        3. **Close** — market closed, generate summary and stop
    """

    WAIT_CHECK_INTERVAL: float = 10.0

    def __init__(
        self,
        config: AlphaConfig,
        session: MarketSession | None = None,
        state: RuntimeState | None = None,
    ) -> None:
        self._config = config
        self._session = session or MarketSession()
        self._state = state or RuntimeState()

    @property
    def state(self) -> RuntimeState:
        return self._state

    def is_market_open(self) -> bool:
        return self._session.is_market_open()

    def is_market_closed(self) -> bool:
        return self._session.is_market_closed()

    async def wait_for_market_open(self) -> None:
        """Sleep until the market opens.

        Updates state to "waiting" while sleeping and "open" once open.
        """
        if self._session.is_market_open():
            self._state.market_status = "open"
            return

        self._state.market_status = "waiting"
        logger.info("Market closed — waiting for next market open")

        while self._session.is_market_closed():
            await asyncio.sleep(self.WAIT_CHECK_INTERVAL)

        self._state.market_status = "open"
        logger.info("Market is now open")

    async def wait_for_market_close(self) -> None:
        """Wait until the market closes.

        Updates state to "open" while running and "closed" once the
        market session ends.
        """
        self._state.market_status = "open"

        while self._session.is_market_open():
            await asyncio.sleep(self.WAIT_CHECK_INTERVAL)

        self._state.market_status = "closed"
        logger.info("Market closed")

    async def shutdown(self) -> None:
        """Perform lifecycle shutdown — stop state tracking."""
        self._state.is_running = False
        self._state.market_status = "shutdown"
        logger.info("Market lifecycle shutdown complete")
