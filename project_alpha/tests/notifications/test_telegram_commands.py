"""Tests for Telegram bot command routing and fixes.

Covers Sprint 3.1 fixes:
- ``/watchlist`` routes to the watchlist handler (not /status) and shows
  only symbols, signals, confidence, and scores.
- System health shows real psutil values or "Not Available" (never "--").
- ``/start`` does not re-initialize the runtime when already running and
  responds with the required message.
"""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from alpha.infrastructure.config.models import AlphaConfig
from alpha.notifications.telegram_bot import TelegramBot


def _make_bot(**overrides: object) -> TelegramBot:
    config = AlphaConfig()
    config.notifications.telegram.enabled = True
    config.notifications.telegram.bot_token = "tok"
    config.notifications.telegram.chat_id = "chat"
    config.execution.mode = "paper"
    config.runtime.symbols = ["NIFTY", "BANKNIFTY", "SENSEX"]
    for key, value in overrides.items():
        if key == "symbols":
            config.runtime.symbols = list(value)
    return TelegramBot(config, ctx=MagicMock())


class TestCommandRouting:
    @pytest.mark.asyncio
    async def test_start_routes_to_handle_start(self) -> None:
        bot = _make_bot()
        with patch.object(bot, "_handle_start") as mock_start:
            await bot._dispatch("/start")
            mock_start.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_stop_routes_to_handle_stop(self) -> None:
        bot = _make_bot()
        with patch.object(bot, "_handle_stop") as mock_stop:
            await bot._dispatch("/stop")
            mock_stop.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_status_routes_to_handle_status(self) -> None:
        bot = _make_bot()
        with patch.object(bot, "_handle_status") as mock_status:
            await bot._dispatch("/status")
            mock_status.assert_called_once()

    @pytest.mark.asyncio
    async def test_next_routes_to_handle_next(self) -> None:
        bot = _make_bot()
        with patch.object(bot, "_handle_next") as mock_next:
            await bot._dispatch("/next")
            mock_next.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_watchlist_routes_to_watchlist_not_status(self) -> None:
        bot = _make_bot()
        with patch.object(bot, "_handle_watchlist") as mock_watchlist:
            with patch.object(bot, "_handle_status") as mock_status:
                await bot._dispatch("/watchlist")
                mock_watchlist.assert_awaited_once()
                mock_status.assert_not_called()

    @pytest.mark.asyncio
    async def test_help_routes_to_format_help(self) -> None:
        bot = _make_bot()
        with patch.object(bot, "_send") as mock_send:
            with patch.object(bot, "_format_help", return_value="help text") as mock_help:
                await bot._dispatch("/help")
                mock_help.assert_called_once()
                mock_send.assert_called_once_with("help text")

    @pytest.mark.asyncio
    async def test_report_routes_to_handle_report(self) -> None:
        bot = _make_bot()
        with patch.object(bot, "_handle_report") as mock_report:
            await bot._dispatch("/report")
            mock_report.assert_awaited_once()

    @pytest.mark.asyncio
    async def test_unknown_command_is_ignored(self) -> None:
        bot = _make_bot()
        with patch.object(bot, "_send") as mock_send:
            await bot._dispatch("/unknown")
            mock_send.assert_not_called()


class TestWatchlistHandler:
    @pytest.mark.asyncio
    async def test_watchlist_empty_prompt(self) -> None:
        bot = _make_bot()
        with patch.object(bot, "_send") as mock_send:
            await bot._handle_watchlist()
            text = mock_send.call_args[0][0]
            assert "Watchlist" in text
            assert "No data yet. Use /next to scan." in text

    @pytest.mark.asyncio
    async def test_watchlist_shows_symbols_signal_confidence_score(self) -> None:
        bot = _make_bot()
        bot._last_signals = {
            "NIFTY": {
                "price": 24500.0,
                "signal": "BUY",
                "confidence": 85,
                "market_score": 72,
            },
            "BANKNIFTY": {
                "price": 52000.0,
                "signal": None,
                "confidence": None,
                "market_score": 41,
            },
        }
        with patch.object(bot, "_send") as mock_send:
            await bot._handle_watchlist()
            text = mock_send.call_args[0][0]

        assert "NIFTY" in text
        assert "Signal: BUY | Confidence: 85% | Score: 72%" in text
        assert "BANKNIFTY" in text
        assert "Signal: NO SIGNAL | Confidence: 0% | Score: 41%" in text

    @pytest.mark.asyncio
    async def test_watchlist_does_not_include_status_sections(self) -> None:
        bot = _make_bot()
        bot._last_signals = {
            "NIFTY": {
                "price": 24500.0,
                "signal": "BUY",
                "confidence": 85,
                "market_score": 72,
            }
        }
        with patch.object(bot, "_send") as mock_send:
            await bot._handle_watchlist()
            text = mock_send.call_args[0][0]

        for section in ("Runtime", "Broker", "Telegram", "Market", "Trading Mode"):
            assert section not in text

    @pytest.mark.asyncio
    async def test_watchlist_does_not_show_price(self) -> None:
        bot = _make_bot()
        bot._last_signals = {
            "NIFTY": {"price": 24500.0, "signal": "BUY", "confidence": 85, "market_score": 72}
        }
        with patch.object(bot, "_send") as mock_send:
            await bot._handle_watchlist()
            text = mock_send.call_args[0][0]

        assert "24500" not in text


class TestSystemHealth:
    def test_system_health_uses_psutil_when_available(self) -> None:
        bot = _make_bot()
        with patch.dict("sys.modules", {"psutil": MagicMock()}):
            import sys

            psutil_mock = sys.modules["psutil"]
            psutil_mock.cpu_percent.return_value = 42.5
            psutil_mock.virtual_memory.return_value.percent = 60.0
            cpu, memory = bot._system_health()
            assert cpu == "42.5%"
            assert memory == "60.0%"

    def test_system_health_not_available_without_psutil(self) -> None:
        bot = _make_bot()
        with patch.dict("sys.modules", {"psutil": None}):
            cpu, memory = bot._system_health()
            assert cpu == "Not Available"
            assert memory == "Not Available"

    def test_system_health_not_available_on_psutil_error(self) -> None:
        bot = _make_bot()
        with patch.dict("sys.modules", {"psutil": MagicMock()}):
            import sys

            sys.modules["psutil"].cpu_percent.side_effect = RuntimeError("boom")
            cpu, memory = bot._system_health()
            assert cpu == "Not Available"
            assert memory == "Not Available"

    def test_system_health_never_returns_double_dash(self) -> None:
        bot = _make_bot()
        with patch.dict("sys.modules", {"psutil": None}):
            cpu, memory = bot._system_health()
            assert "--" not in (cpu, memory)


class TestStartDeduplication:
    @pytest.mark.asyncio
    async def test_start_when_running_responds_and_does_not_start_again(self) -> None:
        bot = _make_bot()
        bot._running = True
        with patch.object(bot, "_send") as mock_send:
            await bot._handle_start()
            mock_send.assert_called_once_with("Project Alpha is already running.")
            assert bot._monitor_task is None

    @pytest.mark.asyncio
    async def test_start_when_stopped_starts_monitor(self) -> None:
        bot = _make_bot()
        with patch.object(bot, "_send") as mock_send:
            await bot._handle_start()
            assert bot._running is True
            assert bot._monitor_task is not None
            assert not hasattr(bot, "_runner_task")
            sent = "".join(c[0][0] for c in mock_send.call_args_list)
            assert "Trading started" in sent
