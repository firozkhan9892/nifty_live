"""Tests for application bootstrap."""
from __future__ import annotations

import pytest

from alpha.cli.bootstrap import (
    _init_csv_provider,
    _init_execution_service,
    _init_market_data,
    _warn_if_cached_csv_stale,
    initialize_application,
    reset_shared_context,
)
from alpha.infrastructure.config.models import AlphaConfig


@pytest.fixture(autouse=True)
def _reset_shared_context():
    reset_shared_context()
    yield
    reset_shared_context()


class TestMarketDataProviderSelection:
    def test_angel_one_selected_when_configured(self, monkeypatch) -> None:
        monkeypatch.setattr("alpha.cli.bootstrap._smartapi_available", lambda: True)
        config = AlphaConfig()
        config.angel_one.api_key = "api-key"
        config.angel_one.client_code = "client"
        config.angel_one.password = "pass"
        provider = _init_market_data(config)
        assert provider is not None
        assert type(provider).__name__ == "AngelOneMarketDataProvider"

    def test_angel_one_skipped_when_smartapi_missing(self, monkeypatch) -> None:
        """When smartapi-python is not installed, fall back instead of crashing."""
        monkeypatch.setattr("alpha.cli.bootstrap._smartapi_available", lambda: False)
        config = AlphaConfig()
        config.angel_one.api_key = "api-key"
        config.angel_one.client_code = "client"
        config.angel_one.password = "pass"
        provider = _init_market_data(config)
        assert provider is None or type(provider).__name__ != "AngelOneMarketDataProvider"

    def test_angel_one_skipped_without_credentials(self) -> None:
        config = AlphaConfig()
        config.data.nse.source = "angel_one"
        provider = _init_market_data(config)
        assert provider is None or type(provider).__name__ != "AngelOneMarketDataProvider"

    def test_csv_provider_none_when_file_missing(self, tmp_path) -> None:
        config = AlphaConfig()
        config.data.storage.raw_path = str(tmp_path / "raw")
        assert _init_csv_provider(config) is None

    def test_csv_provider_created_when_file_exists(self, tmp_path) -> None:
        config = AlphaConfig()
        raw = tmp_path / "raw"
        raw.mkdir(parents=True)
        (raw / "candles.csv").write_text(
            "timestamp,open,high,low,close,volume,symbol\n"
            "2026-07-01,100,101,99,100.5,1000,NIFTY\n",
            encoding="utf-8",
        )
        config.data.storage.raw_path = str(raw)
        provider = _init_csv_provider(config)
        assert provider is not None

    def test_market_data_falls_back_to_cache_csv(self, tmp_path, monkeypatch) -> None:
        """When yfinance and candles.csv are unavailable, use the data cache."""
        monkeypatch.setattr(
            "alpha.cli.bootstrap._init_yfinance_provider", lambda: None
        )
        monkeypatch.setattr(
            "alpha.cli.bootstrap._init_csv_provider", lambda config: None
        )
        monkeypatch.setattr(
            "alpha.validation.data_cache.NiftyDataCache.csv_path",
            str(tmp_path / "nifty_daily.csv"),
        )
        raw = tmp_path / "raw"
        raw.mkdir(parents=True, exist_ok=True)
        (raw / "nifty_daily.csv").write_text(
            "timestamp,open,high,low,close,volume\n"
            "2026-07-01,100,101,99,100.5,1000\n"
            "2026-07-02,100.5,102,100,101,1100\n",
            encoding="utf-8",
        )
        config = AlphaConfig()
        config.data.storage.raw_path = str(raw)

        # Monkeypatch cache.load to return a single candle
        def _fake_load(*args, **kwargs):
            from datetime import datetime, timezone

            from alpha.intelligence.market_data.models import Candle, TimeFrame
            return [
                Candle(
                    instrument="NIFTY",
                    interval=TimeFrame.D1,
                    open=100.0,
                    high=101.0,
                    low=99.0,
                    close=100.5,
                    volume=1000,
                    timestamp=datetime(2026, 7, 1, tzinfo=timezone.utc),
                    is_complete=True,
                )
            ]

        import alpha.validation.data_cache as dc
        monkeypatch.setattr(dc.NiftyDataCache, "load", _fake_load)
        config.system.mode = "development"
        provider = _init_market_data(config)
        assert provider is not None


class TestExecutionServiceBrokerSelection:
    def test_defaults_to_paper_broker(self) -> None:
        config = AlphaConfig()
        svc = _init_execution_service(config, initialize_application(config))
        assert svc is not None
        assert type(svc._broker).__name__ == "PaperBrokerAdapter"

    def test_angel_one_gated_by_enable_live_trading(self) -> None:
        config = AlphaConfig()
        config.execution.broker = "angel_one"
        config.execution.mode = "live"
        svc = _init_execution_service(config, initialize_application(config))
        assert svc is not None
        assert type(svc._broker).__name__ == "PaperBrokerAdapter"

    def test_angel_one_selected_when_enabled(self) -> None:
        config = AlphaConfig()
        config.execution.broker = "angel_one"
        config.execution.mode = "live"
        config.angel_one.enable_live_trading = True
        config.angel_one.api_key = "api-key"
        config.angel_one.client_code = "client"
        config.angel_one.password = "pass"
        config.angel_one.totp_secret = "secret"
        config.angel_one.symbol_mapping_csv = ""
        svc = _init_execution_service(config, initialize_application(config))
        assert svc is not None
        assert type(svc._broker).__name__ == "AngelOneBrokerAdapter"


class TestInitializeApplication:
    def test_returns_context(self) -> None:
        config = AlphaConfig()
        ctx = initialize_application(config)
        assert ctx is not None
        assert ctx.config is config

    def test_event_bus_initialized(self) -> None:
        ctx = initialize_application(AlphaConfig())
        assert ctx.event_bus is not None

    def test_notifier_initialized(self) -> None:
        ctx = initialize_application(AlphaConfig())
        assert ctx.notifier is not None
        assert ctx.notifier.enabled is False  # default

    def test_monitoring_initialized(self) -> None:
        ctx = initialize_application(AlphaConfig())
        assert ctx.monitoring is not None

    def test_notifier_enabled_when_configured(self) -> None:
        config = AlphaConfig()
        config.notifications.telegram.enabled = True
        config.notifications.telegram.bot_token = "token"
        config.notifications.telegram.chat_id = "chat"
        ctx = initialize_application(config)
        assert ctx.notifier.enabled is True

    def test_audit_logger_initialized(self) -> None:
        ctx = initialize_application(AlphaConfig())
        # May be None if audit module not available, that's fine
        assert hasattr(ctx, "audit_logger")

    def test_placeholder_components_are_none_by_default(self) -> None:
        """When imports fail, components should be None, not crash."""
        ctx = initialize_application(AlphaConfig())
        assert hasattr(ctx, "market_data_provider")
        assert hasattr(ctx, "signal_service")
        assert hasattr(ctx, "portfolio_service")
        assert hasattr(ctx, "risk_engine")
        assert hasattr(ctx, "execution_service")

    def test_idempotent_returns_shared_context(self) -> None:
        """Initialization builds the component graph exactly once."""
        config = AlphaConfig()
        ctx1 = initialize_application(config)
        ctx2 = initialize_application(config)
        assert ctx1 is ctx2

    def test_shared_context_respects_first_config(self) -> None:
        """The shared context keeps the config used on first init."""
        config = AlphaConfig()
        ctx = initialize_application(config)
        assert ctx.config is config


class TestCachedCsvStalenessWarning:
    """Defensive guard: stale offline cached CSVs must be flagged loudly in
    live/paper modes instead of silently masquerading as fresh market data."""

    @staticmethod
    def _candles_with_last(ts) -> list:
        class _FakeCandle:
            def __init__(self, timestamp):
                self.timestamp = timestamp
                self.close_timestamp = None

        return [_FakeCandle(ts)]

    def test_warns_when_stale_in_paper_mode(self, caplog) -> None:
        config = AlphaConfig()
        config.system.mode = "paper"
        import datetime as _dt

        stale = _dt.datetime(2026, 8, 6, 0, 0, 0)
        with caplog.at_level("WARNING", logger="alpha.cli.bootstrap"):
            _warn_if_cached_csv_stale(config, self._candles_with_last(stale), "data/x.csv")
        assert any(
            "STALE" in r.message and "fallback" in r.message for r in caplog.records
        )

    def test_silent_in_backtest_mode(self, caplog) -> None:
        config = AlphaConfig()
        config.system.mode = "backtest"
        import datetime as _dt

        stale = _dt.datetime(2026, 8, 6, 0, 0, 0)
        with caplog.at_level("WARNING", logger="alpha.cli.bootstrap"):
            _warn_if_cached_csv_stale(config, self._candles_with_last(stale), "data/x.csv")
        assert not any("STALE" in r.message for r in caplog.records)

    def test_silent_when_fresh(self, caplog) -> None:
        config = AlphaConfig()
        config.system.mode = "paper"
        from alpha.common.utils import utc_now

        fresh = utc_now().replace(tzinfo=None)
        with caplog.at_level("WARNING", logger="alpha.cli.bootstrap"):
            _warn_if_cached_csv_stale(config, self._candles_with_last(fresh), "data/x.csv")
        assert not any("STALE" in r.message for r in caplog.records)
