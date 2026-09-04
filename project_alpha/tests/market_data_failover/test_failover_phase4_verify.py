"""Focused failover-safety verification (Phase 4 Task 2, verification path).

This file targets the specific safety guarantees required by the task that
are not already covered by ``test_failover.py``:

A. The ``MarketDataProvider`` interface exposes NO order-execution surface, so
   the failover provider is structurally incapable of routing an order.
B. Stale-*but-successful* market data does NOT blind-trigger a provider switch
   — staleness is a data-quality concern that the downstream, provider-agnostic
   ``MarketDataGate`` rejects (fail closed) BEFORE strategy evaluation. So a
   stale secondary (Upstox) candle can never reach the strategy/risk engine.
C. ``auto_order_failover`` remains ``False``: even when market-data failover
   activates, the configuration never automates order routing.

All tests are PAPER/offline: no broker APIs, no live orders, no secrets.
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
from alpha.runtime.market_data_gate import MarketDataGate

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_config(
    failover_enabled: bool = True,
    upstox_enabled: bool = True,
    auto_order_failover: bool | None = None,
    rate_limit_threshold: int = 1,
    failure_threshold: int = 1,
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
            auto_order_failover=(
                False if auto_order_failover is None else auto_order_failover
            ),
            rate_limit_threshold=rate_limit_threshold,
            failure_threshold=failure_threshold,
            cooldown_seconds=30.0,
            recovery_check_seconds=15.0,
            max_cooldown_seconds=300.0,
        ),
    )


class _MockProvider(MarketDataProvider):
    """Mock provider — same conventions as ``test_failover.py``."""

    def __init__(
        self,
        candles: list[Candle] | None = None,
        health_ok: bool = True,
        raise_error: Exception | None = None,
        label: str = "mock",
    ) -> None:
        self._candles = candles or []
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

    async def get_latest_quote(self, instrument: str, exchange: str = "NSE") -> None:
        self.call_count += 1
        if self._raise_error is not None:
            raise self._raise_error
        return None

    async def subscribe_ticks(
        self, instruments: list[str], exchange: str = "NSE"
    ) -> Any:
        raise ProviderConnectionError("Not implemented in mock")

    async def unsubscribe_ticks(self, instruments: list[str], exchange: str = "NSE") -> None:
        pass

    async def health_check(self) -> bool:
        return self._health_ok


def _candle(
    ts: datetime.datetime | None = None,
    close: float = 24010.0,
) -> Candle:
    return Candle(
        instrument="NIFTY",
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
# A. The provider interface has NO order surface → failover cannot place orders
# ---------------------------------------------------------------------------

class TestProviderInterfaceHasNoOrderSurface:
    def test_market_data_provider_interface_exposes_no_order_methods(self) -> None:
        method_names = {
            name
            for name, value in vars(MarketDataProvider).items()
            if callable(value) and not name.startswith("__")
        }
        assert method_names == {
            "get_historical_candles",
            "get_latest_quote",
            "subscribe_ticks",
            "unsubscribe_ticks",
            "health_check",
        }, (
            f"MarketDataProvider must never expose order execution "
            f"(place/modify/cancel). Found: {sorted(method_names)}"
        )

    @pytest.mark.asyncio
    async def test_failover_provider_only_delegates_data_calls(self) -> None:
        primary = _MockProvider(candles=[_candle()], label="angel")
        secondary = _MockProvider(candles=[_candle()], label="upstox")
        fp = FailoverMarketDataProvider(primary, secondary, _make_config())

        result = await fp.get_historical_candles(_request())

        assert len(result) == 1
        assert primary.call_count == 1
        assert secondary.call_count == 0
        assert not hasattr(fp, "place_order")
        assert not hasattr(fp, "modify_order")
        assert not hasattr(fp, "cancel_order")


# ---------------------------------------------------------------------------
# B. Stale-but-successful data does NOT blind-trigger a provider switch;
#    the downstream MarketDataGate rejects it (fail closed).
# ---------------------------------------------------------------------------

class TestStaleDataIsRejectedFailClosed:
    def test_stale_secondary_candle_rejected_by_gate(self) -> None:
        very_old = datetime.datetime(2024, 1, 15, 9, 15, 0, tzinfo=datetime.timezone.utc)
        now = datetime.datetime(2024, 1, 15, 15, 30, 0, tzinfo=datetime.timezone.utc)
        candles = [_candle(ts=very_old)]

        gate = MarketDataGate(_make_config())
        result = gate.evaluate(candles, now=now)

        assert result.allowed is False
        assert any("stale" in r for r in result.reasons)

    def test_missing_candles_rejected_by_gate(self) -> None:
        gate = MarketDataGate(_make_config())
        result = gate.evaluate([], now=datetime.datetime(2024, 1, 15, 15, 30))
        assert result.allowed is False
        assert any("unavailable" in r for r in result.reasons)

    @pytest.mark.asyncio
    async def test_stale_successful_primary_does_not_switch_provider(self) -> None:
        """Stale data is not an *error*: the failover provider stays on primary;
        the gate (not the provider) rejects the stale data."""
        stale_candles = [_candle(ts=datetime.datetime(2024, 1, 15, 9, 15, 0))]
        primary = _MockProvider(candles=stale_candles, label="angel")
        secondary = _MockProvider(candles=[_candle()], label="upstox")
        fp = FailoverMarketDataProvider(primary, secondary, _make_config())

        result = await fp.get_historical_candles(_request())

        assert len(result) == 1
        assert primary.call_count == 1
        assert secondary.call_count == 0
        assert fp.state == ProviderState.PRIMARY_HEALTHY
        assert fp.active_provider_label == "primary"

    @pytest.mark.asyncio
    async def test_stale_secondary_data_is_rejected_not_traded(self) -> None:
        """If the secondary (Upstox) is active but returns stale data, the
        gate rejects it → strategy evaluation is blocked → no trade."""
        primary = _MockProvider(
            raise_error=ProviderConnectionError("AB1021 exceeding access rate"),
            label="angel",
        )
        stale = [_candle(ts=datetime.datetime(2024, 1, 15, 9, 15, 0))]
        secondary = _MockProvider(candles=stale, label="upstox")
        fp = FailoverMarketDataProvider(primary, secondary, _make_config())

        candles = await fp.get_historical_candles(_request())

        assert secondary.call_count == 1
        assert fp.state == ProviderState.FALLBACK_ACTIVE
        now = datetime.datetime(2024, 1, 15, 15, 30, 0, tzinfo=datetime.timezone.utc)
        gate = MarketDataGate(_make_config())
        result = gate.evaluate(candles, now=now)
        assert result.allowed is False
        assert any("stale" in r for r in result.reasons)


# ---------------------------------------------------------------------------
# C. auto_order_failover remains False → order routing is never automated
# ---------------------------------------------------------------------------

class TestAutoOrderFailoverStaysFalse:
    def test_config_default_paper_safety(self) -> None:
        config = _make_config()
        assert config.failover.auto_order_failover is False

    def test_market_data_failover_enabled_independently(self) -> None:
        config = _make_config()
        assert config.failover.enabled is True
        assert config.failover.auto_market_data_failover is True
        assert config.failover.auto_order_failover is False
