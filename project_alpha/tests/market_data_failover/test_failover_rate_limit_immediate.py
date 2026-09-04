"""Regression tests: Angel One rate-limit triggers IMMEDIATE Upstox failover.

Root cause fix: a single Angel One RATE-LIMIT error must immediately switch to
the configured Upstox secondary provider (previously it required N consecutive
rate-limits via ``rate_limit_threshold``).  Generic transient failures keep the
existing threshold semantics.

Scenarios:
a. First Angel One rate-limit → Upstox called immediately
b. Upstox returns a successful candle
c. First rate-limit does NOT raise / does NOT surface MARKET DATA UNAVAILABLE
d. Angel One normal transient error retains existing threshold behaviour
e. Upstox failure remains fail-closed (secondary failure re-raises / no trade)
f. Repeated rate-limit does not cause provider thrashing
g. Primary recovery still works (cooldown → health check → switch back)
"""

from __future__ import annotations

import datetime
from typing import Any

import pytest

from alpha.infrastructure.config.models import (
    AlphaConfig,
    AngelOneConfig,
    FailoverConfig,
    UpstoxConfig,
)
from alpha.intelligence.market_data.exceptions import ProviderConnectionError
from alpha.intelligence.market_data.failover_provider import (
    FailoverMarketDataProvider,
    ProviderState,
)
from alpha.intelligence.market_data.models import Candle
from alpha.intelligence.market_data.provider import (
    HistoricalCandleRequest,
    MarketDataProvider,
)

# Default threshold mirrors production config/base.yaml (rate_limit_threshold=3).
_DEFAULT_RATE_LIMIT_THRESHOLD = 3


# ---------------------------------------------------------------------------
# Helpers (mirror tests/market_data_failover/test_failover.py conventions)
# ---------------------------------------------------------------------------

def _make_config(
    failover_enabled: bool = True,
    upstox_enabled: bool = True,
    rate_limit_threshold: int = _DEFAULT_RATE_LIMIT_THRESHOLD,
    failure_threshold: int = _DEFAULT_RATE_LIMIT_THRESHOLD,
    cooldown_seconds: float = 30.0,
    recovery_check_seconds: float = 15.0,
    max_cooldown_seconds: float = 300.0,
) -> AlphaConfig:
    return AlphaConfig(
        angel_one=AngelOneConfig(
            api_key="test_key",
            client_code="test_client",
            password="test_pass",
        ),
        upstox=UpstoxConfig(
            api_key="test_upstox_key",
            api_secret="test_upstox_secret",
            access_token="test_upstox_token",
            enabled=upstox_enabled,
        ),
        failover=FailoverConfig(
            enabled=failover_enabled,
            auto_market_data_failover=True,
            auto_order_failover=False,
            rate_limit_threshold=rate_limit_threshold,
            failure_threshold=failure_threshold,
            cooldown_seconds=cooldown_seconds,
            recovery_check_seconds=recovery_check_seconds,
            max_cooldown_seconds=max_cooldown_seconds,
        ),
    )


class _MockProvider(MarketDataProvider):
    """Mock provider — configurable behaviour."""

    def __init__(
        self,
        candles: list[Candle] | None = None,
        quote: Any = None,
        health_ok: bool = True,
        raise_error: Exception | None = None,
        label: str = "mock",
    ) -> None:
        self._candles = candles or []
        self._quote = quote
        self._health_ok = health_ok
        self._raise_error = raise_error
        self._label = label
        self.call_count = 0

    async def get_historical_candles(
        self, request: HistoricalCandleRequest
    ) -> list[Candle]:
        self.call_count += 1
        if self._raise_error is not None:
            raise self._raise_error
        return list(self._candles)

    async def get_latest_quote(
        self, instrument: str, exchange: str = "NSE"
    ) -> Any:
        self.call_count += 1
        if self._raise_error is not None:
            raise self._raise_error
        return self._quote

    async def subscribe_ticks(
        self, instruments: list[str], exchange: str = "NSE"
    ) -> Any:
        raise ProviderConnectionError("Not implemented in mock")

    async def unsubscribe_ticks(
        self, instruments: list[str], exchange: str = "NSE"
    ) -> None:
        pass

    async def health_check(self) -> bool:
        return self._health_ok


def _candle(
    instrument: str = "NIFTY",
    ts: datetime.datetime | None = None,
    close: float = 24010.0,
) -> Candle:
    return Candle(
        instrument=instrument,
        interval="5m",
        open=24000.0,
        high=24020.0,
        low=23990.0,
        close=close,
        volume=1000,
        timestamp=ts or datetime.datetime(2024, 1, 15, 9, 15, 0, tzinfo=datetime.timezone.utc),
        is_complete=True,
    )


def _request() -> HistoricalCandleRequest:
    return HistoricalCandleRequest(
        instrument="NIFTY",
        interval="5m",
        from_date=datetime.datetime(2024, 1, 15, 9, 15, tzinfo=datetime.timezone.utc),
        to_date=datetime.datetime(2024, 1, 15, 15, 30, tzinfo=datetime.timezone.utc),
    )


# ---------------------------------------------------------------------------
# a+b+c. First rate-limit → immediate Upstox; candle returned; no unavailable
# ---------------------------------------------------------------------------

class TestFirstRateLimitImmediateFailover:
    @pytest.mark.asyncio
    async def test_first_rate_limit_fails_over_to_upstox_immediately(self) -> None:
        """Even with rate_limit_threshold=3, the FIRST rate-limit switches."""
        primary = _MockProvider(
            raise_error=ProviderConnectionError("Access denied because of exceeding access rate"),
            label="angel",
        )
        upstox_candle = _candle(close=24100.0)
        secondary = _MockProvider(candles=[upstox_candle], label="upstox")
        config = _make_config(rate_limit_threshold=3)
        fp = FailoverMarketDataProvider(primary, secondary, config)

        result = await fp.get_historical_candles(_request())

        assert secondary.call_count == 1
        assert primary.call_count == 1
        assert len(result) == 1
        assert result[0].close == 24100.0
        assert fp.state == ProviderState.FALLBACK_ACTIVE
        assert fp.active_provider_label == "secondary"

    @pytest.mark.asyncio
    async def test_cooldown_message_rate_limit_fails_over(self) -> None:
        """Angel One internal cooldown message also triggers immediate failover."""
        primary = _MockProvider(
            raise_error=ProviderConnectionError("Angel One rate-limited; retry in 58s"),
            label="angel",
        )
        secondary = _MockProvider(candles=[_candle()], label="upstox")
        fp = FailoverMarketDataProvider(primary, secondary, _make_config(rate_limit_threshold=3))

        result = await fp.get_historical_candles(_request())

        assert secondary.call_count == 1
        assert len(result) == 1
        assert fp.state == ProviderState.FALLBACK_ACTIVE

    @pytest.mark.asyncio
    async def test_first_rate_limit_does_not_surface_unavailable(self) -> None:
        """A first rate-limit must NOT raise / must NOT cause MARKET DATA
        UNAVAILABLE — data is returned from the secondary instead."""
        primary = _MockProvider(
            raise_error=ProviderConnectionError("exceeding access rate"),
            label="angel",
        )
        secondary = _MockProvider(candles=[_candle()], label="upstox")
        fp = FailoverMarketDataProvider(primary, secondary, _make_config(rate_limit_threshold=3))

        result = await fp.get_historical_candles(_request())

        assert result is not None
        assert len(result) == 1
        assert fp.active_provider_label == "secondary"


# ---------------------------------------------------------------------------
# d. Transient (non rate-limit) errors retain the existing threshold behaviour
# ---------------------------------------------------------------------------

class TestTransientErrorKeepsThreshold:
    @pytest.mark.asyncio
    async def test_first_transient_does_not_fail_over_when_threshold_gt_1(self) -> None:
        """A generic (non rate-limit) transient error must still wait for
        failure_threshold before switching (unchanged semantics)."""
        primary = _MockProvider(
            raise_error=ProviderConnectionError("connection reset by peer"),
            label="angel",
        )
        secondary = _MockProvider(candles=[_candle()], label="upstox")
        config = _make_config(failure_threshold=3, rate_limit_threshold=1)
        fp = FailoverMarketDataProvider(primary, secondary, config)

        with pytest.raises(ProviderConnectionError):
            await fp.get_historical_candles(_request())

        assert secondary.call_count == 0
        assert fp.state == ProviderState.PRIMARY_HEALTHY
        assert fp.active_provider_label == "primary"

    @pytest.mark.asyncio
    async def test_transient_fails_over_after_threshold_reached(self) -> None:
        primary = _MockProvider(
            raise_error=ProviderConnectionError("connection reset by peer"),
            label="angel",
        )
        secondary = _MockProvider(candles=[_candle()], label="upstox")
        config = _make_config(failure_threshold=2, rate_limit_threshold=1)
        fp = FailoverMarketDataProvider(primary, secondary, config)

        with pytest.raises(ProviderConnectionError):
            await fp.get_historical_candles(_request())
        result = await fp.get_historical_candles(_request())

        assert secondary.call_count == 1
        assert len(result) == 1
        assert fp.state == ProviderState.FALLBACK_ACTIVE


# ---------------------------------------------------------------------------
# e. Upstox failure remains fail-closed
# ---------------------------------------------------------------------------

class TestUpstoxFailureFailClosed:
    @pytest.mark.asyncio
    async def test_secondary_failure_raises_after_failover(self) -> None:
        """Rate-limit switches to Upstox; if Upstox also fails → raise (no data)."""
        primary = _MockProvider(
            raise_error=ProviderConnectionError("exceeding access rate"),
            label="angel",
        )
        secondary = _MockProvider(
            raise_error=ProviderConnectionError("Upstox candle fetch failed"),
            label="upstox",
        )
        fp = FailoverMarketDataProvider(primary, secondary, _make_config(rate_limit_threshold=3))

        with pytest.raises(ProviderConnectionError):
            await fp.get_historical_candles(_request())

        assert secondary.call_count == 1


# ---------------------------------------------------------------------------
# f. Repeated rate-limit does not cause thrashing
# ---------------------------------------------------------------------------

class TestNoThrashing:
    @pytest.mark.asyncio
    async def test_repeated_rate_limit_keeps_secondary_active(self) -> None:
        primary = _MockProvider(
            raise_error=ProviderConnectionError("exceeding access rate"),
            label="angel",
        )
        secondary = _MockProvider(candles=[_candle()], label="upstox")
        config = _make_config(rate_limit_threshold=3)
        fp = FailoverMarketDataProvider(primary, secondary, config)

        for _ in range(5):
            result = await fp.get_historical_candles(_request())
            assert len(result) == 1

        # Must remain on secondary the whole time (no flip-flopping).
        assert fp.state == ProviderState.FALLBACK_ACTIVE
        assert fp.active_provider_label == "secondary"
        assert fp.total_failover_count == 1


# ---------------------------------------------------------------------------
# g. Primary recovery still works
# ---------------------------------------------------------------------------

class TestPrimaryRecoveryStillWorks:
    @pytest.mark.asyncio
    async def test_recovery_back_to_primary(self) -> None:
        primary_fail = _MockProvider(
            raise_error=ProviderConnectionError("exceeding access rate"),
            health_ok=False,
            label="angel_fail",
        )
        primary_healthy = _MockProvider(
            candles=[_candle(close=24050.0)], health_ok=True, label="angel_recovered"
        )
        secondary = _MockProvider(candles=[_candle(close=24100.0)], label="upstox")
        config = _make_config(rate_limit_threshold=3)
        fp = FailoverMarketDataProvider(primary_fail, secondary, config)

        # First rate-limit triggers immediate failover to Upstox.
        result = await fp.get_historical_candles(_request())
        assert result[0].close == 24100.0
        assert fp.state == ProviderState.FALLBACK_ACTIVE
        assert fp.active_provider_label == "secondary"

        # Swap in a healthy primary and force the recovery check.
        fp._primary = primary_healthy
        recovered = await fp._check_primary_recovery()

        assert recovered is True
        assert fp.state == ProviderState.PRIMARY_HEALTHY
        assert fp.active_provider_label == "primary"

        result = await fp.get_historical_candles(_request())
        assert result[0].close == 24050.0
        assert primary_healthy.call_count == 1
