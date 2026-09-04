"""FailoverMarketDataProvider — primary/secondary provider failover.

Wraps a primary and secondary ``MarketDataProvider`` with automatic
failover on rate-limit detection, transient connection errors, 5xx, and
timeouts.  Business errors (invalid symbol, auth failure, insufficient
funds) do NOT trigger a provider switch.

Provider state machine::

    PRIMARY_HEALTHY
         │  rate-limit / transient failure
         ▼
    PRIMARY_RATE_LIMITED  (circuit open)
         │  cooldown expires
         ▼
    FALLBACK_ACTIVE  (secondary provider in use)
         │  primary health check passes
         ▼
    PRIMARY_RECOVERY_CHECK
         │  confirmed healthy
         ▼
    PRIMARY_HEALTHY  (switch back)
"""

from __future__ import annotations

import enum
import time
from collections.abc import AsyncIterator

from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.intelligence.market_data.exceptions import (
    ProviderConnectionError,
)
from alpha.intelligence.market_data.models import Candle, Quote, Tick
from alpha.intelligence.market_data.provider import (
    HistoricalCandleRequest,
    MarketDataProvider,
)

logger = get_logger(__name__)


class ProviderState(enum.Enum):
    """Current state of the failover provider."""

    PRIMARY_HEALTHY = "PRIMARY_HEALTHY"
    PRIMARY_RATE_LIMITED = "PRIMARY_RATE_LIMITED"
    FALLBACK_ACTIVE = "FALLBACK_ACTIVE"
    PRIMARY_RECOVERY_CHECK = "PRIMARY_RECOVERY_CHECK"


class _ErrorClassifier:
    """Classifies errors as rate-limit / transient (triggers failover) or
    business errors (does NOT trigger failover)."""

    _BUSINESS_ERROR_MARKERS = (
        "invalid symbol",
        "symbol not found",
        "invalid quantity",
        "invalid parameter",
        "authentication failed",
        "unauthorized",
        "insufficient",
        "rejected",
        "order rejected",
        "insufficient funds",
        "insufficient margin",
        "invalid token",
        "AG8001",
        "AG8004",
    )

    _RATE_LIMIT_MARKERS = (
        "rate limit",
        "rate-limit",
        "ratelimit",
        "too many requests",
        "exceeding access rate",
        "AB1021",
        "AB1020",
        "429",
    )

    @classmethod
    def is_rate_limit(cls, error_msg: str) -> bool:
        lower = error_msg.lower()
        return any(m.lower() in lower for m in cls._RATE_LIMIT_MARKERS)

    @classmethod
    def is_business_error(cls, error_msg: str) -> bool:
        lower = error_msg.lower()
        return any(m.lower() in lower for m in cls._BUSINESS_ERROR_MARKERS)

    @classmethod
    def should_trigger_failover(cls, error: Exception) -> bool:
        """True when this error should cause a provider switch."""
        msg = str(error).lower()
        if cls.is_business_error(str(error)):
            return False
        if cls.is_rate_limit(str(error)):
            return True
        if isinstance(error, (TimeoutError, ConnectionError, OSError)):
            return True
        markers = ("timeout", "connection", "5xx", "500", "502", "503")
        if any(m in msg for m in markers):
            return True
        if isinstance(error, ProviderConnectionError):
            return True
        return False


class FailoverMarketDataProvider(MarketDataProvider):
    """Wraps primary + secondary providers with automatic failover.

    The primary provider is always tried first.  When it fails with a
    rate-limit or transient error, the circuit opens and subsequent
    requests go to the secondary provider.  After a configurable cooldown,
    a health check is run on the primary; if healthy, traffic switches back.

    Order execution is NOT affected — this provider only handles market
    data requests (candles, quotes).
    """

    def __init__(
        self,
        primary: MarketDataProvider,
        secondary: MarketDataProvider | None,
        config: AlphaConfig,
    ) -> None:
        self._primary = primary
        self._secondary = secondary
        self._config = config
        self._failover_config = config.failover

        self._state = ProviderState.PRIMARY_HEALTHY
        self._active_provider: MarketDataProvider = primary
        self._active_label: str = "primary"

        self._consecutive_failures: int = 0
        self._consecutive_rate_limits: int = 0
        self._circuit_opened_at: float | None = None
        self._last_recovery_check_at: float | None = None
        self._total_failover_count: int = 0
        self._last_error: str | None = None

    # ------------------------------------------------------------------
    # State machine
    # ------------------------------------------------------------------

    def _record_primary_success(self) -> None:
        """Primary call succeeded — reset failure counters."""
        self._consecutive_failures = 0
        self._consecutive_rate_limits = 0
        if self._state != ProviderState.PRIMARY_HEALTHY:
            logger.info(
                "Provider recovered",
                provider=self._active_label,
            )
        self._state = ProviderState.PRIMARY_HEALTHY
        self._active_provider = self._primary
        self._active_label = "primary"

    def _record_primary_rate_limit(self, error_msg: str) -> None:
        """Primary hit a rate limit — open circuit and switch to fallback.

        A rate-limit is a definitive signal from the primary provider, so the
        circuit opens on the FIRST occurrence (rate_limit_threshold only gated
        the old multi-hit behaviour; see requirements).  ``_open_circuit``
        guards against thrashing (no-op when already FALLBACK_ACTIVE) and
        still respects ``auto_market_data_failover``.
        """
        self._consecutive_rate_limits += 1
        self._consecutive_failures += 1
        self._last_error = error_msg

        logger.warning("Angel One rate-limited → switching to Upstox")
        if self._secondary is not None:
            self._open_circuit("rate_limit", error_msg)

    def _record_primary_transient_failure(self, error_msg: str) -> None:
        """Primary hit a transient failure — may open circuit."""
        self._consecutive_failures += 1
        self._last_error = error_msg

        threshold = self._failover_config.failure_threshold
        if self._consecutive_failures >= threshold and self._secondary is not None:
            self._open_circuit("transient_failure", error_msg)

    def _open_circuit(self, reason: str, error_msg: str) -> None:
        """Open the circuit breaker — switch to secondary provider."""
        if self._state == ProviderState.FALLBACK_ACTIVE:
            return

        if not self._failover_config.auto_market_data_failover:
            logger.warning(
                "Circuit would open but auto_market_data_failover=false",
                reason=reason,
            )
            return

        self._state = ProviderState.FALLBACK_ACTIVE
        self._active_provider = self._secondary  # type: ignore[assignment]
        self._active_label = "secondary"
        self._circuit_opened_at = time.monotonic()
        self._total_failover_count += 1

        logger.warning(
            "[MarketData] AngelOne rate limit detected (circuit opened)",
            reason=reason,
            error=error_msg,
        )
        logger.warning("[MarketData] Switching AngelOne -> Upstox")
        logger.warning("[MarketData] Upstox Analytics Token market-data fallback active")

    def _should_attempt_recovery(self) -> bool:
        """True when the cooldown has expired and we should health-check primary."""
        if self._state not in (
            ProviderState.FALLBACK_ACTIVE,
            ProviderState.PRIMARY_RECOVERY_CHECK,
        ):
            return False
        if self._circuit_opened_at is None:
            return False

        now = time.monotonic()
        elapsed = now - self._circuit_opened_at
        cooldown = self._failover_config.cooldown_seconds

        if elapsed < cooldown:
            return False

        max_cooldown = self._failover_config.max_cooldown_seconds
        if elapsed > max_cooldown:
            logger.warning("Max cooldown exceeded; permanently switching to Upstox")
            return False

        recovery_interval = self._failover_config.recovery_check_seconds
        if (
            self._last_recovery_check_at is not None
            and now - self._last_recovery_check_at < recovery_interval
        ):
            return False

        return True

    async def _check_primary_recovery(self) -> bool:
        """Health-check the primary provider.  Returns True if healthy."""
        self._state = ProviderState.PRIMARY_RECOVERY_CHECK
        self._last_recovery_check_at = time.monotonic()

        logger.info("[MarketData] Checking AngelOne recovery")

        try:
            healthy = await self._primary.health_check()
        except Exception:
            healthy = False

        if healthy:
            logger.info("[MarketData] AngelOne recovered")
            logger.warning("[MarketData] Switching Upstox -> AngelOne")
            self._record_primary_success()
            return True

        logger.info("[MarketData] AngelOne still unhealthy — remaining on Upstox")
        return False

    # ------------------------------------------------------------------
    # MarketDataProvider interface
    # ------------------------------------------------------------------

    async def get_historical_candles(
        self, request: HistoricalCandleRequest
    ) -> list[Candle]:
        if self._should_attempt_recovery():
            await self._check_primary_recovery()

        try:
            result = await self._active_provider.get_historical_candles(request)
            if self._active_label == "primary":
                self._record_primary_success()
            return result
        except Exception as exc:
            if self._active_label == "primary":
                return await self._handle_primary_failure(exc, request)
            raise

    async def get_latest_quote(
        self, instrument: str, exchange: str = "NSE"
    ) -> Quote | None:
        if self._should_attempt_recovery():
            await self._check_primary_recovery()

        try:
            result = await self._active_provider.get_latest_quote(instrument, exchange)
            if self._active_label == "primary":
                self._record_primary_success()
            return result
        except Exception as exc:
            if self._active_label == "primary":
                return await self._handle_primary_failure_quote(exc, instrument, exchange)
            raise

    async def subscribe_ticks(
        self, instruments: list[str], exchange: str = "NSE"
    ) -> AsyncIterator[Tick]:
        return self._active_provider.subscribe_ticks(instruments, exchange)

    async def unsubscribe_ticks(
        self, instruments: list[str], exchange: str = "NSE"
    ) -> None:
        return await self._active_provider.unsubscribe_ticks(instruments, exchange)

    async def health_check(self) -> bool:
        if self._state == ProviderState.FALLBACK_ACTIVE:
            try:
                return await self._secondary.health_check()  # type: ignore[union-attr]
            except Exception:
                return False
        try:
            return await self._primary.health_check()
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Failure handlers
    # ------------------------------------------------------------------

    async def _handle_primary_failure(
        self, exc: Exception, request: HistoricalCandleRequest
    ) -> list[Candle]:
        error_msg = str(exc)

        if _ErrorClassifier.is_business_error(error_msg):
            logger.warning("AngelOne business error (no failover)", error=error_msg)
            raise

        if not _ErrorClassifier.should_trigger_failover(exc):
            logger.warning("AngelOne error (not failover-worthy)", error=error_msg)
            raise

        if _ErrorClassifier.is_rate_limit(error_msg):
            self._record_primary_rate_limit(error_msg)
        else:
            self._record_primary_transient_failure(error_msg)

        if self._secondary is None or self._state != ProviderState.FALLBACK_ACTIVE:
            raise

        logger.info(
            "Retrying candle fetch on Upstox",
            instrument=request.instrument,
        )
        return await self._secondary.get_historical_candles(request)

    async def _handle_primary_failure_quote(
        self, exc: Exception, instrument: str, exchange: str
    ) -> Quote | None:
        error_msg = str(exc)

        if _ErrorClassifier.is_business_error(error_msg):
            raise

        if not _ErrorClassifier.should_trigger_failover(exc):
            raise

        if _ErrorClassifier.is_rate_limit(error_msg):
            self._record_primary_rate_limit(error_msg)
        else:
            self._record_primary_transient_failure(error_msg)

        if self._secondary is None or self._state != ProviderState.FALLBACK_ACTIVE:
            return None

        logger.info(
            "Retrying quote fetch on Upstox",
            instrument=instrument,
        )
        return await self._secondary.get_latest_quote(instrument, exchange)

    # ------------------------------------------------------------------
    # Status / diagnostics
    # ------------------------------------------------------------------

    @property
    def state(self) -> ProviderState:
        return self._state

    @property
    def active_provider_label(self) -> str:
        return self._active_label

    @property
    def consecutive_failures(self) -> int:
        return self._consecutive_failures

    @property
    def total_failover_count(self) -> int:
        return self._total_failover_count

    @property
    def last_error(self) -> str | None:
        return self._last_error

    @property
    def provider_health(self) -> str:
        """Provider health status for the monitoring layer."""
        if self._state == ProviderState.FALLBACK_ACTIVE:
            return "degraded"
        if self._state == ProviderState.PRIMARY_RATE_LIMITED:
            return "degraded"
        return "ok"
