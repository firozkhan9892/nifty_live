from __future__ import annotations

import base64
import json
import math
import threading
import time
from collections.abc import Callable
from typing import Any

from alpha.execution.broker import BrokerAdapter, BrokerFundsSnapshot
from alpha.execution.brokers.symbol_mapper import SymbolMapper
from alpha.execution.exceptions import (
    BrokerApiError,
    BrokerAuthenticationError,
    BrokerConnectionError,
    LiveTradingDisabledError,
    OrderValidationError,
)
from alpha.execution.models import (
    Fill,
    OrderRequest,
    OrderResult,
    OrderStatus,
    OrderType,
    TimeInForce,
)
from alpha.execution.reconciliation import BrokerPositionSnapshot
from alpha.infrastructure.config.models import AlphaConfig, AngelOneConfig
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.portfolio.models import TradeSide

logger = get_logger(__name__)

_LOGIN_RETRY_COOLDOWN_SECONDS = 60.0


def _run_with_timeout(
    func: Callable[..., Any],
    timeout_seconds: float,
    label: str,
    *args: Any,
    **kwargs: Any,
) -> Any:
    """Run a blocking call on a worker thread with a hard wall-clock timeout.

    Raises :class:`BrokerConnectionError` if the call does not return within
    ``timeout_seconds``. This guards against SDK calls that ignore their own
    request timeout (or a hung socket) so the supervisor never blocks forever.
    The timeout is ``>= 0``; a value of ``0`` disables the guard.
    """
    if timeout_seconds <= 0:
        return func(*args, **kwargs)

    result: dict[str, Any] = {}
    error_holder: dict[str, BaseException | None] = {"exc": None}

    def _worker() -> None:
        try:
            result["value"] = func(*args, **kwargs)
        except BaseException as exc:  # noqa: BLE001 - surfaced on the caller thread
            error_holder["exc"] = exc

    worker = threading.Thread(target=_worker, name=f"smartapi-{label}", daemon=True)
    worker.start()
    worker.join(timeout_seconds)
    if worker.is_alive():
        raise BrokerConnectionError(
            f"Angel One API call '{label}' timed out after {timeout_seconds:.1f}s"
        )
    exc = error_holder["exc"]
    if exc is not None:
        raise exc
    return result.get("value")


def _strip_bearer(token: str) -> str:
    """smartapi 1.5.5 returns jwtToken already prefixed with 'Bearer '.

    The client's _request adds 'Bearer ' again, so keep the raw token.
    """
    token = token.strip()
    if token.lower().startswith("bearer "):
        return token[7:]
    return token


_ORDER_TYPE_MAP: dict[OrderType, str] = {
    OrderType.MARKET: "MARKET",
    OrderType.LIMIT: "LIMIT",
    OrderType.SL_MARKET: "STOPLOSS_MARKET",
    OrderType.SL_LIMIT: "STOPLOSS_LIMIT",
}


def _order_type_str(order_type: OrderType) -> str:
    """Strict Angel order-type string; unknown order types fail closed."""
    mapped = _ORDER_TYPE_MAP.get(order_type)
    if mapped is None:
        raise OrderValidationError(
            f"Unsupported order type for Angel One: {order_type}"
        )
    return mapped


_ANGEL_STATUS_MAP: dict[str, OrderStatus] = {
    "open": OrderStatus.OPEN,
    "pending": OrderStatus.SUBMITTED,
    "pendingnew": OrderStatus.SUBMITTED,
    "new": OrderStatus.SUBMITTED,
    "confirmed": OrderStatus.OPEN,
    "trigger pending": OrderStatus.OPEN,
    "after market order req received": OrderStatus.OPEN,
    "open pending": OrderStatus.OPEN,
    "partially executed": OrderStatus.PARTIALLY_FILLED,
    "partiallyfilled": OrderStatus.PARTIALLY_FILLED,
    "executed": OrderStatus.FILLED,
    "complete": OrderStatus.FILLED,
    "filled": OrderStatus.FILLED,
    "cancelled": OrderStatus.CANCELLED,
    "canceled": OrderStatus.CANCELLED,
    "rejected": OrderStatus.REJECTED,
    "expired": OrderStatus.EXPIRED,
}


class AngelOneBrokerAdapter(BrokerAdapter):
    """Live broker adapter for Angel One SmartAPI.

    Requires:
        - execution.broker == "angel_one"
        - execution.mode == "live" or "paper_angel"
        - angel_one.enable_live_trading == True
        - Valid API credentials in config or env vars

    P0-#12 broker capabilities (plan item #12):
        - ``get_positions`` via SmartAPI ``getPosition()`` (fail-closed on
          unavailable/malformed feeds).
        - ``get_funds`` via SmartAPI ``getRMS()`` (fail-closed on
          unavailable/malformed/non-finite RMS data).
        - exchange/product/variety all sourced from ``angel_one`` config;
          no NSE/MIS/NORMAL hardcodes. Unknown order types raise instead of
          silently defaulting.
        - ``modify_order`` via SmartAPI ``modifyOrder()``.
        - Rate-limit/cooldown shared with the market data provider via
          ``SharedSmartApiRateLimiter`` — all SmartAPI REST calls (data,
          orders, auth) share one pacing clock.
        - Reconnect/session-refresh: expired-session responses trigger one
          re-auth + retry; JWTs nearing expiry are proactively refreshed
          (``session_refresh_margin_seconds``).
    """

    def __init__(
        self,
        config: AlphaConfig,
        symbol_mapper: SymbolMapper,
        smartapi_client: Any | None = None,
        rate_limiter: Any | None = None,
    ) -> None:
        self._config = config
        self._angel_config: AngelOneConfig = config.angel_one
        self._symbol_mapper = symbol_mapper
        self._smartapi: Any | None = smartapi_client
        self._session: dict[str, Any] | None = None
        self._authenticated = False
        self._next_login_attempt_at: float | None = None
        self._jwt_token: str = ""
        self._refresh_token: str = ""
        self._session_created_at: float | None = None
        self._order_meta: dict[str, dict[str, str]] = {}
        self._closed = False
        self._logged_out = False

        # Shared global rate limiter — same instance used by the market data
        # provider.  When None, a private fallback limiter is created.
        if rate_limiter is not None:
            self._rate_limiter = rate_limiter
        else:
            from alpha.intelligence.market_data.angel_one_provider import (
                SharedSmartApiRateLimiter,
            )
            interval = self._angel_config.api_min_interval_seconds
            self._rate_limiter = SharedSmartApiRateLimiter(
                min_interval_seconds=interval if interval is not None else 2.0,
                max_wait_seconds=self._angel_config.api_max_wait_seconds or 30.0,
                rate_limit_backoff_seconds=self._angel_config.rate_limit_backoff_seconds,
                rate_limit_backoff_max_seconds=self._angel_config.rate_limit_backoff_max_seconds,
            )

        self._validate_config()

    # ------------------------------------------------------------------
    # Safety
    # ------------------------------------------------------------------

    def _validate_config(self) -> None:
        if self._angel_config.enable_live_trading:
            self._require_credentials()

    def _require_credentials(self) -> None:
        missing = []

        if not self._angel_config.api_key:
            missing.append("api_key")
        if not self._angel_config.client_code:
            missing.append("client_code")
        if not self._angel_config.password:
            missing.append("password")

        if missing:
            raise BrokerAuthenticationError(
                f"Angel One credentials missing: {', '.join(missing)}"
            )

    def _assert_live_allowed(self) -> None:
        if self._config.execution.mode not in ("live", "paper_angel"):
            raise LiveTradingDisabledError(
                f"execution.mode is '{self._config.execution.mode}'; "
                "must be 'live' or 'paper_angel' for Angel One"
            )
        if self._config.execution.broker != "angel_one":
            raise LiveTradingDisabledError(
                f"execution.broker is '{self._config.execution.broker}'; must be 'angel_one'"
            )
        if not self._angel_config.enable_live_trading:
            raise LiveTradingDisabledError(
                "angel_one.enable_live_trading is False; set to True to allow live orders"
            )

    # ------------------------------------------------------------------
    # Session / Authentication
    # ------------------------------------------------------------------

    async def login(self) -> bool:
        self._assert_live_allowed()
        return self._do_login()

    def _do_login(self) -> bool:
        if (
            self._next_login_attempt_at is not None
            and time.monotonic() < self._next_login_attempt_at
        ):
            remaining = self._next_login_attempt_at - time.monotonic()
            raise BrokerAuthenticationError(
                f"Angel One login rate-limited; retry in {int(remaining)}s"
            )
        try:
            if self._smartapi is None:
                from alpha.common.utils import import_smartapi

                smartapi = import_smartapi()
                if smartapi is None:
                    raise BrokerAuthenticationError(
                        "smartapi-python is not installed. Install it with "
                        "`pip install smartapi-python` (or `pip install '.[broker]'`)."
                    )
                self._smartapi = smartapi.SmartConnect(
                    api_key=self._angel_config.api_key,
                    timeout=self._angel_config.request_timeout_seconds,
                )

            totp = self._generate_totp()
            try:
                session_data = self._call_with_timeout(
                    self._smartapi.generateSession,
                    "login",
                    clientCode=self._angel_config.client_code,
                    password=self._angel_config.password,
                    totp=totp,
                )
            finally:
                self._mark_api_call_completed()

            if not session_data:
                raise BrokerAuthenticationError("SmartAPI login returned empty session")

            data = session_data.get("data") or {}
            if not isinstance(data, dict):
                raise BrokerAuthenticationError(
                    f"SmartAPI login returned malformed session data: {session_data}"
                )
            self._session = session_data
            self._authenticated = True
            self._session_created_at = time.monotonic()
            auth_token = _strip_bearer(data.get("jwtToken", ""))
            refresh_token = data.get("refreshToken", "")
            self._jwt_token = auth_token
            self._refresh_token = refresh_token
            self._smartapi.setAccessToken(auth_token)
            self._smartapi.setRefreshToken(refresh_token)

            logger.info(
                "Angel One login successful",
                client_code=self._redact(self._angel_config.client_code),
            )
            return True
        except BrokerConnectionError:
            self._next_login_attempt_at = time.monotonic() + _LOGIN_RETRY_COOLDOWN_SECONDS
            raise
        except BrokerAuthenticationError:
            self._next_login_attempt_at = time.monotonic() + _LOGIN_RETRY_COOLDOWN_SECONDS
            raise
        except Exception as e:
            self._next_login_attempt_at = time.monotonic() + _LOGIN_RETRY_COOLDOWN_SECONDS
            raise BrokerAuthenticationError(f"Login failed: {e}") from e

    def _generate_totp(self) -> str:
        secret = self._angel_config.totp_secret
        if not secret:
            return ""
        try:
            import pyotp
            return pyotp.TOTP(secret).now()
        except ImportError:
            logger.warning("pyotp not installed; TOTP generation skipped")
            return ""

    def _ensure_session(self) -> None:
        if not self._authenticated or self._smartapi is None:
            raise BrokerAuthenticationError("Not authenticated. Call login() first.")
        self._ensure_fresh_session()

    # ------------------------------------------------------------------
    # Reconnect / session-refresh (P0-#12)
    # ------------------------------------------------------------------

    def _invalidate_session(self) -> None:
        self._authenticated = False
        self._session = None
        self._jwt_token = ""
        self._refresh_token = ""
        self._session_created_at = None

    def _reauth_and_retry(self) -> None:
        """Invalidate the current session and establish a fresh one."""
        self._invalidate_session()
        self._do_login()

    @staticmethod
    def _is_auth_error(response: Any) -> bool:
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
    def _is_rate_limit_error(response: Any) -> bool:
        """True when a SmartAPI response indicates an API rate limit."""
        from alpha.intelligence.market_data.angel_one_provider import (
            SharedSmartApiRateLimiter,
        )
        return SharedSmartApiRateLimiter.is_rate_limit_error(response)

    @staticmethod
    def _error_message(response: Any) -> str:
        if not isinstance(response, dict):
            return "unknown"
        return str(
            response.get("message")
            or response.get("errmsg")
            or response.get("errorcode")
            or "unknown"
        )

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

    def _ensure_fresh_session(self) -> None:
        """Re-login before the JWT expires so live calls avoid expired tokens."""
        exp = self._jwt_expiry()
        if exp is None:
            return
        if exp - time.time() >= self._angel_config.session_refresh_margin_seconds:
            return
        logger.info(
            "Angel One JWT nearing expiry; refreshing session",
            seconds_left=int(exp - time.time()),
        )
        self._reauth_and_retry()

    def _call_authenticated(
        self,
        func: Callable[..., Any],
        label: str,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """Invoke a SmartAPI call, re-authenticating once on an expired session.

        A rate-limit response raises ``BrokerApiError`` (fail-closed, no
        retry); an expired-session response invalidates the session, re-logs-in
        once, and retries the call. A failed re-auth raises.
        """
        if self._smartapi is None:
            raise BrokerAuthenticationError("Not authenticated. Call login() first.")
        try:
            response = self._call_with_timeout(func, label, *args, **kwargs)
        finally:
            self._mark_api_call_completed()
        if self._is_rate_limit_error(response):
            raise BrokerApiError(
                f"{label} rate-limited by Angel One: {self._error_message(response)}"
            )
        if self._is_auth_error(response):
            logger.warning(
                "Angel One session expired; re-authenticating and retrying",
                call=label,
                error_code=response.get("errorCode"),
                message=response.get("message"),
            )
            self._reauth_and_retry()
            try:
                response = self._call_with_timeout(func, label, *args, **kwargs)
            finally:
                self._mark_api_call_completed()
            if self._is_rate_limit_error(response):
                raise BrokerApiError(
                    f"{label} rate-limited by Angel One: {self._error_message(response)}"
                )
        return response

    async def _throttle_api(self, label: str) -> None:
        """Cooldown between order/quote API calls via shared rate limiter."""
        await self._rate_limiter.throttle(label)

    def _mark_api_call_completed(self) -> None:
        """Record that an API call just completed."""
        self._rate_limiter.mark_call_completed()

    def _call_with_timeout(
        self,
        func: Callable[..., Any],
        label: str,
        *args: Any,
        **kwargs: Any,
    ) -> Any:
        """Run a SmartAPI call behind a hard wall-clock timeout.

        Raises :class:`BrokerConnectionError` on timeout (fail-closed, never a
        spurious success). When disabled, calls the function directly.
        """
        return _run_with_timeout(
            func,
            self._angel_config.request_timeout_seconds,
            label,
            *args,
            **kwargs,
        )

    # ------------------------------------------------------------------
    # BrokerAdapter interface
    # ------------------------------------------------------------------

    async def submit_order(self, request: OrderRequest) -> OrderResult:
        self._assert_live_allowed()
        self._assert_not_closed()
        self._ensure_session()
        await self._throttle_api("submit_order")

        payload = self._build_payload(request)
        self._log_safe("Submitting order to Angel One", payload)

        try:
            response = self._call_authenticated(
                self._smartapi.placeOrder, "submit_order", payload
            )
        except (BrokerApiError, BrokerAuthenticationError, BrokerConnectionError):
            raise
        except Exception as e:
            raise BrokerApiError(f"Order submission failed: {e}") from e

        return self._normalize_order_response(request, response)

    async def cancel_order(self, client_order_id: str) -> bool:
        self._assert_live_allowed()
        self._assert_not_closed()
        self._ensure_session()
        await self._throttle_api("cancel_order")

        # Cancel with the variety the order was placed under (P0-#12) — never
        # a hardcoded NORMAL, which would fail for STOPLOSS orders.
        variety = self._order_meta.get(client_order_id, {}).get(
            "variety", self._angel_config.variety
        )
        try:
            response = self._call_authenticated(
                self._smartapi.cancelOrder,
                "cancel_order",
                variety,
                client_order_id,
            )
            if isinstance(response, dict):
                return bool(response.get("status", False))
            return False
        except Exception as e:
            logger.error("Cancel order failed", order_id=client_order_id, error=str(e))
            return False

    async def get_order_status(self, client_order_id: str) -> OrderResult | None:
        self._assert_live_allowed()
        self._assert_not_closed()
        self._ensure_session()
        await self._throttle_api("get_order_status")

        try:
            order_book = self._call_authenticated(
                self._smartapi.getOrderBook, "getOrderBook"
            )
        except (BrokerApiError, BrokerAuthenticationError, BrokerConnectionError):
            raise
        except Exception:
            return None

        if not isinstance(order_book, list):
            return None

        for entry in order_book:
            if (
                entry.get("orderid") == client_order_id
                or entry.get("clientorderid") == client_order_id
            ):
                return self._normalize_book_entry(entry)

        return None

    async def health_check(self) -> bool:
        try:
            if self._smartapi is None:
                return False
            await self._throttle_api("health_check")
            try:
                profile = self._call_with_timeout(
                    self._smartapi.getProfile, "health_check"
                )
            finally:
                self._mark_api_call_completed()
            return profile is not None
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def logout(self) -> bool:
        """Best-effort session logout.

        Invokes SmartAPI ``terminateSession`` behind a wall-clock budget so a
        hung remote session cannot block shutdown. Idempotent: safe to call
        repeatedly and safe when never authenticated or already closed.
        """
        if self._logged_out or not self._authenticated or self._smartapi is None:
            return True
        self._logged_out = True
        timeout = self._angel_config.logout_timeout_seconds
        try:
            if timeout > 0:
                response = _run_with_timeout(
                    self._smartapi.terminateSession,
                    timeout,
                    "logout",
                    clientCode=self._angel_config.client_code,
                )
            else:
                response = self._smartapi.terminateSession(
                    clientCode=self._angel_config.client_code
                )
            return bool(
                isinstance(response, dict) and response.get("status", False)
            )
        except Exception as e:
            logger.warning("Angel One logout failed", error=str(e))
            return False

    async def close(self) -> None:
        """Release the broker session (idempotent).

        Best-effort: logs out the live session if still authenticated and marks
        the adapter closed so no further live calls are accepted. Never raises
        on a broken, never-connected, or already-closed adapter.
        """
        if self._closed:
            return
        await self.logout()
        self._closed = True
        self._invalidate_session()
        self._smartapi = None
        logger.info("Angel One broker adapter closed")

    def _assert_not_closed(self) -> None:
        if self._closed:
            raise BrokerConnectionError(
                "Angel One broker adapter is closed; no further calls allowed"
            )

    # ------------------------------------------------------------------
    # P0-#12 broker capabilities
    # ------------------------------------------------------------------

    async def get_positions(self) -> list[BrokerPositionSnapshot] | None:
        """Return the broker's authoritative open positions (P0-#12).

        Fetches SmartAPI ``getPosition()`` and normalizes net quantity to
        :class:`BrokerPositionSnapshot`. Any unavailable, malformed, or
        non-finite feed returns ``None`` so the position reconciler fails
        closed (blocks new orders).
        """
        self._assert_live_allowed()
        self._assert_not_closed()
        self._ensure_session()
        await self._throttle_api("get_positions")

        try:
            response = self._call_authenticated(
                self._smartapi.getPosition, "getPositions"
            )
            return self._normalize_positions(response)
        except (BrokerApiError, BrokerAuthenticationError, BrokerConnectionError):
            raise
        except Exception as exc:
            logger.warning(
                "Angel One position fetch failed; failing closed",
                error=str(exc),
            )
            return None

    async def get_funds(self) -> BrokerFundsSnapshot | None:
        """Return the broker's authoritative funds/margin snapshot (P0-#12).

        Fetches SmartAPI ``getRMS()``. Any unavailable, malformed, or
        non-finite RMS data returns ``None`` (fail-closed) so the pre-trade
        gate treats funds as unverifiable.
        """
        self._assert_live_allowed()
        self._assert_not_closed()
        self._ensure_session()
        await self._throttle_api("get_funds")

        try:
            response = self._call_authenticated(
                self._smartapi.getRMS, "getRMS"
            )
            return self._normalize_funds(response)
        except (BrokerApiError, BrokerAuthenticationError, BrokerConnectionError):
            raise
        except Exception as exc:
            logger.warning(
                "Angel One funds fetch failed; funds unverifiable",
                error=str(exc),
            )
            return None

    async def modify_order(
        self,
        client_order_id: str,
        *,
        quantity: int | None = None,
        price: float | None = None,
        triggerprice: float | None = None,
        order_type: OrderType | None = None,
        time_in_force: TimeInForce | None = None,
    ) -> OrderResult:
        """Modify a previously submitted order (P0-#12).

        Uses the variety/order-type/product/duration recorded at submission
        time; modifying an unknown order fails closed with
        ``OrderValidationError``. ``quantity`` is required.
        """
        self._assert_live_allowed()
        self._assert_not_closed()
        self._ensure_session()
        await self._throttle_api("modify_order")

        meta = self._order_meta.get(client_order_id)
        if meta is None:
            raise OrderValidationError(
                f"Cannot modify unknown order {client_order_id}"
            )
        if quantity is None or quantity <= 0:
            raise OrderValidationError(
                "modify_order requires a positive quantity"
            )

        variety = meta["variety"]
        ordertype = (
            _order_type_str(order_type) if order_type is not None else meta["ordertype"]
        )
        producttype = meta["producttype"]
        duration = (
            _duration_str(time_in_force) if time_in_force is not None else meta["duration"]
        )
        new_price = price if price is not None else 0.0
        new_trigger = triggerprice if triggerprice is not None else 0.0

        try:
            response = self._call_authenticated(
                self._smartapi.modifyOrder,
                "modify_order",
                variety,
                client_order_id,
                ordertype,
                producttype,
                duration,
                new_price,
                quantity,
                new_trigger,
            )
        except (BrokerApiError, BrokerAuthenticationError, BrokerConnectionError):
            raise
        except Exception as e:
            raise BrokerApiError(f"Order modification failed: {e}") from e

        return self._normalize_modify_response(client_order_id, response)

    # ------------------------------------------------------------------
    # Payload building
    # ------------------------------------------------------------------

    def _variety_for(self, order_type: OrderType) -> str:
        """Angel variety for an order type (P0-#12, config-driven).

        STOPLOSS orders always use ``STOPLOSS`` variety (never the config
        default); plain orders use ``angel_one.variety``. Unknown order types
        fail closed.
        """
        if order_type in (OrderType.SL_MARKET, OrderType.SL_LIMIT):
            return "STOPLOSS"
        if order_type in (OrderType.MARKET, OrderType.LIMIT):
            return self._angel_config.variety
        raise OrderValidationError(
            f"Unsupported order type for Angel One: {order_type}"
        )

    def _build_payload(self, request: OrderRequest) -> dict[str, Any]:
        exchange = self._angel_config.exchange
        token = self._symbol_mapper.get_token(request.instrument, exchange)
        if token is None:
            from alpha.execution.exceptions import SymbolMappingError
            raise SymbolMappingError(
                f"Unknown symbol: {request.instrument} for exchange {exchange}"
            )

        order_type = _order_type_str(request.order_type)
        variety = self._variety_for(request.order_type)
        product_type = self._angel_config.product_type
        duration = _duration_str(request.time_in_force)

        payload: dict[str, Any] = {
            "exchange": exchange,
            "tradingsymbol": request.instrument,
            "symboltoken": token,
            "transactiontype": request.side.value,
            "quantity": request.quantity,
            "price": request.price if request.price > 0 else 0.0,
            "producttype": product_type,
            "ordertype": order_type,
            "variety": variety,
            "duration": duration,
        }

        if request.stop_price > 0:
            payload["triggerprice"] = request.stop_price

        self._order_meta[request.client_order_id] = {
            "variety": variety,
            "ordertype": order_type,
            "producttype": product_type,
            "duration": duration,
        }

        return payload

    # ------------------------------------------------------------------
    # Response normalization
    # ------------------------------------------------------------------

    def _normalize_order_response(self, request: OrderRequest, response: Any) -> OrderResult:
        return self._normalize_common_response(request.client_order_id or "", response)

    def _normalize_modify_response(self, client_order_id: str, response: Any) -> OrderResult:
        return self._normalize_common_response(client_order_id, response)

    @staticmethod
    def _normalize_common_response(client_order_id: str, response: Any) -> OrderResult:
        if isinstance(response, dict):
            status = response.get("status", "")
            error_msg = response.get("message", response.get("errmsg", ""))

            if status == "error" or error_msg:
                return OrderResult(
                    client_order_id=client_order_id,
                    status=OrderStatus.REJECTED,
                    reject_reason=error_msg or "Unknown broker error",
                )

            broker_order_id = response.get("data", {}).get("orderid", "")
            if broker_order_id:
                return OrderResult(
                    client_order_id=client_order_id,
                    broker_order_id=broker_order_id,
                    status=OrderStatus.SUBMITTED,
                )

        return OrderResult(
            client_order_id=client_order_id,
            status=OrderStatus.SUBMITTED,
        )

    def _normalize_book_entry(self, entry: dict[str, Any]) -> OrderResult:
        raw_status = (entry.get("status", "") or "").lower()
        status = _ANGEL_STATUS_MAP.get(raw_status, OrderStatus.CREATED)

        fills = []
        filled_qty = int(entry.get("filledqty", entry.get("quantity", 0)))
        avg_price = float(entry.get("avgprice", entry.get("averageprice", 0.0)))

        if filled_qty > 0 and avg_price > 0:
            fills.append(Fill(
                order_id=entry.get("orderid", entry.get("clientorderid", "")),
                quantity=filled_qty,
                price=avg_price,
            ))

        return OrderResult(
            client_order_id=entry.get("clientorderid", ""),
            broker_order_id=entry.get("orderid", ""),
            status=status,
            filled_quantity=filled_qty,
            avg_fill_price=avg_price,
            fills=fills,
            reject_reason=entry.get("rejectionreason", entry.get("statusmessage", "")),
        )

    def _normalize_positions(self, response: Any) -> list[BrokerPositionSnapshot]:
        """Validate and normalize a SmartAPI position feed.

        Raises:
            ValueError: if the feed is malformed or any entry cannot be parsed.
        """
        if isinstance(response, dict):
            response = response.get("data", response)
        if not isinstance(response, list):
            raise ValueError(
                f"expected a list of positions, got {type(response).__name__}"
            )
        positions: list[BrokerPositionSnapshot] = []
        for idx, entry in enumerate(response):
            if not isinstance(entry, dict):
                raise ValueError(f"position {idx} is not an object")
            net_qty = self._to_int(entry.get("netqty"))
            if net_qty is None:
                raise ValueError(f"position {idx} has non-numeric netqty")
            if net_qty == 0:
                continue
            instrument = entry.get("tradingsymbol") or ""
            if not instrument:
                raise ValueError(f"position {idx} has an empty tradingsymbol")
            avg_price = self._to_float(entry.get("netavgprice"))
            if avg_price is None or avg_price < 0 or not math.isfinite(avg_price):
                raise ValueError(f"position {idx} has invalid netavgprice")
            side = TradeSide.BUY if net_qty > 0 else TradeSide.SELL
            positions.append(
                BrokerPositionSnapshot(
                    instrument=instrument,
                    side=side,
                    quantity=abs(net_qty),
                    avg_entry_price=avg_price,
                )
            )
        return positions

    def _normalize_funds(self, response: Any) -> BrokerFundsSnapshot | None:
        """Parse a SmartAPI RMS response into a verifiable funds snapshot.

        Returns None when the response is missing, malformed, or carries
        non-finite values (fail-closed: funds unverifiable).
        """
        data = response.get("data") if isinstance(response, dict) else None
        entries: list[Any]
        if isinstance(data, dict):
            entries = [data]
        elif isinstance(data, list):
            entries = data
        else:
            return None

        for entry in entries:
            if not isinstance(entry, dict):
                return None
            cash = self._to_float(
                entry.get("availablecash") or entry.get("availableintradaycash")
            )
            margin = self._to_float(entry.get("net") or entry.get("availablemargin"))
            if cash is None or margin is None:
                continue
            if (
                not math.isfinite(cash)
                or not math.isfinite(margin)
                or cash < 0
                or margin < 0
            ):
                return None
            return BrokerFundsSnapshot(
                cash=cash,
                margin_available=margin,
                currency="INR",
            )
        return None

    @staticmethod
    def _to_int(value: Any) -> int | None:
        try:
            return int(value)
        except (TypeError, ValueError):
            return None

    @staticmethod
    def _to_float(value: Any) -> float | None:
        if value is None:
            return None
        try:
            return float(value)
        except (TypeError, ValueError):
            return None

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _redact(value: str, keep_last: int = 4) -> str:
        if not value:
            return ""
        if len(value) <= keep_last:
            return "*" * len(value)
        return "*" * (len(value) - keep_last) + value[-keep_last:]

    def _log_safe(self, message: str, payload: dict[str, Any]) -> None:
        safe = {
            k: (
                self._redact(v)
                if k.lower() in ("password", "token", "totp", "secret", "api_key")
                else v
            )
            for k, v in payload.items()
        }
        logger.info(message, payload=safe)


def _duration_str(time_in_force: TimeInForce) -> str:
    return "IOC" if time_in_force == TimeInForce.IOC else "DAY"
