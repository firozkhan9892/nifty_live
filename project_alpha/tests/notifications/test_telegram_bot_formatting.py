"""Tests for the premium /status and /help command formatting."""

from __future__ import annotations

import datetime as _dt

from alpha.infrastructure.config.models import AlphaConfig
from alpha.notifications.telegram_bot import TelegramBot


def _make_bot(**overrides: object) -> TelegramBot:
    config = AlphaConfig()
    config.notifications.telegram.enabled = True
    config.notifications.telegram.bot_token = "tok"
    config.notifications.telegram.chat_id = "chat"
    config.execution.mode = "paper"
    config.runtime.symbols = ["NIFTY", "BANKNIFTY", "SENSEX"]
    config.runtime.interval_seconds = 60
    for key, value in overrides.items():
        if key == "symbols":
            config.runtime.symbols = list(value)
        elif key == "mode":
            config.execution.mode = value
        elif key == "live_trading":
            config.angel_one.enable_live_trading = bool(value)
        elif key == "exchange":
            config.angel_one.exchange = value
        elif key == "interval":
            config.runtime.interval_seconds = value
    return TelegramBot(config, ctx=object())


class TestHelpFormat:
    def test_help_has_all_commands(self) -> None:
        text = _make_bot()._format_help()
        for cmd in ("/start", "/next", "/status", "/watchlist", "/report", "/help"):
            assert cmd in text

    def test_help_has_version(self) -> None:
        text = _make_bot()._format_help()
        assert "Version: 1.0.0" in text

    def test_help_header(self) -> None:
        text = _make_bot()._format_help()
        assert "Project Alpha Commands" in text

    def test_help_under_telegram_limit(self) -> None:
        assert len(_make_bot()._format_help()) <= 4096


class TestStatusFormat:
    def test_status_has_header_with_version(self) -> None:
        text = _make_bot()._format_status()
        assert "Project Alpha v1.0.0" in text

    def test_status_sections_present(self) -> None:
        text = _make_bot()._format_status()
        sections = (
            "Runtime", "Broker", "Telegram", "Market", "Watchlist",
            "Trading Mode", "Last Scan", "Next Scan",
        )
        for section in sections:
            assert section in text

    def test_status_shows_stopped_when_not_running(self) -> None:
        bot = _make_bot()
        text = bot._format_status()
        assert "Status: Stopped" in text
        assert "Project Alpha is idle." in text

    def test_status_shows_running_when_running(self) -> None:
        bot = _make_bot()
        bot._running = True
        text = bot._format_status()
        assert "Status: Running" in text
        assert "Project Alpha is running normally." in text

    def test_status_has_health_section(self) -> None:
        text = _make_bot()._format_status()
        assert "CPU Usage:" in text
        assert "Memory Usage:" in text
        assert "Uptime:" in text

    def test_status_watchlist_symbols(self) -> None:
        bot = _make_bot(symbols=["NIFTY", "BANKNIFTY", "SENSEX"])
        text = bot._format_status()
        assert "NIFTY\nBANKNIFTY\nSENSEX" in text

    def test_status_exchange(self) -> None:
        bot = _make_bot(exchange="NFO")
        text = bot._format_status()
        assert "Exchange: NFO" in text

    def test_status_last_scan_never(self) -> None:
        text = _make_bot()._format_status()
        assert "Last Scan\nNever" in text

    def test_status_last_scan_formatted_ist(self) -> None:
        bot = _make_bot()
        bot._last_scan_time = _dt.datetime(2026, 8, 2, 9, 0, 0)
        text = bot._format_status()
        assert "2026-08-02 14:30:00 IST" in text

    def test_status_mode_live(self) -> None:
        bot = _make_bot(mode="live", live_trading=True)
        text = bot._format_status()
        assert "Live Trading" in text
        assert "Angel One: Connected" in text

    def test_status_mode_paper(self) -> None:
        bot = _make_bot(mode="paper")
        text = bot._format_status()
        assert "Paper Trading" in text
        assert "Angel One: Paper Mode" in text

    def test_status_telegram_disabled(self) -> None:
        config = AlphaConfig()
        config.notifications.telegram.enabled = False
        config.execution.mode = "paper"
        bot = TelegramBot(config, ctx=object())
        text = bot._format_status()
        assert "Status: Disabled" in text

    def test_status_under_telegram_limit(self) -> None:
        assert len(_make_bot()._format_status()) <= 4096


class TestUptime:
    def test_uptime_none(self) -> None:
        bot = _make_bot()
        assert bot._format_uptime() == "--"

    def test_uptime_minutes(self) -> None:
        bot = _make_bot()
        bot._start_time = _dt.datetime.utcnow() - _dt.timedelta(minutes=5)
        assert bot._format_uptime() == "5m 0s"

    def test_uptime_hours(self) -> None:
        bot = _make_bot()
        bot._start_time = _dt.datetime.utcnow() - _dt.timedelta(hours=1, minutes=30)
        assert bot._format_uptime() == "1h 30m 0s"


class TestSystemHealth:
    def test_system_health_returns_percentages(self) -> None:
        cpu, memory = _make_bot()._system_health()
        assert cpu.endswith("%")
        assert memory.endswith("%")


class TestBuildMarketMessage:
    async def test_market_data_unavailable_on_provider_error(self) -> None:
        from alpha.intelligence.market_data.exceptions import ProviderConnectionError

        class _FailingProvider:
            async def get_historical_candles(self, request):
                raise ProviderConnectionError(
                    "getCandleData failed for NIFTY: Too many requests"
                )

        class _Ctx:
            market_data_provider = _FailingProvider()
            signal_service = None

        ctx = _Ctx()
        bot = _make_bot()

        msg = await bot._build_market_message("NIFTY", ctx)

        assert "MARKET DATA UNAVAILABLE" in msg
        assert "NO TRADE" in msg

    async def test_market_data_not_available_on_empty_candles(self) -> None:
        class _EmptyProvider:
            async def get_historical_candles(self, request):
                return []

        class _Ctx:
            market_data_provider = _EmptyProvider()
            signal_service = None

        ctx = _Ctx()
        bot = _make_bot()

        msg = await bot._build_market_message("NIFTY", ctx)

        assert msg == "Market data not available for NIFTY"


class TestSignalQualityMessageFormat:
    """30-minute NIFTY signal-quality message format (P0-#13 fix)."""

    def _render(self, **overrides: object) -> str:
        from alpha.notifications.telegram_bot import _format_signal_quality_message

        kwargs: dict[str, object] = {
            "symbol": "NIFTY",
            "price": 24107.0,
            "signal_action": "BUY",
            "signal_confidence": 0.55,
            "indicators": {"ADX": 27.4, "Vol_Ratio": 0.7, "VWAP_Dev": 0.3},
            "mode": "paper",
            "min_signal_confidence": 60.0,
            "sl": 24090.10,
            "target": 24135.80,
            "reason": "Confidence below 60% PAPER threshold.",
        }
        kwargs.update(overrides)
        return _format_signal_quality_message(**kwargs)  # type: ignore[arg-type]

    def test_uses_alarm_emoji_not_skunk(self) -> None:
        msg = self._render()
        assert "\U0001f6a8" in msg, "must use the 🚨 alarm emoji"
        assert "\U0001f9a8" not in msg, "skunk emoji must not appear"

    def test_signal_and_price_on_same_line(self) -> None:
        msg = self._render()
        assert "Signal: BUY @ 24,107.00" in msg
        assert "Signal: BUY\n" not in msg

    def test_no_candle_or_data_age_lines(self) -> None:
        msg = self._render()
        assert "Candle:" not in msg
        assert "Data age:" not in msg

    def test_indicators_on_single_line(self) -> None:
        msg = self._render()
        assert "ADX: 27.4 | Vol: M | 1H: Bullish" in msg
        assert "1H Trend:" not in msg

    def test_low_confidence_still_no_trade_paper(self) -> None:
        msg = self._render()
        assert "Confidence: 55% (Min 60%)" in msg
        assert "Decision: NO TRADE (Paper)" in msg
        assert "Reason: Confidence below 60% PAPER threshold." in msg

    def test_high_confidence_trade(self) -> None:
        msg = self._render(signal_confidence=0.70)
        assert "Confidence: 70% (Min 60%)" in msg
        assert "Decision: TRADE (Paper)" in msg

    def test_sell_signal(self) -> None:
        msg = self._render(signal_action="SELL", signal_confidence=0.70)
        assert "Signal: SELL @ 24,107.00" in msg
        assert "Decision: TRADE (Paper)" in msg

    def test_no_signal(self) -> None:
        msg = self._render(signal_action=None, signal_confidence=None, sl=None, target=None,
                           reason="No triggering signal from enabled strategies.")
        assert "Signal: NO SIGNAL" in msg
        assert "Decision: NO TRADE (Paper)" in msg
        assert "SL:" not in msg
        assert "Target:" not in msg
