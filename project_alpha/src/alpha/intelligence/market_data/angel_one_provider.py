"""Angel One SmartAPI live market data provider.

Provides live market data through the Angel One SmartAPI REST and
WebSocket endpoints:

- ``get_historical_candles`` -> ``SmartConnect.getCandleData``
- ``get_latest_quote``       -> ``SmartConnect.getQuotes`` (falls back to ``getLTP``)
- ``subscribe_ticks``        -> ``SmartWebSocketV2`` streaming feed
- ``health_check``           -> authenticated session check

The provider authenticates lazily on first use using the credentials
from the ``angel_one`` config section.  Prices are returned in UTC-naive
datetimes to match the rest of the market data layer.
"""

from __future__ import annotations

import asyncio
import base64
import datetime
import json
import threading
import time
from collections.abc import AsyncIterator, Callable
from typing import Any

from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.intelligence.market_data.exceptions import (
    InstrumentNotFoundError,
    ProviderConnectionError,
)
from alpha.intelligence.market_data.models import Candle, Quote, Tick
from alpha.intelligence.market_data.provider import (
    HistoricalCandleRequest,
    MarketDataProvider,
)
from alpha.intelligence.market_data.session import MarketSession

logger = get_logger(__name__)

LOGIN_RETRY_COOLDOWN_SECONDS = 60.0
_JWT_EXPIRY_MARGIN_SECONDS = 300.0

# Cache window-bucket granularity: requests whose ``from_date``/``to_date``
# fall in the same 1-hour bucket share a cache entry, so the rolling 7-day
# window stays efficient while a genuinely different historical window never
# receives an incompatible cached response.
_CACHE_WINDOW_BUCKET_SECONDS = 3600


def _strip_bearer(token: str) -> str:
    """smartapi 1.5.5 returns jwtToken already prefixed with 'Bearer '.

    The client's _request adds 'Bearer ' again, so keep the raw token.
    """
    token = token.strip()
    if token.lower().startswith("bearer "):
        return token[7:]
    return token

_WS_URL = "wss://wsfeeds.angelone.in/smartapi-streaming-ws/v1.1/"
_WS_MODE = 2
_WS_PRICE_SCALE = 0.01

_DEFAULT_TOKENS: dict[str, str] = {
    "NIFTY": "99926000",
    "BANKNIFTY": "99926009",
    "SENSEX": "99919000",
    "INDIAVIX": "99926017",
}

_INTERVAL_MAP: dict[str, str] = {
    "1m": "ONE_MINUTE",
    "5m": "FIVE_MINUTE",
    "15m": "FIFTEEN_MINUTE",
    "30m": "THIRTY_MINUTE",
    "1h": "ONE_HOUR",
    "2h": "TWO_HOUR",
    "1d": "ONE_DAY",
    "1w": "ONE_WEEK",
}

_EXCHANGE_TYPES: dict[str, int] = {
    "NSE": 1,
    "BSE": 2,
    "NFO": 3,
    "BFO": 4,
    "MCX": 5,
    "CDS": 7,
}


# ------------------------------------------------------------------
# Shared global rate limiter for ALL Angel One SmartAPI REST calls
# ------------------------------------------------------------------

class SharedSmartApiRateLimiter:
    """Global, shared rate limiter for ALL Angel One SmartAPI REST calls.

    Ensures that every component (market data provider, broker adapter,
    health checks, etc.) shares the same pacing clock and rate-limit
    cooldown state.  Per-event-loop asyncio locks serialize concurrent
    callers so the effective call rate never exceeds the configured
    ``min_interval_seconds``.

    Usage::

        limiter = SharedSmartApiRateLimiter(min_interval_seconds=2.0)
        # ... pass to both provider and broker adapter ...
        await limiter.throttle("getCandleData")
        try:
            result = smartapi.getCandleData(...)
        finally:
            limiter.mark_call_completed()
    """

    def __init__(
        self,
        min_interval_seconds: float = 2.0,
        max_wait_seconds: float = 30.0,
        rate_limit_backoff_seconds: float = 5.0,
        rate_limit_backoff_max_seconds: float = 120.0,
    ) -> None:
        self._min_interval = min_interval_seconds
        self._max_wait = max_wait_seconds
        self._backoff_base = rate_limit_backoff_seconds
        self._backoff_cap = rate_limit_backoff_max_seconds

        self._last_api_call_at: float | None = None
        self._rate_limit_until: float | None = None
        self._rate_limit_hits: int = 0

        self._api_locks: dict[int, asyncio.Lock] = {}

    def _api_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        return self._api_locks.setdefault(id(loop), asyncio.Lock())

    # ------------------------------------------------------------------
    # Pacing
    # ------------------------------------------------------------------

    async def throttle(self, label: str) -> None:
        """Enforce minimum interval between API calls, respecting cooldown."""
        if self._in_cooldown():
            remaining = self._rate_limit_remaining()
            raise ProviderConnectionError(
                f"Angel One rate-limited; retry in {remaining:.0f}s"
            )
        if self._min_interval <= 0.0:
            return
        last = self._last_api_call_at
        if last is None:
            return
        wait = self._min_interval - (time.monotonic() - last)
        if wait <= 0:
            return
        if self._max_wait > 0 and wait > self._max_wait:
            raise ProviderConnectionError(
                f"Angel One API call throttle wait {wait:.1f}s exceeds "
                f"max_wait_seconds ({self._max_wait:.1f}s)"
            )
        logger.info(
            "Angel One SmartAPI call throttled",
            label=label,
            wait_seconds=round(wait, 2),
            min_interval_seconds=self._min_interval,
        )
        await asyncio.sleep(wait)

    def mark_call_completed(self) -> None:
        """Record the timestamp of the last completed API call."""
        self._last_api_call_at = time.monotonic()

    @property
    def last_api_call_at(self) -> float | None:
        return self._last_api_call_at

    # ------------------------------------------------------------------
    # Rate-limit cooldown
    # ------------------------------------------------------------------

    def _in_cooldown(self) -> bool:
        if self._rate_limit_until is None:
            return False
        return time.monotonic() < self._rate_limit_until

    def _rate_limit_remaining(self) -> float:
        if self._rate_limit_until is None:
            return 0.0
        remaining = self._rate_limit_until - time.monotonic()
        return max(remaining, 0.0)

    def in_cooldown(self) -> bool:
        """Public accessor: True when rate-limit cooldown is active."""
        return self._in_cooldown()

    def handle_rate_limit(self, label: str) -> None:
        """Activate exponential backoff after a rate-limit detection."""
        hits = self._rate_limit_hits + 1
        self._rate_limit_hits = hits
        delay = min(self._backoff_base * (2 ** (hits - 1)), self._backoff_cap)
        self._rate_limit_until = time.monotonic() + delay
        logger.warning(
            "Angel One rate limit detected; backing off",
            label=label,
            hits=hits,
            cooldown_seconds=round(delay, 1),
        )

    @property
    def rate_limit_hits(self) -> int:
        return self._rate_limit_hits

    def reset_rate_limit(self) -> None:
        """Clear the rate-limit cooldown (for testing)."""
        self._rate_limit_until = None
        self._rate_limit_hits = 0

    # ------------------------------------------------------------------
    # Detection helpers
    # ------------------------------------------------------------------

    @staticmethod
    def is_rate_limit_text(text: Any) -> bool:
        """True when *text* contains known Angel One rate-limit phrases."""
        if text is None:
            return False
        s = str(text).lower()
        return (
            "exceeding access rate" in s
            or "too many requests" in s
            or "ab1021" in s
            or "ab1020" in s
        )

    @staticmethod
    def is_rate_limit_error(response: Any) -> bool:
        """True when a SmartAPI response indicates an API rate limit."""
        if isinstance(response, (str, bytes, bytearray)):
            return SharedSmartApiRateLimiter.is_rate_limit_text(response)
        if not isinstance(response, dict):
            return False
        error_code = str(response.get("errorcode") or response.get("errorCode") or "")
        message = str(response.get("message") or "")
        if error_code.upper() in {"AB1021", "AB1020"}:
            return True
        return SharedSmartApiRateLimiter.is_rate_limit_text(message)

    # ------------------------------------------------------------------
    # Auth-error detection (for session refresh)
    # ------------------------------------------------------------------

    @staticmethod
    def is_auth_error(response: Any) -> bool:
        """True when a SmartAPI response indicates an expired/invalid session."""
        if not isinstance(response, dict):
            return False
        error_code = str(response.get("errorCode") or "")
        message = str(response.get("message") or "")
        if error_code.upper() in {"AG8001", "AG8004"}:
            return True
        if "invalid token" in message.lower():
            return True
        return False

    @staticmethod
    def is_auth_error_text(text: str) -> bool:
        """True when an exception message indicates an expired/invalid session."""
        s = text.lower()
        return (
            "ag8001" in s
            or "ag8004" in s
            or "invalid token" in s
            or "unauthorized" in s
        )


def _import_smart_websocket() -> Any:
    """Import ``SmartWebSocketV2`` from whichever package layout is installed."""
    errors: list[str] = []
    for importer in (
        "from smartapi import SmartWebSocketV2",
        "from smartapi.smartWebSocketV2 import SmartWebSocketV2",
        "from SmartApi.smartWebSocketV2 import SmartWebSocketV2",
    ):
        try:
            namespace: dict[str, Any] = {}
            exec(importer, namespace)
            return namespace["SmartWebSocketV2"]
        except (ImportError, AttributeError) as exc:
            errors.append(f"{importer}: {exc}")
    raise ProviderConnectionError(
        "smartapi-python is not installed (install with `pip install smartapi-python`)"
    )


class AngelOneMarketDataProvider(MarketDataProvider):
    """Market data provider backed by the Angel One SmartAPI.

    Shares the SmartAPI credentials with the execution broker so a single
    authenticated session is reused across order placement and data feeds.
    """

    def __init__(
        self,
        config: AlphaConfig | None = None,
        smartapi_client: Any | None = None,
        symbol_mapper: Any | None = None,
        exchange: str = "NSE",
        websocket_factory: Callable[[], Any] | None = None,
        reconnect_max_attempts: int = 10,
        reconnect_backoff_seconds: float = 1.0,
        candle_cache_ttl_seconds: float = 600.0,
        rate_limiter: SharedSmartApiRateLimiter | None = None,
    ) -> None:
        self._config = config
        self._angel = config.angel_one if config is not None else None
        self._smartapi = smartapi_client
        self._symbol_mapper = symbol_mapper
        self._exchange = exchange.upper()
        self._websocket_factory = websocket_factory
        self._reconnect_max_attempts = reconnect_max_attempts
        self._reconnect_backoff_seconds = reconnect_backoff_seconds
        self._candle_cache_ttl_seconds = candle_cache_ttl_seconds
        self._candle_cache: dict[tuple[str, str, int, int], tuple[float, list[Candle]]] = {}

        # Single-flight dedupe (PART 3b): concurrent callers (runner cycle,
        # /next, 30-minute monitor) requesting the same historical window share
        # ONE underlying getCandleData call.  Keyed the same way as the cache so
        # the in-flight window always matches the cache window.
        self._in_flight_fetches: dict[tuple[str, str, int, int], asyncio.Future[list[Candle]]] = {}

        self._jwt_token: str | None = None
        self._feed_token: str | None = None
        self._authenticated = False
        self._next_login_attempt_at: float | None = None

        # Shared global rate limiter — every SmartAPI REST call from ANY
        # component (provider, broker adapter, health checks) goes through
        # this single pacing/cooldown/clock.
        if rate_limiter is not None:
            self._rate_limiter = rate_limiter
        else:
            angel = self._angel
            self._rate_limiter = SharedSmartApiRateLimiter(
                min_interval_seconds=(angel.api_min_interval_seconds if angel else 2.0) or 2.0,
                max_wait_seconds=(angel.api_max_wait_seconds if angel else 30.0) or 30.0,
                rate_limit_backoff_seconds=(angel.rate_limit_backoff_seconds if angel else 5.0),
                rate_limit_backoff_max_seconds=(
                    angel.rate_limit_backoff_max_seconds if angel else 120.0
                ),
            )

        # Login failure backoff (separate from API rate-limit backoff).
        self._login_failure_hits: int = 0

        # Per-event-loop auth single-flight lock.  Keyed by ``id(loop)``
        # so cross-loop usage never shares a Lock.
        self._auth_locks: dict[int, asyncio.Lock] = {}

        self._ws: Any | None = None
        self._ws_thread: threading.Thread | None = None
        self._ws_queue: asyncio.Queue | None = None
        self._ws_loop: asyncio.AbstractEventLoop | None = None
        self._subscriptions: dict[str, str] = {}
        self._ws_token_list: list[dict[str, Any]] = []

        # Connection lifecycle state
        self._connected = False
        self._shutting_down = False
        self._reconnect_count = 0
        self._reconnect_thread: threading.Thread | None = None
        self._reconnect_lock = threading.Lock()
        self._last_ws_error: str = ""

    # ------------------------------------------------------------------
    # Shared API call pacing (P0-#13) — delegated to SharedSmartApiRateLimiter
    # ------------------------------------------------------------------

    @property
    def rate_limiter(self) -> SharedSmartApiRateLimiter:
        """Expose the shared rate limiter (used by broker adapter too)."""
        return self._rate_limiter

    @property
    def _last_candle_call_at(self) -> float | None:
        return self._rate_limiter.last_api_call_at

    @_last_candle_call_at.setter
    def _last_candle_call_at(self, value: float | None) -> None:
        self._rate_limiter._last_api_call_at = value

    def _api_lock(self) -> asyncio.Lock:
        return self._rate_limiter._api_lock()

    def _auth_lock(self) -> asyncio.Lock:
        loop = asyncio.get_running_loop()
        return self._auth_locks.setdefault(id(loop), asyncio.Lock())

    async def _throttle_api_call(self, label: str) -> None:
        """Delegate to the shared rate limiter."""
        await self._rate_limiter.throttle(label)

    async def _paced_smartapi_call(
        self,
        func: Callable[..., Any],
        args: tuple,
        kwargs: dict,
        *,
        label: str,
    ) -> Any:
        """Serialize + pace a SmartAPI call through the shared rate limiter."""
        async with self._rate_limiter._api_lock():
            await self._rate_limiter.throttle(label)
            try:
                result = self._call_smartapi(func, args, kwargs, label=label)
                if self._rate_limiter.is_rate_limit_error(result):
                    self._rate_limiter.handle_rate_limit(label)
                return result
            except ProviderConnectionError as exc:
                if SharedSmartApiRateLimiter.is_auth_error_text(str(exc)):
                    pass  # auth errors handled by caller
                elif SharedSmartApiRateLimiter.is_rate_limit_text(str(exc)):
                    self._rate_limiter.handle_rate_limit(label)
                raise
            finally:
                self._rate_limiter.mark_call_completed()

    def _in_rate_limit_cooldown(self) -> bool:
        return self._rate_limiter.in_cooldown()

    def _rate_limit_remaining(self) -> float:
        return self._rate_limiter._rate_limit_remaining()

    def _handle_rate_limit(self, label: str) -> None:
        self._rate_limiter.handle_rate_limit(label)

    def _login_backoff(self) -> None:
        angel = self._angel
        base = angel.login_backoff_seconds if angel else 60.0
        cap = angel.login_backoff_max_seconds if angel else 300.0
        hits = self._login_failure_hits + 1
        self._login_failure_hits = hits
        delay = min(base * (2 ** (hits - 1)), cap)
        self._next_login_attempt_at = time.monotonic() + delay
        logger.warning(
            "Angel One login failure; backing off",
            hits=hits,
            cooldown_seconds=round(delay, 1),
        )

    @staticmethod
    def _is_rate_limit_text(text: Any) -> bool:
        return SharedSmartApiRateLimiter.is_rate_limit_text(text)

    # ------------------------------------------------------------------
    # Authentication
    # ------------------------------------------------------------------

    async def login(self) -> bool:
        """Create an authenticated SmartAPI session (idempotent, single-flight)."""
        if self._authenticated and self._smartapi is not None:
            return True
        if self._in_rate_limit_cooldown():
            remaining = self._rate_limit_remaining()
            raise ProviderConnectionError(
                f"Angel One rate-limited; retry in {remaining:.0f}s"
            )
        if (
            self._next_login_attempt_at is not None
            and time.monotonic() < self._next_login_attempt_at
        ):
            remaining = self._next_login_attempt_at - time.monotonic()
            raise ProviderConnectionError(
                f"Angel One login rate-limited; retry in {int(remaining)}s"
            )
        async with self._auth_lock():
            if self._authenticated and self._smartapi is not None:
                return True
            try:
                if self._smartapi is None:
                    from alpha.common.utils import import_smartapi

                    smartapi = import_smartapi()
                    if smartapi is None:
                        raise ProviderConnectionError(
                            "smartapi-python is not installed. Install it with "
                            "`pip install smartapi-python` (or `pip install '.[broker]'`)."
                        )

                    self._smartapi = smartapi.SmartConnect(api_key=self._api_key)

                totp = self._generate_totp()
                session_data = await self._paced_smartapi_call(
                    self._smartapi.generateSession,
                    (),
                    {
                        "clientCode": self._client_code,
                        "password": self._password,
                        "totp": totp,
                    },
                    label="login",
                )
                if not session_data:
                    raise ProviderConnectionError("SmartAPI login returned empty session")

                data = session_data.get("data") or {}
                if not isinstance(data, dict):
                    raise ProviderConnectionError(
                        f"SmartAPI login returned malformed session data: {session_data}"
                    )
                self._jwt_token = _strip_bearer(data.get("jwtToken", ""))
                refresh_token = data.get("refreshToken", "")
                self._feed_token = data.get("feedToken", "")

                self._smartapi.setAccessToken(self._jwt_token)
                self._smartapi.setRefreshToken(refresh_token)

                if not self._jwt_token:
                    raise ProviderConnectionError("SmartAPI login returned no JWT token")

                self._authenticated = True
                self._login_failure_hits = 0
                logger.info(
                    "Angel One market data session established",
                    client_code=self._redact(self._client_code),
                )
                return True
            except ProviderConnectionError:
                self._login_backoff()
                raise
            except Exception as exc:
                self._login_backoff()
                raise ProviderConnectionError(f"Angel One login failed: {exc}") from exc

    def _generate_totp(self) -> str:
        secret = self._angel.totp_secret if self._angel else ""
        if not secret:
            return ""
        try:
            import pyotp

            return pyotp.TOTP(secret).now()
        except ImportError:
            logger.warning("pyotp not installed; TOTP generation skipped")
            return ""

    async def _ensure_authenticated(self) -> None:
        if self._authenticated:
            return
        if not (self._api_key and self._client_code and self._password):
            raise ProviderConnectionError("Angel One credentials not configured")
        await self.login()

    # ------------------------------------------------------------------
    # Session refresh
    # ------------------------------------------------------------------

    @staticmethod
    def _is_auth_error(response: Any) -> bool:
        """True when a SmartAPI response indicates an expired/invalid session."""
        return SharedSmartApiRateLimiter.is_auth_error(response)

    @staticmethod
    def _is_rate_limit_error(response: Any) -> bool:
        """True when a SmartAPI response indicates an API rate limit."""
        return SharedSmartApiRateLimiter.is_rate_limit_error(response)

    def _jwt_expiry(self) -> float | None:
        """Return the JWT ``exp`` timestamp (epoch seconds), if decodable."""
        token = self._jwt_token or ""
        if not token or token.count(".") != 2:
            return None
        try:
            payload_b64 = token.split(".")[1]
            payload_b64 += "=" * (-len(payload_b64) % 4)
            payload = json.loads(base64.urlsafe_b64decode(payload_b64))
            exp = payload.get("exp")
            if isinstance(exp, (int, float)):
                return float(exp)
        except Exception:
            return None
        return None

    async def _reauth_and_retry(self) -> None:
        """Invalidate the current session and establish a fresh one."""
        self._authenticated = False
        self._jwt_token = None
        self._feed_token = None
        await self.login()

    async def _ensure_fresh_session(self) -> None:
        """Re-login before the JWT expires so live calls avoid expired tokens."""
        exp = self._jwt_expiry()
        if exp is None:
            return
        if exp - time.time() >= _JWT_EXPIRY_MARGIN_SECONDS:
            return
        logger.info(
            "Angel One JWT nearing expiry; refreshing session",
            seconds_left=int(exp - time.time()),
        )
        try:
            await self._reauth_and_retry()
        except ProviderConnectionError:
            logger.warning("Angel One session refresh failed; will retry on next call")

    def _call_smartapi(
        self,
        func: Callable[..., Any],
        args: tuple,
        kwargs: dict,
        *,
        label: str,
    ) -> Any:
        if self._smartapi is None:
            raise ProviderConnectionError("SmartAPI client not available")
        try:
            return func(*args, **kwargs)
        except Exception as exc:
            raise ProviderConnectionError(f"{label} failed: {exc}") from exc

    async def _throttle_candle_call(self) -> None:
        """Delegate to the shared ``_throttle_api_call`` for backward compatibility."""
        await self._throttle_api_call("getCandleData")

    @staticmethod
    def _is_auth_error_text(text: str) -> bool:
        """True when an exception message indicates an expired/invalid session."""
        return SharedSmartApiRateLimiter.is_auth_error_text(text)

    async def _call_authenticated(
        self,
        func: Callable[..., Any],
        *args: Any,
        label: str,
        **kwargs: Any,
    ) -> Any:
        """Invoke a SmartAPI call, re-authenticating once on an expired session."""
        try:
            response = await self._paced_smartapi_call(func, args, kwargs, label=label)
        except ProviderConnectionError as exc:
            if self._is_auth_error_text(str(exc)):
                logger.warning(
                    "Angel One session expired (exception); re-authenticating and retrying",
                    call=label,
                    error=str(exc),
                )
                await self._reauth_and_retry()
                return await self._paced_smartapi_call(func, args, kwargs, label=label)
            raise
        if self._is_auth_error(response):
            logger.warning(
                "Angel One session expired; re-authenticating and retrying",
                call=label,
                error_code=response.get("errorCode"),
                message=response.get("message"),
            )
            await self._reauth_and_retry()
            response = await self._paced_smartapi_call(func, args, kwargs, label=label)
        return response

    # ------------------------------------------------------------------
    # Historical candles
    # ------------------------------------------------------------------

    async def get_historical_candles(self, request: HistoricalCandleRequest) -> list[Candle]:
        await self._ensure_authenticated()
        await self._ensure_fresh_session()
        if self._smartapi is None:
            raise ProviderConnectionError("SmartAPI client not available")

        if self._in_rate_limit_cooldown():
            remaining = self._rate_limit_remaining()
            logger.warning(
                "Angel One in rate-limit cooldown before candle fetch",
                instrument=request.instrument,
                cooldown_remaining_seconds=round(remaining, 1),
                rate_limit_hits=self._rate_limiter.rate_limit_hits,
            )
            raise ProviderConnectionError(
                f"Angel One rate-limited; retry in {remaining:.0f}s"
            )

        logger.debug(
            "Angel One candle fetch rate-limit state",
            instrument=request.instrument,
            rate_limit_hits=self._rate_limiter.rate_limit_hits,
            rate_limit_cooldown_active=self._in_rate_limit_cooldown(),
            last_api_call_seconds_ago=round(
                time.monotonic() - self._rate_limiter.last_api_call_at, 1
            ) if self._rate_limiter.last_api_call_at is not None else None,
        )

        interval = _INTERVAL_MAP.get(request.interval.value)
        if interval is None:
            raise ProviderConnectionError(
                f"Unsupported interval for Angel One: {request.interval.value}"
            )

        cache_key = self._candle_cache_key(
            request.instrument, interval, request.from_date, request.to_date
        )
        now = time.time()
        cached = self._candle_cache.get(cache_key)
        if cached is not None and now - cached[0] < self._candle_cache_ttl_seconds:
            logger.info(
                "Angel One candles served from cache",
                instrument=request.instrument,
                count=len(cached[1]),
                age_seconds=int(now - cached[0]),
            )
            return list(cached[1])

        # Single-flight: if another caller (runner / /next / monitor) is already
        # fetching this exact window, ride that in-flight request instead of
        # issuing a duplicate 7-day getCandleData call.
        in_flight = self._in_flight_fetches.get(cache_key)
        if in_flight is not None and not in_flight.done():
            logger.info(
                "Angel One candles shared from in-flight request",
                instrument=request.instrument,
                interval=interval,
            )
            return list(await in_flight)

        fetch_task = asyncio.ensure_future(self._fetch_and_cache(request, cache_key))
        self._in_flight_fetches[cache_key] = fetch_task
        try:
            return list(await fetch_task)
        finally:
            self._in_flight_fetches.pop(cache_key, None)

    async def _fetch_and_cache(
        self,
        request: HistoricalCandleRequest,
        cache_key: tuple[str, str, int, int],
    ) -> list[Candle]:
        """Perform the live getCandleData fetch and update the window cache.

        Fails CLOSED (raises ProviderConnectionError) on rate-limit, empty,
        or connection errors — stale cached candles are NEVER returned as a
        fallback in place of fresh data.
        """
        interval = _INTERVAL_MAP.get(request.interval.value)
        if interval is None:
            raise ProviderConnectionError(
                f"Unsupported interval for Angel One: {request.interval.value}"
            )

        token = self._resolve_token(request.instrument, request.exchange)
        smartapi = self._smartapi
        if smartapi is None:
            raise ProviderConnectionError("SmartAPI client not available")
        params = {
            "exchange": request.exchange.upper(),
            "symboltoken": token,
            "interval": interval,
            "fromdate": self._format_request_time(request.from_date),
            "todate": self._format_request_time(request.to_date),
        }
        logger.info(
            "Fetching Angel One candles",
            instrument=request.instrument,
            interval=interval,
            token=token,
            from_date=params["fromdate"],
            to_date=params["todate"],
        )
        cached = self._candle_cache.get(cache_key)

        def _fail_closed(reason: str) -> list[Candle]:
            logger.error(
                "Angel One candle fetch failed; failing closed (no fresh data)",
                instrument=request.instrument,
                reason=reason,
                cached_age_seconds=(
                    int(time.time() - cached[0]) if cached is not None else None
                ),
            )
            raise ProviderConnectionError(
                f"getCandleData failed for {request.instrument}: {reason}"
            )

        try:
            response = await self._call_authenticated(
                smartapi.getCandleData,
                params,
                label="getCandleData",
            )
        except ProviderConnectionError as exc:
            return _fail_closed(str(exc))

        if self._is_rate_limit_error(response):
            return _fail_closed(
                str(response.get("message") or response.get("errorcode") or "rate limited")
            )

        candles: list[Candle] = []
        for row in self._extract_candle_rows(response):
            candle = self._row_to_candle(row, request.instrument, request.interval)
            if candle is not None:
                candles.append(candle)

        candles.sort(key=lambda c: c.timestamp)
        if not candles:
            return _fail_closed("empty response")

        self._candle_cache[cache_key] = (time.time(), candles)
        logger.info(
            "Angel One candles fetched",
            instrument=request.instrument,
            count=len(candles),
        )
        return candles

    @staticmethod
    def _extract_candle_rows(response: Any) -> list[Any]:
        if not isinstance(response, dict):
            return []
        data = response.get("data")
        if isinstance(data, list):
            return data
        if isinstance(data, dict):
            inner = data.get("data")
            if isinstance(inner, list):
                return inner
        return []

    @classmethod
    def _row_to_candle(
        cls,
        row: Any,
        instrument: str,
        interval: Any,
    ) -> Candle | None:
        if not isinstance(row, (list, tuple)) or len(row) < 5:
            return None
        try:
            ts = cls._parse_dt(row[0])
            if ts is None:
                return None
            if ts.tzinfo is not None:
                ts = ts.astimezone(datetime.timezone.utc).replace(tzinfo=None)
            return Candle(
                instrument=instrument,
                interval=interval,
                open=float(row[1]),
                high=float(row[2]),
                low=float(row[3]),
                close=float(row[4]),
                volume=int(float(row[5])) if len(row) > 5 and row[5] is not None else 0,
                timestamp=ts,
                is_complete=True,
            )
        except (TypeError, ValueError):
            logger.warning("Skipping malformed Angel One candle row", row=row)
            return None

    # ------------------------------------------------------------------
    # Quotes
    # ------------------------------------------------------------------

    async def get_latest_quote(self, instrument: str, exchange: str = "NSE") -> Quote | None:
        await self._ensure_authenticated()
        await self._ensure_fresh_session()
        if self._smartapi is None:
            return None

        token = self._resolve_token(instrument, exchange)
        entry: dict[str, Any] | None = None

        try:
            response = await self._call_authenticated(
                self._smartapi.getQuotes,
                exchange.upper(),
                token,
                label="getQuotes",
            )
            entry = self._extract_quote_entry(response, token)
        except Exception as exc:
            logger.warning("getQuotes failed", instrument=instrument, error=str(exc))

        if entry is None:
            try:
                ltp_response = await self._call_authenticated(
                    self._smartapi.getLTP,
                    exchange.upper(),
                    token,
                    label="getLTP",
                )
                entry = self._extract_quote_entry(ltp_response, token)
            except Exception as exc:
                logger.warning("getLTP fallback failed", instrument=instrument, error=str(exc))
                return None

        if entry is None:
            return None

        quote = self._build_quote(entry, instrument)
        logger.info(
            "Angel One quote fetched",
            instrument=instrument,
            bid=quote.bid_price,
            ask=quote.ask_price,
        )
        return quote

    @staticmethod
    def _extract_quote_entry(response: Any, token: str) -> dict[str, Any] | None:
        if not isinstance(response, dict):
            return None
        data = response.get("data")
        if isinstance(data, list):
            for item in data:
                if isinstance(item, dict):
                    item_token = str(item.get("symboltoken", item.get("token", "")))
                    if not token or item_token == str(token):
                        return item
            for item in data:
                if isinstance(item, dict):
                    return item
        elif isinstance(data, dict):
            entry = data.get(str(token))
            if isinstance(entry, dict):
                return entry
            if data:
                first = next(iter(data.values()))
                if isinstance(first, dict):
                    return first
        return None

    @classmethod
    def _build_quote(cls, entry: dict[str, Any], instrument: str) -> Quote:
        ltp = cls._to_float(entry.get("ltp", entry.get("last_traded_price")))
        bid = cls._to_float(entry.get("best_bid_price"))
        ask = cls._to_float(entry.get("best_ask_price"))
        if bid is None or bid <= 0:
            bid = ltp
        if ask is None or ask <= 0:
            ask = ltp
        if bid is None or ask is None:
            bid = ask = 0.0
        if bid > ask:
            bid = ask

        return Quote(
            instrument=instrument,
            bid_price=round(bid, 2),
            ask_price=round(ask, 2),
            bid_quantity=int(entry.get("best_bid_quantity", 0) or 0),
            ask_quantity=int(entry.get("best_ask_quantity", 0) or 0),
            timestamp=cls._parse_quote_timestamp(entry),
        )

    @classmethod
    def _parse_quote_timestamp(cls, entry: dict[str, Any]) -> datetime.datetime:
        ts = cls._parse_dt(entry.get("timestamp"))
        if ts is None:
            return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        if ts.tzinfo is not None:
            ts = ts.astimezone(datetime.timezone.utc).replace(tzinfo=None)
        return ts

    # ------------------------------------------------------------------
    # Live tick stream
    # ------------------------------------------------------------------

    async def subscribe_ticks(
        self,
        instruments: list[str],
        exchange: str = "NSE",
    ) -> AsyncIterator[Tick]:
        await self._ensure_authenticated()

        loop = asyncio.get_running_loop()
        queue: asyncio.Queue = asyncio.Queue()
        self._ws_queue = queue
        self._ws_loop = loop

        exchange_type = _EXCHANGE_TYPES.get(exchange.upper(), 1)
        tokens: list[str] = []
        subscriptions: dict[str, str] = {}
        for instrument in instruments:
            token = self._resolve_token(instrument, exchange)
            tokens.append(token)
            subscriptions[token] = instrument
        self._subscriptions.update(subscriptions)

        token_list = [{"exchangeType": exchange_type, "tokens": tokens}]
        self._ws_token_list = token_list
        self._shutting_down = False

        if self._ws is None or not self._connected:
            self._start_websocket(token_list)
        else:
            self._send_ws_request("cn", token_list)

        return self._drain_ticks(queue)

    async def _drain_ticks(self, queue: asyncio.Queue) -> AsyncIterator[Tick]:
        """Drain the websocket tick queue as an async generator."""
        try:
            while True:
                item = await queue.get()
                if item is None:
                    return
                yield item
        finally:
            self._ws_queue = None
            self._ws_loop = None

    async def unsubscribe_ticks(self, instruments: list[str], exchange: str = "NSE") -> None:
        if self._ws is None:
            return
        exchange_type = _EXCHANGE_TYPES.get(exchange.upper(), 1)
        tokens = [
            token
            for instrument in instruments
            if (token := self._resolve_token(instrument, exchange))
        ]
        if not tokens:
            return
        token_list = [{"exchangeType": exchange_type, "tokens": tokens}]
        try:
            self._send_ws_request("cu", token_list)
        except Exception as exc:
            logger.warning("Failed to unsubscribe from Angel One ticks", error=str(exc))
        for token in tokens:
            self._subscriptions.pop(token, None)
        # Refresh the stored token list used for resubscribe-on-reconnect.
        remaining: dict[str, str] = {}
        for symbol, token in self._subscriptions.items():
            remaining[token] = symbol
        if remaining:
            self._ws_token_list = [
                {
                    "exchangeType": exchange_type,
                    "tokens": list(remaining.keys()),
                }
            ]
        if not self._subscriptions:
            self._disconnect_websocket()

    # ------------------------------------------------------------------
    # Websocket internals
    # ------------------------------------------------------------------

    def _start_websocket(self, token_list: list[dict[str, Any]]) -> None:
        if self._websocket_factory is not None:
            ws = self._websocket_factory()
        else:
            ws = self._build_websocket()

        ws.on_open = lambda s: self._ws_on_open(s, token_list)
        ws.on_message = lambda s, m: self._ws_on_message(s, m)
        ws.on_error = lambda s, e: self._ws_on_error(s, e)
        ws.on_close = lambda s, *a: self._ws_on_close(s)

        self._ws = ws
        self._ws_thread = threading.Thread(
            target=self._ws_connect,
            args=(ws,),
            daemon=True,
            name="alpha-angel-ws",
        )
        self._ws_thread.start()

    def _build_websocket(self) -> Any:
        cls = _import_smart_websocket()
        headers = {
            "Authorization": self._jwt_token or "",
            "x-api-key": self._api_key,
            "x-client-code": self._client_code,
            "x-feed-token": self._feed_token or "",
        }
        return cls(
            ws_url=_WS_URL,
            socket_type="send_request",
            headers=headers,
            userData={"socket_type": "send_request"},
        )

    def _ws_connect(self, ws: Any) -> None:
        try:
            ws.connect()
        except Exception as exc:
            logger.error("Angel One websocket connect failed", error=str(exc))
            if self._shutting_down or not self._subscriptions:
                self._ws_feed_sentinel()
            else:
                self._schedule_reconnect()

    def _ws_on_open(self, ws: Any, token_list: list[dict[str, Any]]) -> None:
        if not self._is_current_ws(ws):
            return
        self._connected = True
        self._last_ws_error = ""
        logger.info("Angel One websocket connected")
        try:
            ws.send_request(task="cn", mode=_WS_MODE, token_list=token_list)
        except Exception as exc:
            logger.error("Failed to send Angel One websocket subscription", error=str(exc))

    def _is_current_ws(self, ws: Any) -> bool:
        """True when *ws* is the provider's current websocket (not a stale one)."""
        return self._ws is ws

    def _ws_on_message(self, ws: Any, message: Any) -> None:
        if self._ws is not ws:
            return
        tick = self._parse_ws_message(message)
        if tick is None:
            return
        loop = self._ws_loop
        queue = self._ws_queue
        if loop is None or queue is None:
            return
        loop.call_soon_threadsafe(queue.put_nowait, tick)

    def _ws_on_error(self, ws: Any, error: Any) -> None:
        if self._ws is not ws:
            return
        self._last_ws_error = str(error)
        logger.error("Angel One websocket error", error=str(error))

    def _ws_on_close(self, ws: Any) -> None:
        if self._ws is not ws:
            return
        self._connected = False
        logger.info("Angel One websocket closed")
        if self._shutting_down or not self._subscriptions:
            self._ws_feed_sentinel()
        else:
            self._schedule_reconnect()

    def _ws_feed_sentinel(self) -> None:
        loop = self._ws_loop
        queue = self._ws_queue
        if loop is None or queue is None:
            return
        loop.call_soon_threadsafe(queue.put_nowait, None)

    def _send_ws_request(self, task: str, token_list: list[dict[str, Any]]) -> None:
        if self._ws is None:
            raise ProviderConnectionError("Angel One websocket is not connected")
        self._ws.send_request(task=task, mode=_WS_MODE, token_list=token_list)

    def _disconnect_websocket(self) -> None:
        ws = self._ws
        self._ws = None
        self._connected = False
        if ws is not None:
            try:
                ws.disconnect()
            except Exception:
                logger.debug("Angel One websocket disconnect ignored", exc_info=True)
        self._ws_feed_sentinel()

    # ------------------------------------------------------------------
    # Reconnect / recovery
    # ------------------------------------------------------------------

    def _schedule_reconnect(self) -> None:
        if self._reconnect_thread is not None and self._reconnect_thread.is_alive():
            return
        self._reconnect_thread = threading.Thread(
            target=self._reconnect_worker,
            daemon=True,
            name="alpha-angel-ws-reconnect",
        )
        self._reconnect_thread.start()

    def _reconnect_aborted(self) -> bool:
        """True when reconnect must stop (shutdown requested or reconnected)."""
        return self._shutting_down or self._connected

    def _reconnect_worker(self) -> None:
        """Reconnect the websocket with exponential backoff and resubscribe."""
        if not self._reconnect_lock.acquire(blocking=False):
            return
        try:
            attempts = 0
            while (
                not self._shutting_down
                and not self._connected
                and attempts < self._reconnect_max_attempts
            ):
                attempts += 1
                delay = self._reconnect_backoff_seconds * (2 ** (attempts - 1))
                time.sleep(min(delay, 30.0))
                if self._reconnect_aborted():
                    return
                if not self._ws_token_list or not self._subscriptions:
                    return
                try:
                    self._start_websocket(self._ws_token_list)
                    self._reconnect_count += 1
                    logger.warning(
                        "Angel One websocket reconnected",
                        attempt=attempts,
                        reconnect_count=self._reconnect_count,
                    )
                    return
                except Exception as exc:
                    logger.warning(
                        "Angel One websocket reconnect attempt failed",
                        attempt=attempts,
                        error=str(exc),
                    )
            if not self._shutting_down and not self._connected:
                logger.error("Angel One websocket reconnect attempts exhausted — closing stream")
                self._ws_feed_sentinel()
        finally:
            self._reconnect_lock.release()

    async def close(self) -> None:
        """Gracefully shut down the websocket feed (idempotent).

        Unsubscribes nothing explicitly — it stops the connection and signals
        any active tick streams to end.  Safe to call even when the feed was
        never started.
        """
        self._shutting_down = True
        self._connected = False
        self._disconnect_websocket()
        logger.info("Angel One market data provider closed")

    def _parse_ws_message(self, message: Any) -> Tick | None:
        if not isinstance(message, dict):
            return None
        token = str(message.get("token", ""))
        instrument = self._subscriptions.get(token)
        if instrument is None:
            return None

        price = self._to_float(message.get("last_traded_price"))
        if price is None:
            price = self._to_float(message.get("ltp"))
        if price is None:
            return None
        price = price * _WS_PRICE_SCALE

        quantity = int(message.get("last_traded_quantity", 0) or 0)
        ts = self._parse_epoch_ms(message.get("exchange_timestamp"))
        return Tick(
            instrument=instrument,
            price=round(price, 2),
            quantity=max(quantity, 1),
            timestamp=ts,
            exchange_timestamp=ts,
        )

    # ------------------------------------------------------------------
    # Health
    # ------------------------------------------------------------------

    async def health_check(self) -> bool:
        if not self._authenticated or self._smartapi is None:
            try:
                await self._ensure_authenticated()
            except Exception:
                return False
        try:
            smartapi = self._smartapi
            if smartapi is None:
                return False
            profile = await self._paced_smartapi_call(
                smartapi.getProfile, (), {}, label="getProfile"
            )
            return profile is not None
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _resolve_token(self, instrument: str, exchange: str = "NSE") -> str:
        if self._symbol_mapper is not None:
            try:
                mapped = self._symbol_mapper.get_token(instrument, exchange)
                if mapped:
                    return str(mapped)
            except Exception:
                pass
        token = _DEFAULT_TOKENS.get(instrument.upper())
        if token is None:
            raise InstrumentNotFoundError(
                f"No Angel One token for symbol: {instrument}"
            )
        return token

    @staticmethod
    def _parse_dt(value: Any) -> datetime.datetime | None:
        if isinstance(value, datetime.datetime):
            return value
        if isinstance(value, datetime.date):
            return datetime.datetime.combine(value, datetime.time(0, 0))
        try:
            return datetime.datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        except ValueError:
            try:
                return datetime.datetime.strptime(str(value), "%d-%b-%Y %H:%M:%S")
            except ValueError:
                return None

    @staticmethod
    def _parse_epoch_ms(value: Any) -> datetime.datetime:
        if value is None:
            return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)
        try:
            ms = int(value)
            return datetime.datetime.fromtimestamp(
                ms / 1000.0, tz=datetime.timezone.utc
            ).replace(tzinfo=None)
        except (TypeError, ValueError, OSError, OverflowError):
            return datetime.datetime.now(datetime.timezone.utc).replace(tzinfo=None)

    @staticmethod
    def _to_float(value: Any) -> float | None:
        if value is None or isinstance(value, bool):
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _redact(value: str, keep_last: int = 4) -> str:
        if not value:
            return ""
        if len(value) <= keep_last:
            return "*" * len(value)
        return "*" * (len(value) - keep_last) + value[-keep_last:]

    @staticmethod
    def _format_request_time(dt: datetime.datetime) -> str:
        """Format a request datetime as Angel One ``fromdate``/``todate``.

        Angel One's ``getCandleData`` interprets ``fromdate``/``todate`` as
        NSE/IST session wall-clock.  Build the strings from IST:
        ``2026-08-18 09:42`` (never the UTC-naive wall clock, which is 5h30m
        behind and lands in pre-market during NSE hours).
        """
        ist = MarketSession._to_ist(dt)
        return ist.strftime("%Y-%m-%d %H:%M")

    @staticmethod
    def _window_bucket(dt: datetime.datetime) -> int:
        """Return the request-window bucket for *dt* (epoch hours)."""
        aware = dt
        if aware.tzinfo is None:
            aware = aware.replace(tzinfo=datetime.timezone.utc)
        return int(aware.timestamp() // _CACHE_WINDOW_BUCKET_SECONDS)

    @staticmethod
    def _candle_cache_key(
        instrument: str,
        interval: str,
        from_date: datetime.datetime,
        to_date: datetime.datetime,
    ) -> tuple[str, str, int, int]:
        """Window-aware candle cache key.

        Includes coarse ``from_date``/``to_date`` buckets so a different
        historical window cannot receive an incompatible cached response,
        while still allowing cache hits for successive rolling-window
        requests that fall into the same bucket.
        """
        return (
            instrument.upper(),
            interval,
            AngelOneMarketDataProvider._window_bucket(from_date),
            AngelOneMarketDataProvider._window_bucket(to_date),
        )

    # ------------------------------------------------------------------
    # Credentials
    # ------------------------------------------------------------------

    @property
    def _api_key(self) -> str:
        return self._angel.api_key if self._angel else ""

    @property
    def _client_code(self) -> str:
        return self._angel.client_code if self._angel else ""

    @property
    def _password(self) -> str:
        return self._angel.password if self._angel else ""

    @property
    def is_authenticated(self) -> bool:
        return self._authenticated

    @property
    def is_connected(self) -> bool:
        """True when the websocket feed is connected."""
        return self._connected

    @property
    def reconnect_count(self) -> int:
        """Number of successful websocket reconnects."""
        return self._reconnect_count

    @property
    def last_ws_error(self) -> str:
        """Most recent websocket error message (empty if none)."""
        return self._last_ws_error
