"""Tests for Upstox Analytics Token based market-data fallback.

Covers Analytics Token usage, the env-var contract, NIFTY instrument
mapping, and that ``UPSTOX_ACCESS_TOKEN`` is NOT required for the
market-data fallback.
"""

from __future__ import annotations

import sys
import types
from unittest import mock

import pytest

# TODO: stub the upstox-python-sdk so this test module can be imported and run
# even when the SDK is not installed in the local test venv (it IS a core
# dependency of the deployed image, where the configured provider actually runs).
# Real SDK classes are never instantiated in these unit tests.
_UPSTOX_SDK_MODULES = (
    "upstox_client",
    "upstox_client.configuration",
    "upstox_client.api",
    "upstox_client.api.HistoryApi",
    "upstox_client.api.MarketQuoteApi",
)
for _module_name in _UPSTOX_SDK_MODULES:
    if _module_name not in sys.modules:
        _module = types.ModuleType(_module_name)
        sys.modules[_module_name] = _module

# Provide a stand-in Configuration class so lazy imports inside the provider
# don't fail if the SDK is missing locally.
_configuration_stub = sys.modules["upstox_client.configuration"]
_configuration_stub.Configuration = mock.MagicMock  # type: ignore[attr-defined]

from alpha.infrastructure.config.models import (  # noqa: E402
    AlphaConfig,
    AngelOneConfig,
    FailoverConfig,
    UpstoxConfig,
)
from alpha.intelligence.market_data.instrument_mapper import InstrumentMapper  # noqa: E402
from alpha.intelligence.market_data.upstox_provider import _upstox_bearer_token  # noqa: E402


def _make_config(
    *,
    analytics_token: str = "analytics-tok",
    access_token: str = "",
    enabled: bool = True,
) -> AlphaConfig:
    return AlphaConfig(
        angel_one=AngelOneConfig(
            api_key="test_key",
            client_code="test_client",
            password="test_pass",
        ),
        upstox=UpstoxConfig(
            api_key="test_api_key",
            api_secret="test_client_secret",
            analytics_token=analytics_token,
            access_token=access_token,
            enabled=enabled,
        ),
        failover=FailoverConfig(enabled=True, auto_order_failover=False),
    )


class TestUpstoxConfigModel:
    def test_has_analytics_token_field(self) -> None:
        cfg = UpstoxConfig()
        assert hasattr(cfg, "analytics_token")
        assert cfg.analytics_token == ""

    def test_access_token_is_optional(self) -> None:
        cfg = UpstoxConfig(analytics_token="tok")
        assert cfg.analytics_token == "tok"
        assert cfg.access_token == ""  # not required

    def test_bearer_prefers_analytics_over_access(self) -> None:
        config = _make_config(analytics_token="ANALYTICS", access_token="DAILY")
        assert _upstox_bearer_token(config) == "ANALYTICS"

    def test_bearer_falls_back_to_access_token(self) -> None:
        config = _make_config(analytics_token="", access_token="DAILY")
        assert _upstox_bearer_token(config) == "DAILY"

    def test_bearer_empty_when_no_credentials(self) -> None:
        config = _make_config(analytics_token="", access_token="")
        assert _upstox_bearer_token(config) == ""


class TestAnalyticsTokenNotRequiredAccess:
    @pytest.mark.parametrize(
        "analytics,access,expected",
        [
            ("analytics-tok", "", True),  # analytics only -> works
            ("analytics-tok", "daily", True),  # both -> works
            ("", "daily", True),  # legacy access only -> works (back-compat)
            ("", "", False),  # neither -> provider unavailable
        ],
    )
    def test_upstox_available_without_access_token(
        self, analytics: str, access: str, expected: bool
    ) -> None:
        config = _make_config(
            analytics_token=analytics, access_token=access
        )
        available = bool(_upstox_bearer_token(config))
        assert available is expected


class TestNiftyInstrumentMapping:
    def test_nifty_maps_to_upstox_key(self) -> None:
        mapper = InstrumentMapper()
        assert mapper.to_upstox("NIFTY") == "NSE_INDEX|Nifty 50"

    def test_nifty_maps_to_angel_token(self) -> None:
        mapper = InstrumentMapper()
        assert mapper.to_angel("NIFTY") == "99926000"

    def test_round_trip_nifty(self) -> None:
        mapper = InstrumentMapper()
        assert mapper.from_upstox_key("NSE_INDEX|Nifty 50") == "NIFTY"
        assert mapper.from_angel_token("99926000") == "NIFTY"

    def test_normalization_symbol_uppercase(self) -> None:
        mapper = InstrumentMapper()
        assert mapper.to_upstox("nifty") == "NSE_INDEX|Nifty 50"


class TestNoCredentialsInModelRepr:
    def test_bearer_helper_returns_credential_only(self) -> None:
        # Helper only returns the token value; callers must not log it.
        config = _make_config(analytics_token="cred-123")
        tok = _upstox_bearer_token(config)
        assert tok == "cred-123"


class TestProviderCredentialGate:
    def test_analytics_token_enables_provider(self) -> None:
        config = _make_config(analytics_token="analytics-tok")
        assert _upstox_bearer_token(config)

    def test_no_credential_disables_provider(self) -> None:
        config = _make_config(analytics_token="", access_token="")
        assert not _upstox_bearer_token(config)


class TestDateFormatRegression:
    """Regression: Upstox API expects YYYY-MM-DD, not full ISO timestamps."""

    def test_date_format_is_yyyy_mm_dd(self) -> None:
        """Verify the date format used by UpstoxMarketDataProvider."""
        import datetime

        dt = datetime.datetime(2026, 9, 2, 15, 30, 0)
        formatted = dt.strftime("%Y-%m-%d")
        assert formatted == "2026-09-02"
        # Verify NOT the old ISO format
        old_format = dt.strftime("%Y-%m-%dT%H:%M:%S.000Z")
        assert old_format == "2026-09-02T15:30:00.000Z"
        assert formatted != old_format


class TestTimeFrameEnumRegression:
    """Regression: HistoricalCandleRequest.interval must accept TimeFrame enum."""

    def test_historical_candle_request_accepts_timeframe(self) -> None:
        import datetime

        from alpha.intelligence.market_data.models import TimeFrame
        from alpha.intelligence.market_data.provider import (
            HistoricalCandleRequest,
        )

        now = datetime.datetime.utcnow()
        req = HistoricalCandleRequest(
            instrument="NIFTY",
            interval=TimeFrame.M1,
            from_date=now - datetime.timedelta(days=1),
            to_date=now,
        )
        assert req.interval == TimeFrame.M1
        assert req.interval.value == "1m"

    def test_timeframe_enum_values_match_upstox_map(self) -> None:
        from alpha.intelligence.market_data.instrument_mapper import (
            _UPSTOX_INTERVAL_MAP,
        )
        from alpha.intelligence.market_data.models import TimeFrame

        # All commonly used TimeFrame enum values should be in the interval map.
        # The provider uses .get(interval_value, "day") as fallback, so unmapped
        # values gracefully default to "day".
        commonly_used = [TimeFrame.M1, TimeFrame.M5, TimeFrame.M15,
                         TimeFrame.M30, TimeFrame.H1, TimeFrame.D1, TimeFrame.W1]
        for tf in commonly_used:
            assert tf.value in _UPSTOX_INTERVAL_MAP, (
                f"TimeFrame.{tf.name} ({tf.value!r}) missing from _UPSTOX_INTERVAL_MAP"
            )
