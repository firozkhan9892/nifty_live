import asyncio
from datetime import datetime, timezone
from unittest.mock import MagicMock, patch

import pytest

from alpha.infrastructure.config.models import AlphaConfig
from alpha.runtime.lifecycle import MarketLifecycle
from alpha.runtime.state import RuntimeState


class TestMarketLifecycle:
    @pytest.fixture
    def mock_session(self) -> MagicMock:
        session = MagicMock()
        session.is_market_open.return_value = True
        session.is_market_closed.return_value = False
        return session

    @pytest.fixture
    def lifecycle(self, mock_session: MagicMock) -> MarketLifecycle:
        config = AlphaConfig()
        return MarketLifecycle(config=config, session=mock_session, state=RuntimeState())

    def test_is_market_open(self, lifecycle: MarketLifecycle) -> None:
        assert lifecycle.is_market_open() is True

    def test_is_market_closed(self, lifecycle: MarketLifecycle) -> None:
        assert lifecycle.is_market_closed() is False

    @pytest.mark.asyncio
    async def test_wait_for_market_open_when_already_open(
        self, lifecycle: MarketLifecycle,
    ) -> None:
        await lifecycle.wait_for_market_open()
        assert lifecycle.state.market_status == "open"

    @pytest.mark.asyncio
    async def test_wait_for_market_open_when_closed(self) -> None:
        """Wait should sleep until market opens."""
        session = MagicMock()
        session.is_market_open.side_effect = [False, False, True]
        session.is_market_closed.side_effect = [True, True, False]

        config = AlphaConfig()
        lc = MarketLifecycle(config=config, session=session, state=RuntimeState())
        lc.WAIT_CHECK_INTERVAL = 0.01  # fast for testing

        await lc.wait_for_market_open()
        assert lc.state.market_status == "open"
        assert session.is_market_closed.call_count == 3

    @pytest.mark.asyncio
    async def test_wait_for_market_close(self) -> None:
        """Wait should sleep until market closes."""
        session = MagicMock()
        session.is_market_open.side_effect = [True, True, False]

        config = AlphaConfig()
        lc = MarketLifecycle(config=config, session=session, state=RuntimeState())
        lc.WAIT_CHECK_INTERVAL = 0.01  # fast for testing

        lc.state.market_status = "open"
        await lc.wait_for_market_close()
        assert lc.state.market_status == "closed"
        assert session.is_market_open.call_count == 3

    @pytest.mark.asyncio
    async def test_shutdown(self, lifecycle: MarketLifecycle) -> None:
        lifecycle.state.is_running = True
        await lifecycle.shutdown()
        assert lifecycle.state.is_running is False
        assert lifecycle.state.market_status == "shutdown"
