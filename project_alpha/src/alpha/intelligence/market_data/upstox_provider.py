"""Upstox market data provider (fallback / secondary).

Implements the ``MarketDataProvider`` interface using the Upstox REST API
via the ``upstox-python-sdk``.  This provider is designed as a secondary /
fallback source for market data when the primary Angel One provider is
unavailable or rate-limited.

Key design notes:
- The Upstox SDK is synchronous; all calls are wrapped in
  ``asyncio.to_thread()`` to satisfy the async provider interface.
- Candle intervals not natively supported by Upstox (5m, 15m) are
  aggregated from 1-minute candles.
- Authentication uses the read-only Upstox Analytics Token
  (long-lived, ~1 year) — no daily OAuth refresh is required.
- WebSocket streaming is not implemented — the fallback provider is used
  only for REST-based historical candle and quote data.
"""

from __future__ import annotations

import asyncio
import datetime
from collections.abc import AsyncIterator
from typing import Any

from alpha.common.errors import ConfigError
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.intelligence.market_data.exceptions import (
    InstrumentNotFoundError,
    ProviderConnectionError,
)
from alpha.intelligence.market_data.instrument_mapper import (
    _UPSTOX_INTERVAL_MAP,
    InstrumentMapper,
)
from alpha.intelligence.market_data.models import Candle, Quote, Tick, TimeFrame
from alpha.intelligence.market_data.provider import (
    HistoricalCandleRequest,
    MarketDataProvider,
)

logger = get_logger(__name__)


def _upstox_bearer_token(config: AlphaConfig) -> str:
    """Resolve the Upstox credential used for market-data requests.

    The Analytics Token is the preferred read-only market-data credential
    (no daily refresh). The legacy daily OAuth ``access_token`` is used only
    as a fallback for backward compatibility.
    """
    uc = config.upstox
    return uc.analytics_token or uc.access_token


def _build_upstox_config(config: AlphaConfig) -> Any:
    """Build an upstox_client Configuration with the Bearer credential.

    The SDK sends ``Authorization: Bearer <token>`` for market-data GET
    requests; both the Analytics Token and the daily access token are used
    the same way.
    """
    from upstox_client.configuration import Configuration

    uc = config.upstox
    cfg = Configuration()
    cfg.access_token = _upstox_bearer_token(config)
    cfg.api_key = {"apiKey": uc.api_key}
    return cfg


def _build_api_client(config: AlphaConfig) -> Any:
    """Build an upstox_client ApiClient."""
    from upstox_client import ApiClient

    return ApiClient(configuration=_build_upstox_config(config))


class UpstoxMarketDataProvider(MarketDataProvider):
    """Upstox REST market data provider.

    Provides historical candle data and LTP quotes via the Upstox v2 API.
    WebSocket tick streaming is not supported (raises ``ProviderConnectionError``).

    The provider authenticates lazily using the pre-configured access token.
    """

    def __init__(
        self,
        config: AlphaConfig,
        instrument_mapper: InstrumentMapper | None = None,
    ) -> None:
        self._config = config
        self._mapper = instrument_mapper or InstrumentMapper()
        self._api_client: Any = None
        self._history_api: Any = None
        self._market_quote_api: Any = None
        self._authenticated = False
        self._last_error: str | None = None

    def _ensure_apis(self) -> None:
        """Lazily create the SDK API objects."""
        if self._api_client is not None:
            return
        if not _upstox_bearer_token(self._config):
            raise ConfigError(
                "Upstox market-data fallback requires an Analytics Token: "
                "set UPSTOX_ANALYTICS_TOKEN (or legacy UPSTOX_ACCESS_TOKEN) "
                "in the environment"
            )
        self._api_client = _build_api_client(self._config)
        from upstox_client.api import HistoryApi, MarketQuoteApi

        self._history_api = HistoryApi(api_client=self._api_client)
        self._market_quote_api = MarketQuoteApi(api_client=self._api_client)
        self._authenticated = True

    # ------------------------------------------------------------------
    # MarketDataProvider interface
    # ------------------------------------------------------------------

    async def get_historical_candles(
        self, request: HistoricalCandleRequest
    ) -> list[Candle]:
        self._ensure_apis()
        upstox_key = self._mapper.to_upstox(request.instrument)
        if upstox_key is None:
            raise InstrumentNotFoundError(
                f"No Upstox mapping for instrument: {request.instrument}"
            )

        interval = _UPSTOX_INTERVAL_MAP.get(request.interval.value, "day")
        from_date = request.from_date.strftime("%Y-%m-%d")
        to_date = request.to_date.strftime("%Y-%m-%d")

        logger.info(
            "Fetching Upstox candles",
            instrument=request.instrument,
            upstox_key=upstox_key,
            interval=interval,
            from_date=from_date,
            to_date=to_date,
        )

        try:
            response = await asyncio.to_thread(
                self._history_api.get_historical_candle_data1,
                instrument_key=upstox_key,
                interval=interval,
                to_date=to_date,
                from_date=from_date,
                api_version="2.0",
            )
        except Exception as exc:
            self._last_error = str(exc)
            raise ProviderConnectionError(
                f"Upstox candle fetch failed for {request.instrument}: {exc}"
            ) from exc

        if not hasattr(response, "status") or response.status != "success":
            if hasattr(response, "errors"):
                msg = getattr(response, "errors", "unknown error")
            else:
                msg = "unknown error"
            self._last_error = msg
            raise ProviderConnectionError(
                f"Upstox candle fetch error for {request.instrument}: {msg}"
            )

        raw_candles = self._extract_candles(response)
        candles = self._parse_candles(
            raw_candles, request.instrument, request.interval.value
        )

        if not candles:
            self._last_error = "empty response"
            raise ProviderConnectionError(
                f"Upstox returned no candles for {request.instrument}"
            )

        candles.sort(key=lambda c: c.timestamp)
        logger.info(
            "Upstox candles fetched",
            instrument=request.instrument,
            count=len(candles),
        )
        return candles

    async def get_latest_quote(
        self, instrument: str, exchange: str = "NSE"
    ) -> Quote | None:
        self._ensure_apis()
        upstox_key = self._mapper.to_upstox(instrument)
        if upstox_key is None:
            logger.warning("No Upstox mapping for quote", instrument=instrument)
            return None

        try:
            response = await asyncio.to_thread(
                self._market_quote_api.ltp,
                symbol=upstox_key,
                api_version="2.0",
            )
        except Exception as exc:
            self._last_error = str(exc)
            raise ProviderConnectionError(
                f"Upstox LTP failed for {instrument}: {exc}"
            ) from exc

        if not hasattr(response, "status") or response.status != "success":
            return None

        data = getattr(response, "data", None)
        if data is None or not isinstance(data, dict):
            return None

        symbol_data = data.get(upstox_key)
        if symbol_data is None:
            return None

        ltp = getattr(symbol_data, "last_price", None)
        if ltp is None:
            return None

        return Quote(
            instrument=instrument,
            bid_price=float(ltp),
            ask_price=float(ltp),
            bid_quantity=0,
            ask_quantity=0,
            timestamp=datetime.datetime.utcnow(),
        )

    async def subscribe_ticks(
        self, instruments: list[str], exchange: str = "NSE"
    ) -> AsyncIterator[Tick]:
        raise ProviderConnectionError(
            "Upstox tick streaming not implemented — "
            "use the Upstox provider only for historical candles and quotes"
        )

    async def unsubscribe_ticks(
        self, instruments: list[str], exchange: str = "NSE"
    ) -> None:
        pass

    async def health_check(self) -> bool:
        try:
            self._ensure_apis()
            upstox_key = self._mapper.to_upstox("NIFTY")
            if upstox_key is None:
                return False
            response = await asyncio.to_thread(
                self._market_quote_api.ltp,
                symbol=upstox_key,
                api_version="2.0",
            )
            return hasattr(response, "status") and response.status == "success"
        except Exception as exc:
            self._last_error = str(exc)
            logger.warning("Upstox health check failed", error=str(exc))
            return False

    @property
    def last_error(self) -> str | None:
        return self._last_error

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_candles(response: Any) -> list[Any]:
        """Extract the raw candle list from the Upstox response."""
        data = getattr(response, "data", None)
        if data is None:
            return []
        candles_obj = getattr(data, "candles", None)
        if candles_obj is None and isinstance(data, dict):
            candles_obj = data.get("candles")
        if candles_obj is None:
            return []
        if isinstance(candles_obj, list):
            return candles_obj
        return []

    @staticmethod
    def _parse_candle_row(row: Any, instrument: str, interval_value: str) -> Candle | None:
        """Parse a single Upstox candle row into our Candle model.

        Upstox candle format: [timestamp, open, high, low, close, volume, ...]
        The timestamp is an ISO string like "2024-01-15T09:15:00+05:30".
        """
        if not isinstance(row, (list, tuple)) or len(row) < 5:
            return None
        try:
            ts_raw = row[0]
            if isinstance(ts_raw, str):
                ts = datetime.datetime.fromisoformat(ts_raw.replace("Z", "+00:00"))
                if ts.tzinfo is not None:
                    ts = ts.astimezone(datetime.timezone.utc).replace(tzinfo=None)
            elif isinstance(ts_raw, (int, float)):
                ts = datetime.datetime.utcfromtimestamp(ts_raw)
            else:
                return None

            return Candle(
                instrument=instrument,
                interval=TimeFrame(interval_value),
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=int(float(row[5])) if len(row) > 5 and row[5] is not None else 0,
                timestamp=ts,
                is_complete=True,
            )
        except (TypeError, ValueError, IndexError):
            logger.warning("Skipping malformed Upstox candle row", row=row)
            return None

    def _parse_candles(
        self,
        raw_rows: list[Any],
        instrument: str,
        interval_value: str,
    ) -> list[Candle]:
        """Parse all raw candle rows, with optional aggregation for non-native intervals."""
        parsed: list[Candle] = []
        for row in raw_rows:
            candle = self._parse_candle_row(row, instrument, interval_value)
            if candle is not None:
                parsed.append(candle)

        if not self._mapper.needs_aggregation(interval_value):
            return parsed

        return self._aggregate_candles(parsed, interval_value)

    @staticmethod
    def _aggregate_candles(
        candles: list[Candle], interval_value: str
    ) -> list[Candle]:
        """Aggregate1m candles into larger intervals (5m, 15m, 1h)."""
        from alpha.intelligence.market_data.instrument_mapper import InstrumentMapper

        factor = InstrumentMapper.aggregate_factor(interval_value)
        if factor <= 1:
            return candles

        aggregated: list[Candle] = []
        bucket: list[Candle] = []

        for candle in candles:
            bucket.append(candle)
            if len(bucket) >= factor:
                agg = Candle(
                    instrument=bucket[0].instrument,
                    interval=TimeFrame(interval_value),
                    open=bucket[0].open,
                    high=max(c.high for c in bucket),
                    low=min(c.low for c in bucket),
                    close=bucket[-1].close,
                    volume=sum(c.volume for c in bucket),
                    timestamp=bucket[0].timestamp,
                    is_complete=True,
                )
                aggregated.append(agg)
                bucket = []

        return aggregated
