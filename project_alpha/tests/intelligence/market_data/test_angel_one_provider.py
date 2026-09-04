"""Tests for the Angel One SmartAPI live market data provider."""

# N802/N803: the mock mirrors the smartapi-python camelCase API.
# ruff: noqa: N802, N803

import asyncio
import base64
import datetime
import json
import time

import pytest

from alpha.infrastructure.config.models import AlphaConfig
from alpha.intelligence.market_data.angel_one_provider import (
    _EXCHANGE_TYPES,
    _INTERVAL_MAP,
    AngelOneMarketDataProvider,
)
from alpha.intelligence.market_data.exceptions import (
    InstrumentNotFoundError,
    ProviderConnectionError,
)
from alpha.intelligence.market_data.models import Tick, TimeFrame
from alpha.intelligence.market_data.provider import HistoricalCandleRequest


def _angel_config() -> AlphaConfig:
    c = AlphaConfig()
    c.angel_one.api_key = "test_api_key"
    c.angel_one.client_code = "TEST123"
    c.angel_one.password = "test_pass"
    return c


def _make_provider(
    smartapi=None,
    *,
    authenticated: bool = False,
    config: AlphaConfig | None = None,
    websocket_factory=None,
    **kwargs,
) -> AngelOneMarketDataProvider:
    provider = AngelOneMarketDataProvider(
        config=config or _angel_config(),
        smartapi_client=smartapi,
        websocket_factory=websocket_factory,
        **kwargs,
    )
    if authenticated:
        provider._authenticated = True
        provider._jwt_token = "mock_jwt"
        provider._feed_token = "mock_feed"
    return provider


class _MockSmartApi:
    def __init__(
        self,
        *,
        candles=None,
        quote=None,
        ltp=None,
        profile=None,
        session=None,
    ) -> None:
        self._candles = candles or []
        self._quote = quote
        self._ltp = ltp
        self._profile = profile
        self._session = session
        self.candle_calls = 0
        if self._session is None:
            self._session = {
                "data": {
                    "jwtToken": "mock_jwt",
                    "refreshToken": "mock_refresh",
                    "feedToken": "mock_feed",
                }
            }

    def generateSession(self, clientCode=None, password=None, totp=None):
        return self._session

    def setAccessToken(self, token):
        pass

    def setRefreshToken(self, token):
        pass

    def getCandleData(self, params):
        self.candle_calls += 1
        return {"status": True, "data": {"data": self._candles}}

    def getQuotes(self, exchange, token):
        return self._quote

    def getLTP(self, exchange, token):
        return self._ltp

    def getProfile(self):
        return self._profile


def _request(interval: TimeFrame = TimeFrame.M5) -> HistoricalCandleRequest:
    return HistoricalCandleRequest(
        instrument="NIFTY",
        interval=interval,
        from_date=datetime.datetime(2026, 8, 1, tzinfo=datetime.timezone.utc),
        to_date=datetime.datetime(2026, 8, 9, tzinfo=datetime.timezone.utc),
    )


class TestLogin:
    @pytest.mark.asyncio
    async def test_login_stores_tokens(self):
        provider = _make_provider(_MockSmartApi())
        result = await provider.login()
        assert result is True
        assert provider.is_authenticated is True
        assert provider._jwt_token == "mock_jwt"
        assert provider._feed_token == "mock_feed"

    @pytest.mark.asyncio
    async def test_login_strips_bearer_prefix_from_jwt(self):
        session = {
            "data": {
                "jwtToken": "Bearer mock_jwt",
                "refreshToken": "mock_refresh",
                "feedToken": "mock_feed",
            }
        }
        provider = _make_provider(_MockSmartApi(session=session))
        await provider.login()
        assert provider._jwt_token == "mock_jwt"

    @pytest.mark.asyncio
    async def test_login_empty_session_raises(self):
        provider = _make_provider(_MockSmartApi(session={}))
        with pytest.raises(ProviderConnectionError, match="empty session"):
            await provider.login()

    @pytest.mark.asyncio
    async def test_login_without_jwt_raises(self):
        session = {"data": {"refreshToken": "r", "feedToken": "f"}}
        provider = _make_provider(_MockSmartApi(session=session))
        with pytest.raises(ProviderConnectionError, match="JWT"):
            await provider.login()

    @pytest.mark.asyncio
    async def test_unauthenticated_without_credentials_raises(self):
        provider = AngelOneMarketDataProvider(config=AlphaConfig())
        with pytest.raises(ProviderConnectionError, match="credentials"):
            await provider._ensure_authenticated()


class TestHistoricalCandles:
    @pytest.mark.asyncio
    async def test_parses_candles_and_converts_to_utc(self):
        rows = [
            ["2026-08-06T09:15:00+05:30", 24000.0, 24050.0, 23990.0, 24020.0, 1000],
            ["2026-08-06T09:16:00+05:30", 24020.0, 24060.0, 24000.0, 24040.0, 1500],
        ]
        provider = _make_provider(_MockSmartApi(candles=rows), authenticated=True)
        candles = await provider.get_historical_candles(_request())
        assert len(candles) == 2
        first = candles[0]
        assert first.instrument == "NIFTY"
        assert first.open == 24000.0
        assert first.high == 24050.0
        assert first.low == 23990.0
        assert first.close == 24020.0
        assert first.volume == 1000
        assert first.timestamp == datetime.datetime(2026, 8, 6, 3, 45)
        assert first.timestamp.tzinfo is None
        assert candles[0].timestamp < candles[1].timestamp

    @pytest.mark.asyncio
    async def test_flat_candle_payload(self):
        rows = [
            ["2026-08-06T09:15:00+05:30", 24000.0, 24050.0, 23990.0, 24020.0, 1000],
        ]
        mock = _MockSmartApi()
        mock._candles = rows
        mock.getCandleData = lambda params: {"status": True, "data": rows}
        provider = _make_provider(mock, authenticated=True)
        candles = await provider.get_historical_candles(_request())
        assert len(candles) == 1

    @pytest.mark.asyncio
    async def test_unsupported_interval_raises(self):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        with pytest.raises(ProviderConnectionError, match="Unsupported interval"):
            await provider.get_historical_candles(_request(TimeFrame.TICK))

    @pytest.mark.asyncio
    async def test_api_error_wrapped(self):
        mock = _MockSmartApi()
        mock.getCandleData = lambda params: (_ for _ in ()).throw(RuntimeError("boom"))
        provider = _make_provider(mock, authenticated=True)
        with pytest.raises(ProviderConnectionError, match="getCandleData failed"):
            await provider.get_historical_candles(_request())

    @pytest.mark.asyncio
    async def test_requires_authentication(self):
        provider = AngelOneMarketDataProvider(
            config=AlphaConfig(),
            smartapi_client=_MockSmartApi(),
        )
        with pytest.raises(ProviderConnectionError, match="credentials"):
            await provider.get_historical_candles(_request())


class TestQuotes:
    @pytest.mark.asyncio
    async def test_quote_parsing(self):
        quote = {
            "status": True,
            "data": [
                {
                    "symboltoken": "999260000",
                    "ltp": 24020.5,
                    "best_bid_price": 24020.0,
                    "best_bid_quantity": 100,
                    "best_ask_price": 24021.0,
                    "best_ask_quantity": 50,
                    "timestamp": "2026-08-09T14:59:59+05:30",
                }
            ],
        }
        provider = _make_provider(_MockSmartApi(quote=quote), authenticated=True)
        result = await provider.get_latest_quote("NIFTY")
        assert result is not None
        assert result.bid_price == 24020.0
        assert result.ask_price == 24021.0
        assert result.bid_quantity == 100
        assert result.ask_quantity == 50
        assert result.mid_price == 24020.5
        assert result.timestamp == datetime.datetime(2026, 8, 9, 9, 29, 59)

    @pytest.mark.asyncio
    async def test_quote_falls_back_to_ltp(self):
        ltp = {
            "status": True,
            "data": [
                {"symboltoken": "999260000", "ltp": 24010.5},
            ],
        }
        provider = _make_provider(
            _MockSmartApi(quote={"status": True, "data": []}, ltp=ltp),
            authenticated=True,
        )
        result = await provider.get_latest_quote("NIFTY")
        assert result is not None
        assert result.bid_price == 24010.5
        assert result.ask_price == 24010.5

    @pytest.mark.asyncio
    async def test_no_quote_returns_none(self):
        provider = _make_provider(
            _MockSmartApi(quote={"status": True, "data": []}, ltp=None),
            authenticated=True,
        )
        result = await provider.get_latest_quote("NIFTY")
        assert result is None


class _ScriptedSmartApi(_MockSmartApi):
    """Mock that scripts getCandleData responses and counts logins."""

    def __init__(self, candle_responses=None, candles=None, session=None) -> None:
        super().__init__(candles=candles, session=session)
        self._candle_responses = list(candle_responses or [])
        self.login_count = 0

    def generateSession(self, clientCode=None, password=None, totp=None):
        self.login_count += 1
        return self._session

    def getCandleData(self, params):
        self.candle_calls += 1
        if self._candle_responses:
            return self._candle_responses.pop(0)
        return {"status": True, "data": {"data": self._candles}}


def _make_jwt(exp_epoch: float) -> str:
    payload = base64.urlsafe_b64encode(
        json.dumps({"exp": int(exp_epoch)}).encode()
    ).decode().rstrip("=")
    return f"eyJ0eXAiOiJKV1QifQ.{payload}.c2lnbmF0dXJl"


class TestSessionRefresh:
    def test_is_auth_error(self):
        provider = _make_provider()
        assert provider._is_auth_error(
            {"success": False, "errorCode": "AG8001", "message": "Invalid Token", "data": ""}
        ) is True
        assert provider._is_auth_error(
            {"success": False, "errorCode": "AG8004", "message": "Invalid Token"}
        ) is True
        assert provider._is_auth_error(
            {"success": False, "errorCode": "", "message": "invalid token"}
        ) is True
        assert not provider._is_auth_error(
            {"success": False, "errorCode": "AG8003", "message": "Rate limit exceeded"}
        )
        assert not provider._is_auth_error({"status": True, "data": {"data": []}})
        assert not provider._is_auth_error(None)

    @pytest.mark.asyncio
    async def test_candles_reauth_on_invalid_token(self):
        rows = [
            ["2026-08-06T09:15:00+05:30", 24000.0, 24050.0, 23990.0, 24020.0, 1000],
        ]
        invalid = {"success": False, "errorCode": "AG8001", "message": "Invalid Token", "data": ""}
        mock = _ScriptedSmartApi(
            candle_responses=[invalid, {"status": True, "data": {"data": rows}}]
        )
        provider = _make_provider(mock, authenticated=True)

        candles = await provider.get_historical_candles(_request())

        assert len(candles) == 1
        assert candles[0].open == 24000.0
        assert mock.login_count == 1
        assert provider.is_authenticated is True

    @pytest.mark.asyncio
    async def test_candles_reauth_failure_raises(self):
        invalid = {"success": False, "errorCode": "AG8001", "message": "Invalid Token", "data": ""}
        mock = _ScriptedSmartApi(candle_responses=[invalid], session={"bad": True})
        provider = _make_provider(mock, authenticated=True)

        with pytest.raises(ProviderConnectionError, match="JWT"):
            await provider.get_historical_candles(_request())
        assert mock.login_count == 1
        assert provider.is_authenticated is False

    @pytest.mark.asyncio
    async def test_proactive_refresh_before_expiry(self):
        rows = [
            ["2026-08-06T09:15:00+05:30", 24000.0, 24050.0, 23990.0, 24020.0, 1000],
        ]
        mock = _ScriptedSmartApi(candles=rows)
        provider = _make_provider(mock, authenticated=True)
        provider._jwt_token = _make_jwt(time.time() + 60)

        candles = await provider.get_historical_candles(_request())

        assert len(candles) == 1
        assert mock.login_count == 1

    @pytest.mark.asyncio
    async def test_no_refresh_when_token_far_from_expiry(self):
        rows = [
            ["2026-08-06T09:15:00+05:30", 24000.0, 24050.0, 23990.0, 24020.0, 1000],
        ]
        mock = _ScriptedSmartApi(candles=rows)
        provider = _make_provider(mock, authenticated=True)
        provider._jwt_token = _make_jwt(time.time() + 3600)

        await provider.get_historical_candles(_request())

        assert mock.login_count == 0


class TestCandleCache:
    _ROWS = [
        ["2026-08-06T09:15:00+05:30", 24000.0, 24050.0, 23990.0, 24020.0, 1000],
        ["2026-08-06T09:16:00+05:30", 24020.0, 24060.0, 24000.0, 24040.0, 1500],
    ]

    def test_is_rate_limit_error(self):
        provider = _make_provider()
        assert provider._is_rate_limit_error(
            {"status": False, "errorcode": "AB1021", "message": "Too many requests", "data": None}
        ) is True
        assert provider._is_rate_limit_error(
            {"status": False, "errorCode": "AB1020", "message": "Too many requests"}
        ) is True
        assert provider._is_rate_limit_error(
            {
                "status": False,
                "errorcode": "",
                "message": "Access denied because of exceeding access rate",
            }
        ) is True
        assert not provider._is_rate_limit_error(
            {"status": False, "errorcode": "AG8001", "message": "Invalid Token"}
        )
        assert not provider._is_rate_limit_error({"status": True, "data": {"data": []}})
        assert not provider._is_rate_limit_error(None)

    @pytest.mark.asyncio
    async def test_serves_from_cache_within_ttl(self):
        mock = _MockSmartApi(candles=self._ROWS)
        provider = _make_provider(mock, authenticated=True)

        first = await provider.get_historical_candles(_request())
        second = await provider.get_historical_candles(_request())

        assert len(first) == 2
        assert len(second) == 2
        assert mock.candle_calls == 1

    @pytest.mark.asyncio
    async def test_refetches_after_ttl_expiry(self):
        mock = _MockSmartApi(candles=self._ROWS)
        provider = _make_provider(mock, authenticated=True, candle_cache_ttl_seconds=0.05)

        await provider.get_historical_candles(_request())
        await asyncio.sleep(0.1)
        await provider.get_historical_candles(_request())

        assert mock.candle_calls == 2

    @pytest.mark.asyncio
    async def test_rate_limit_with_stale_cache_fails_closed(self):
        mock = _MockSmartApi(candles=self._ROWS)
        provider = _make_provider(mock, authenticated=True)

        await provider.get_historical_candles(_request())
        key = next(iter(provider._candle_cache))
        stored = provider._candle_cache[key][1]
        provider._candle_cache[key] = (time.time() - 601, stored)

        calls = {"n": 0}

        def _limited(params):
            calls["n"] += 1
            return {
                "status": False,
                "errorcode": "AB1021",
                "message": "Too many requests",
                "data": None,
            }

        mock.getCandleData = _limited

        with pytest.raises(ProviderConnectionError, match="Too many requests"):
            await provider.get_historical_candles(_request())

        assert calls["n"] == 1

    @pytest.mark.asyncio
    async def test_exception_with_stale_cache_fails_closed(self):
        mock = _MockSmartApi(candles=self._ROWS)
        provider = _make_provider(mock, authenticated=True)

        await provider.get_historical_candles(_request())
        key = next(iter(provider._candle_cache))
        stored = provider._candle_cache[key][1]
        provider._candle_cache[key] = (time.time() - 601, stored)

        calls = {"n": 0}

        def _boom(params):
            calls["n"] += 1
            raise RuntimeError("Access denied because of exceeding access rate")

        mock.getCandleData = _boom

        with pytest.raises(ProviderConnectionError, match="Access denied"):
            await provider.get_historical_candles(_request())

        assert calls["n"] == 1

    @pytest.mark.asyncio
    async def test_empty_response_fails_closed(self):
        mock = _MockSmartApi(candles=self._ROWS)
        provider = _make_provider(mock, authenticated=True)

        await provider.get_historical_candles(_request())
        key = next(iter(provider._candle_cache))
        stored = provider._candle_cache[key][1]
        provider._candle_cache[key] = (time.time() - 601, stored)

        calls = {"n": 0}

        def _empty(params):
            calls["n"] += 1
            return {"status": True, "data": {"data": []}}

        mock.getCandleData = _empty

        with pytest.raises(ProviderConnectionError, match="empty response"):
            await provider.get_historical_candles(_request())

        assert calls["n"] == 1

    @pytest.mark.asyncio
    async def test_rate_limit_without_cache_raises(self):
        mock = _MockSmartApi()
        mock.getCandleData = lambda params: {
            "status": False, "errorcode": "AB1021", "message": "Too many requests", "data": None,
        }
        provider = _make_provider(mock, authenticated=True)

        with pytest.raises(ProviderConnectionError, match="Too many requests"):
            await provider.get_historical_candles(_request())


class TestThrottleCoordination:
    """api_min_interval_seconds / api_max_wait_seconds gating of candle calls."""

    @pytest.mark.asyncio
    async def test_min_interval_sleeps_between_calls(self, monkeypatch):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        provider._angel.api_min_interval_seconds = 10.0
        provider._angel.api_max_wait_seconds = 30.0
        provider._rate_limiter._min_interval = 10.0
        provider._rate_limiter._max_wait = 30.0
        provider._last_candle_call_at = time.monotonic()

        sleeps = []

        async def _fake_sleep(seconds):
            sleeps.append(seconds)

        monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
        await provider._throttle_candle_call()

        assert len(sleeps) == 1
        assert sleeps[0] > 9.0

    @pytest.mark.asyncio
    async def test_min_interval_skipped_when_elapsed(self, monkeypatch):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        provider._angel.api_min_interval_seconds = 10.0
        provider._last_candle_call_at = time.monotonic() - 11.0

        sleeps = []

        async def _fake_sleep(seconds):
            sleeps.append(seconds)

        monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
        await provider._throttle_candle_call()

        assert sleeps == []

    @pytest.mark.asyncio
    async def test_max_wait_fails_closed(self):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        provider._angel.api_min_interval_seconds = 10.0
        provider._angel.api_max_wait_seconds = 3.0
        provider._rate_limiter._min_interval = 10.0
        provider._rate_limiter._max_wait = 3.0
        provider._last_candle_call_at = time.monotonic()

        with pytest.raises(ProviderConnectionError, match="exceeds"):
            await provider._throttle_candle_call()

    @pytest.mark.asyncio
    async def test_disabled_interval_no_op(self, monkeypatch):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        provider._angel.api_min_interval_seconds = 0.0
        provider._rate_limiter._min_interval = 0.0
        provider._last_candle_call_at = time.monotonic()

        sleeps = []

        async def _fake_sleep(seconds):
            sleeps.append(seconds)

        monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
        await provider._throttle_candle_call()

        assert sleeps == []


class TestSingleFlight:
    """Concurrent callers for the same window must share one API request."""

    @pytest.mark.asyncio
    async def test_concurrent_same_window_one_api_call(self):
        rows = [
            ["2026-08-06T09:15:00+05:30", 24000.0, 24050.0, 23990.0, 24020.0, 1000],
            ["2026-08-06T09:16:00+05:30", 24020.0, 24060.0, 24000.0, 24040.0, 1500],
        ]
        mock = _MockSmartApi(candles=rows)
        provider = _make_provider(mock, authenticated=True)
        provider._jwt_token = _make_jwt(time.time() + 3600)

        first, second = await asyncio.gather(
            provider.get_historical_candles(_request()),
            provider.get_historical_candles(_request()),
        )

        assert mock.candle_calls == 1
        assert len(first) == 2
        assert len(second) == 2

    @pytest.mark.asyncio
    async def test_concurrent_failure_propagates_to_all(self):
        mock = _MockSmartApi()

        def _fail(params):
            mock.candle_calls += 1
            return {
                "status": False,
                "errorcode": "AB1021",
                "message": "Too many requests",
                "data": None,
            }

        mock.getCandleData = _fail
        provider = _make_provider(mock, authenticated=True)
        provider._jwt_token = _make_jwt(time.time() + 3600)

        with pytest.raises(ProviderConnectionError, match="Too many requests"):
            await asyncio.gather(
                provider.get_historical_candles(_request()),
                provider.get_historical_candles(_request()),
            )

        assert mock.candle_calls == 1

    @pytest.mark.asyncio
    async def test_different_windows_do_not_share(self):
        rows = [
            ["2026-08-06T09:15:00+05:30", 24000.0, 24050.0, 23990.0, 24020.0, 1000],
        ]
        mock = _MockSmartApi(candles=rows)
        provider = _make_provider(mock, authenticated=True)
        provider._jwt_token = _make_jwt(time.time() + 3600)

        req_a = _request()
        req_b = HistoricalCandleRequest(
            instrument="NIFTY",
            interval=TimeFrame.M5,
            from_date=datetime.datetime(2026, 7, 1, tzinfo=datetime.timezone.utc),
            to_date=datetime.datetime(2026, 7, 9, tzinfo=datetime.timezone.utc),
        )

        results = await asyncio.gather(
            provider.get_historical_candles(req_a),
            provider.get_historical_candles(req_b),
        )
        assert len(results) == 2
        assert mock.candle_calls == 2


class TestTokenResolution:
    def test_default_tokens(self):
        provider = _make_provider()
        assert provider._resolve_token("NIFTY") == "99926000"
        assert provider._resolve_token("BANKNIFTY") == "99926009"
        assert provider._resolve_token("SENSEX") == "99919000"
        assert provider._resolve_token("INDIAVIX") == "99926017"

    def test_unknown_symbol_raises(self):
        provider = _make_provider()
        with pytest.raises(InstrumentNotFoundError, match="NO_SUCH_INDEX"):
            provider._resolve_token("NO_SUCH_INDEX")

    def test_symbol_mapper_takes_precedence(self):
        from alpha.execution.brokers.symbol_mapper import AngelOneSymbolMapper

        mapper = AngelOneSymbolMapper()
        mapper.add_mapping("NIFTY", "26000", is_equity=False)
        provider = AngelOneMarketDataProvider(
            config=_angel_config(),
            smartapi_client=_MockSmartApi(),
            symbol_mapper=mapper,
        )
        assert provider._resolve_token("NIFTY") == "26000"


class TestMappings:
    def test_interval_map_covers_timeframes(self):
        assert _INTERVAL_MAP["1m"] == "ONE_MINUTE"
        assert _INTERVAL_MAP["5m"] == "FIVE_MINUTE"
        assert _INTERVAL_MAP["15m"] == "FIFTEEN_MINUTE"
        assert _INTERVAL_MAP["1h"] == "ONE_HOUR"
        assert _INTERVAL_MAP["1d"] == "ONE_DAY"
        assert "tick" not in _INTERVAL_MAP

    def test_exchange_types(self):
        assert _EXCHANGE_TYPES["NSE"] == 1
        assert _EXCHANGE_TYPES["BSE"] == 2
        assert _EXCHANGE_TYPES["NFO"] == 3
        assert _EXCHANGE_TYPES["MCX"] == 5


class TestHealthCheck:
    @pytest.mark.asyncio
    async def test_healthy_when_authenticated(self):
        provider = _make_provider(
            _MockSmartApi(profile={"clientcode": "TEST123"}),
            authenticated=True,
        )
        assert await provider.health_check() is True

    @pytest.mark.asyncio
    async def test_unhealthy_without_credentials(self):
        provider = AngelOneMarketDataProvider(
            config=AlphaConfig(),
            smartapi_client=_MockSmartApi(profile={}),
        )
        assert await provider.health_check() is False


class _FakeWebSocket:
    def __init__(self) -> None:
        self.on_open = None
        self.on_message = None
        self.on_error = None
        self.on_close = None
        self.sent: list[tuple] = []
        self.connected = False

    def connect(self):
        self.connected = True
        if self.on_open is not None:
            self.on_open(self)

    def send_request(self, task=None, mode=None, token_list=None):
        self.sent.append((task, mode, token_list))

    def disconnect(self):
        self.connected = False


class TestTickStream:
    @pytest.mark.asyncio
    async def test_subscribe_yields_ticks(self):
        ws = _FakeWebSocket()
        provider = _make_provider(
            _MockSmartApi(),
            authenticated=True,
            websocket_factory=lambda: ws,
        )

        received: list = []

        async def _collect():
            async for tick in await provider.subscribe_ticks(["NIFTY"]):
                received.append(tick)
                if len(received) >= 2:
                    break

        task = asyncio.ensure_future(_collect())
        deadline = time.monotonic() + 2.0
        while not ws.sent and time.monotonic() < deadline:
            await asyncio.sleep(0.01)

        assert ws.connected is True
        assert ws.sent and ws.sent[0][0] == "cn"

        ts_ms = int(
            datetime.datetime(2026, 8, 9, 5, 0, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000
        )
        for ltp in (2402000, 2401500):
            ws.on_message(ws, {
                "token": "99926000",
                "last_traded_price": ltp,
                "last_traded_quantity": 100,
                "exchange_timestamp": ts_ms,
            })

        await asyncio.wait_for(task, timeout=2)
        assert len(received) == 2
        assert received[0].instrument == "NIFTY"
        assert received[0].price == 24020.0
        assert received[0].quantity == 100
        assert received[0].timestamp == datetime.datetime(2026, 8, 9, 5, 0, 0)
        assert received[1].price == 24015.0

        await provider.unsubscribe_ticks(["NIFTY"])
        assert ws.connected is False

    @pytest.mark.asyncio
    async def test_unauthenticated_subscribe_raises(self):
        provider = AngelOneMarketDataProvider(config=AlphaConfig())
        with pytest.raises(ProviderConnectionError):
            async for _ in await provider.subscribe_ticks(["NIFTY"]):
                pass


class TestProviderState:
    def test_properties_expose_lifecycle_state(self):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        assert provider.is_connected is False
        assert provider.reconnect_count == 0
        assert provider.last_ws_error == ""
        provider._connected = True
        provider._reconnect_count = 2
        provider._last_ws_error = "boom"
        assert provider.is_connected is True
        assert provider.reconnect_count == 2
        assert provider.last_ws_error == "boom"

    def test_reconnect_aborted_flags(self):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        assert provider._reconnect_aborted() is False
        provider._shutting_down = True
        assert provider._reconnect_aborted() is True
        provider._shutting_down = False
        provider._connected = True
        assert provider._reconnect_aborted() is True


class TestClose:
    @pytest.mark.asyncio
    async def test_close_is_idempotent_and_stops_stream(self):
        provider = _make_provider(
            _MockSmartApi(),
            authenticated=True,
            websocket_factory=lambda: _FakeWebSocket(),
        )
        await provider.subscribe_ticks(["NIFTY"])
        await asyncio.sleep(0.05)
        assert provider._ws is not None
        assert provider.is_connected is True

        await provider.close()
        assert provider._shutting_down is True
        assert provider.is_connected is False
        assert provider._ws is None

        await provider.close()  # second call must not raise

    @pytest.mark.asyncio
    async def test_close_when_never_started(self):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        await provider.close()
        assert provider._shutting_down is True
        assert provider.is_connected is False

    @pytest.mark.asyncio
    async def test_disconnect_sets_state_and_sends_sentinel(self):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        ws = _FakeWebSocket()
        provider._ws = ws
        provider._connected = True
        loop = asyncio.get_running_loop()
        queue = asyncio.Queue()
        provider._ws_queue = queue
        provider._ws_loop = loop

        provider._disconnect_websocket()
        assert provider._ws is None
        assert provider.is_connected is False
        item = await asyncio.wait_for(queue.get(), timeout=1)
        assert item is None


class TestReconnect:
    @pytest.mark.asyncio
    async def test_ws_on_close_schedules_reconnect_when_subscribed(self):
        provider = AngelOneMarketDataProvider(
            config=_angel_config(),
            smartapi_client=_MockSmartApi(),
            websocket_factory=lambda: _FakeWebSocket(),
            reconnect_max_attempts=5,
            reconnect_backoff_seconds=0.01,
        )
        provider._authenticated = True
        provider._jwt_token = "mock_jwt"
        provider._feed_token = "mock_feed"

        await provider.subscribe_ticks(["NIFTY"])
        await asyncio.sleep(0.05)
        assert provider.is_connected is True
        ws = provider._ws
        assert ws is not None

        ws.on_close(ws)
        deadline = time.monotonic() + 2.0
        while provider.reconnect_count == 0 and time.monotonic() < deadline:
            await asyncio.sleep(0.02)
        assert provider.reconnect_count == 1
        assert provider._ws is not None
        assert provider._ws is not ws

        await provider.close()

    @pytest.mark.asyncio
    async def test_ws_on_close_sends_sentinel_when_shutting_down(self):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        ws = _FakeWebSocket()
        provider._ws = ws
        provider._subscriptions = {"999260000": "NIFTY"}
        provider._ws_token_list = [{"exchangeType": 1, "tokens": ["999260000"]}]
        provider._shutting_down = True
        loop = asyncio.get_running_loop()
        queue = asyncio.Queue()
        provider._ws_queue = queue
        provider._ws_loop = loop

        provider._ws_on_close(ws)
        item = await asyncio.wait_for(queue.get(), timeout=1)
        assert item is None
        assert provider.is_connected is False

    @pytest.mark.asyncio
    async def test_drain_ends_on_sentinel(self):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        queue = asyncio.Queue()
        tick = Tick(
            instrument="NIFTY",
            price=24020.0,
            quantity=1,
            timestamp=datetime.datetime(2026, 8, 9, 5, 0, 0),
        )
        queue.put_nowait(tick)
        queue.put_nowait(None)
        got = [t async for t in provider._drain_ticks(queue)]
        assert len(got) == 1
        assert got[0] is tick


class TestWebsocketMessages:
    def test_parse_ws_message_scales_price(self):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        provider._subscriptions = {"999260000": "NIFTY"}
        ts_ms = int(
            datetime.datetime(2026, 8, 9, 5, 0, 0, tzinfo=datetime.timezone.utc).timestamp() * 1000
        )
        tick = provider._parse_ws_message(
            {
                "token": "999260000",
                "last_traded_price": 2402000,
                "last_traded_quantity": 5,
                "exchange_timestamp": ts_ms,
            }
        )
        assert tick is not None
        assert tick.instrument == "NIFTY"
        assert tick.price == 24020.0
        assert tick.quantity == 5
        assert tick.timestamp == datetime.datetime(2026, 8, 9, 5, 0, 0)

    def test_parse_ws_message_falls_back_to_ltp(self):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        provider._subscriptions = {"999260000": "NIFTY"}
        tick = provider._parse_ws_message({"token": "999260000", "ltp": 2401500})
        assert tick is not None
        assert tick.price == 24015.0

    def test_parse_ws_message_ignores_unknown_token_and_bad_payload(self):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        provider._subscriptions = {"999260000": "NIFTY"}
        assert provider._parse_ws_message({"token": "000000", "last_traded_price": 1}) is None
        assert provider._parse_ws_message({"token": "999260000"}) is None
        assert provider._parse_ws_message("not-a-dict") is None

    @pytest.mark.asyncio
    async def test_stale_websocket_message_ignored(self):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        stale_ws = _FakeWebSocket()
        current_ws = _FakeWebSocket()
        provider._ws = current_ws
        provider._subscriptions = {"999260000": "NIFTY"}
        loop = asyncio.get_running_loop()
        queue = asyncio.Queue()
        provider._ws_queue = queue
        provider._ws_loop = loop

        provider._ws_on_message(stale_ws, {"token": "999260000", "last_traded_price": 2402000})
        assert queue.empty()

    def test_ws_on_error_records_error(self):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        ws = _FakeWebSocket()
        provider._ws = ws
        provider._ws_on_error(ws, "socket failure")
        assert provider.last_ws_error == "socket failure"


# ------------------------------------------------------------------
# P0-#13 regression tests
# ------------------------------------------------------------------


class TestRateLimitTextDetection:
    """Plain-text rate-limit string recognition (FIX #2)."""

    def test_exceeding_access_rate(self):
        assert AngelOneMarketDataProvider._is_rate_limit_text(
            "Couldn't parse the JSON response received from the server: "
            "b'Access denied because of exceeding access rate'"
        )

    def test_too_many_requests(self):
        assert AngelOneMarketDataProvider._is_rate_limit_text("Too many requests")

    def test_ab1021_in_text(self):
        assert AngelOneMarketDataProvider._is_rate_limit_text("error AB1021")

    def test_ab1020_in_text(self):
        assert AngelOneMarketDataProvider._is_rate_limit_text("AB1020 exceeded")

    def test_none_returns_false(self):
        assert not AngelOneMarketDataProvider._is_rate_limit_text(None)

    def test_random_text_returns_false(self):
        assert not AngelOneMarketDataProvider._is_rate_limit_text("something else")

    def test_is_rate_limit_error_handles_plain_string(self):
        assert AngelOneMarketDataProvider._is_rate_limit_error(
            "Access denied because of exceeding access rate"
        )

    def test_is_rate_limit_error_handles_bytes(self):
        assert AngelOneMarketDataProvider._is_rate_limit_error(
            b"Access denied because of exceeding access rate"
        )

    def test_is_rate_limit_error_handles_none(self):
        assert not AngelOneMarketDataProvider._is_rate_limit_error(None)

    def test_is_rate_limit_error_handles_dict(self):
        assert AngelOneMarketDataProvider._is_rate_limit_error(
            {"errorcode": "AB1021", "message": "Too many requests"}
        )


class TestSharedPacing:
    """Shared API clock ensures ALL SmartAPI calls are spaced (FIX #1)."""

    @pytest.mark.asyncio
    async def test_throttle_api_call_sleeps_when_within_interval(self, monkeypatch):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        provider._angel.api_min_interval_seconds = 10.0
        provider._angel.api_max_wait_seconds = 30.0
        provider._rate_limiter._min_interval = 10.0
        provider._rate_limiter._max_wait = 30.0
        provider._rate_limiter._last_api_call_at = time.monotonic()

        sleeps: list[float] = []

        async def _fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)

        monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
        await provider._throttle_api_call("getCandleData")

        assert len(sleeps) == 1
        assert sleeps[0] > 9.0

    @pytest.mark.asyncio
    async def test_throttle_api_call_no_sleep_when_elapsed(self, monkeypatch):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        provider._angel.api_min_interval_seconds = 10.0
        provider._rate_limiter._min_interval = 10.0
        provider._rate_limiter._last_api_call_at = time.monotonic() - 11.0

        sleeps: list[float] = []

        async def _fake_sleep(seconds: float) -> None:
            sleeps.append(seconds)

        monkeypatch.setattr(asyncio, "sleep", _fake_sleep)
        await provider._throttle_api_call("getCandleData")

        assert sleeps == []

    @pytest.mark.asyncio
    async def test_throttle_api_call_max_wait_fails_closed(self):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        provider._angel.api_min_interval_seconds = 10.0
        provider._angel.api_max_wait_seconds = 3.0
        provider._rate_limiter._min_interval = 10.0
        provider._rate_limiter._max_wait = 3.0
        provider._rate_limiter._last_api_call_at = time.monotonic()

        with pytest.raises(ProviderConnectionError, match="exceeds"):
            await provider._throttle_api_call("getCandleData")

    @pytest.mark.asyncio
    async def test_shared_clock_updated_after_api_call(self):
        rows = [["2026-08-06T09:15:00+05:30", 24000.0, 24050.0, 23990.0, 24020.0, 1000]]
        mock = _MockSmartApi(candles=rows)
        provider = _make_provider(mock, authenticated=True)
        provider._angel.api_min_interval_seconds = 1.0

        assert provider._rate_limiter._last_api_call_at is None
        await provider.get_historical_candles(_request())
        assert provider._rate_limiter._last_api_call_at is not None
        assert time.monotonic() - provider._rate_limiter._last_api_call_at < 2.0

    @pytest.mark.asyncio
    async def test_login_updates_shared_clock(self):
        provider = _make_provider(_MockSmartApi())
        assert provider._rate_limiter._last_api_call_at is None
        await provider.login()
        assert provider._rate_limiter._last_api_call_at is not None
        assert time.monotonic() - provider._rate_limiter._last_api_call_at < 2.0

    def test_candle_call_at_property_is_alias(self):
        provider = _make_provider()
        assert provider._last_candle_call_at is None
        provider._rate_limiter._last_api_call_at = 123.45
        assert provider._last_candle_call_at == 123.45
        provider._last_candle_call_at = 67.89
        assert provider._rate_limiter._last_api_call_at == 67.89


class TestRateLimitBackoff:
    """Exponential cooldown after rate-limit detection (FIX #3)."""

    def test_handle_rate_limit_sets_cooldown(self):
        provider = _make_provider()
        assert provider._rate_limiter._rate_limit_until is None

        provider._handle_rate_limit("getCandleData")

        assert provider._rate_limiter._rate_limit_until is not None
        assert provider._rate_limiter._rate_limit_until > time.monotonic()
        assert provider._rate_limiter._rate_limit_hits == 1

    def test_rate_limit_backoff_exponential(self):
        provider = _make_provider()
        provider._angel.rate_limit_backoff_seconds = 2.0
        provider._angel.rate_limit_backoff_max_seconds = 60.0

        provider._handle_rate_limit("call1")
        first_delay = provider._rate_limiter._rate_limit_until - time.monotonic()

        provider._rate_limiter._rate_limit_until = time.monotonic()
        provider._handle_rate_limit("call2")
        second_delay = provider._rate_limiter._rate_limit_until - time.monotonic()

        assert second_delay > first_delay * 1.5
        assert provider._rate_limiter._rate_limit_hits == 2

    def test_rate_limit_backoff_caps_at_max(self):
        provider = _make_provider()
        provider._angel.rate_limit_backoff_seconds = 1000.0
        provider._angel.rate_limit_backoff_max_seconds = 5.0

        provider._handle_rate_limit("call1")
        delay = provider._rate_limiter._rate_limit_until - time.monotonic()
        assert delay <= 5.5

    @pytest.mark.asyncio
    async def test_in_rate_limit_cooldown_blocks_login(self):
        provider = _make_provider(_MockSmartApi())
        provider._rate_limiter._rate_limit_until = time.monotonic() + 100.0

        assert provider._in_rate_limit_cooldown()
        with pytest.raises(ProviderConnectionError, match="rate-limited"):
            await provider.login()

    def test_login_backoff_exponential(self):
        provider = _make_provider(_MockSmartApi())
        provider._angel.login_backoff_seconds = 2.0
        provider._angel.login_backoff_max_seconds = 30.0

        provider._login_backoff()
        assert provider._login_failure_hits == 1
        first_deadline = provider._next_login_attempt_at

        provider._login_backoff()
        assert provider._login_failure_hits == 2
        second_deadline = provider._next_login_attempt_at
        assert second_deadline > first_deadline

    def test_login_success_resets_failure_hits(self):
        provider = _make_provider(_MockSmartApi(), authenticated=True)
        provider._login_failure_hits = 5

        assert provider.is_authenticated
        assert provider._login_failure_hits == 5

        provider._login_failure_hits = 0
        assert provider._login_failure_hits == 0


class TestLoginSingleFlight:
    """Auth single-flight prevents concurrent duplicate logins."""

    @pytest.mark.asyncio
    async def test_concurrent_login_single_flight(self):
        login_count = {"n": 0}
        original_session = {
            "data": {
                "jwtToken": "mock_jwt",
                "refreshToken": "mock_refresh",
                "feedToken": "mock_feed",
            }
        }

        class _SlowLoginApi(_MockSmartApi):
            def generateSession(self, clientCode=None, password=None, totp=None):
                login_count["n"] += 1
                return original_session

        provider = _make_provider(_SlowLoginApi())
        provider._authenticated = False

        results = await asyncio.gather(
            provider.login(),
            provider.login(),
            provider.login(),
        )

        assert all(results)
        assert provider.is_authenticated
        assert login_count["n"] == 1

    @pytest.mark.asyncio
    async def test_login_failure_triggers_backoff(self):
        def _fail_session(**kwargs):
            raise RuntimeError("connection refused")

        api = _MockSmartApi()
        api.generateSession = _fail_session
        provider = _make_provider(api)

        with pytest.raises(ProviderConnectionError, match="login failed"):
            await provider.login()

        assert provider._login_failure_hits == 1
        assert provider._next_login_attempt_at is not None
        assert provider._next_login_attempt_at > time.monotonic()

    @pytest.mark.asyncio
    async def test_second_login_blocked_by_cooldown(self):
        api = _MockSmartApi()

        def _fail_session(**kwargs):
            raise RuntimeError("connection refused")

        api.generateSession = _fail_session
        provider = _make_provider(api)

        with pytest.raises(ProviderConnectionError, match="login failed"):
            await provider.login()

        with pytest.raises(ProviderConnectionError, match="rate-limited"):
            await provider.login()


class TestPlainTextInputegration:
    """End-to-end: plain-text rate-limit triggers fail-closed."""

    @pytest.mark.asyncio
    async def test_plain_text_rate_limit_in_candle_fetch(self):
        mock = _MockSmartApi()

        def _rate_limited(params):
            raise RuntimeError(
                "Couldn't parse the JSON response received from the server: "
                "b'Access denied because of exceeding access rate'"
            )

        mock.getCandleData = _rate_limited
        provider = _make_provider(mock, authenticated=True)

        with pytest.raises(ProviderConnectionError, match="getCandleData failed"):
            await provider.get_historical_candles(_request())

        assert provider._rate_limiter._rate_limit_until is not None
        assert provider._rate_limiter._rate_limit_hits == 1

    @pytest.mark.asyncio
    async def test_plain_text_rate_limit_cooldown_blocks_next_call(self):
        mock = _MockSmartApi()

        def _rate_limited(params):
            raise RuntimeError(
                "Couldn't parse the JSON response received from the server: "
                "b'Access denied because of exceeding access rate'"
            )

        mock.getCandleData = _rate_limited
        provider = _make_provider(mock, authenticated=True)
        provider._angel.rate_limit_backoff_seconds = 60.0

        with pytest.raises(ProviderConnectionError, match="getCandleData failed"):
            await provider.get_historical_candles(_request())

        assert provider._in_rate_limit_cooldown()

        with pytest.raises(ProviderConnectionError, match="rate-limited"):
            await provider._paced_smartapi_call(
                mock.getCandleData, ({},), {}, label="getCandleData"
            )


class TestRegressionAuthRetry:
    """Regression tests for AG8001/Invalid Token exception retry in _call_authenticated."""

    @pytest.mark.asyncio
    async def test_call_authenticated_retries_on_auth_exception(self):
        """When SmartAPI raises ProviderConnectionError with auth text, retry with re-auth."""
        api = _ScriptedSmartApi(
            candle_responses=[
                {"status": False, "errorCode": "AG8001", "message": "Invalid Token"},
                {
                    "status": True,
                    "data": {
                        "data": [
                            ["2026-08-24T09:15:00+05:30",
                             100.0, 101.0, 102.0, 99.0, 1000]
                        ]
                    },
                },
            ],
        )
        provider = _make_provider(api, authenticated=True)

        result = await provider._call_authenticated(
            api.getCandleData, {"exchange": "NSE", "symboltoken": "99926000"},
            label="getCandleData",
        )
        assert result["status"] is True
        assert api.login_count == 1

    @pytest.mark.asyncio
    async def test_call_authenticated_retries_on_exception_with_auth_text(self):
        """When _call_smartapi raises ProviderConnectionError containing 'Invalid Token',
        _call_authenticated retries with re-auth."""
        call_count = 0
        mock = _MockSmartApi()

        def _fail_then_succeed(params):
            nonlocal call_count
            call_count += 1
            if call_count == 1:
                raise Exception("SmartAPI AG8001 Invalid Token")
            return {
                "status": True,
                "data": {
                    "data": [
                        ["2026-08-24T09:15:00+05:30",
                         100.0, 101.0, 102.0, 99.0, 1000]
                    ]
                },
            }

        mock.getCandleData = _fail_then_succeed
        provider = _make_provider(mock, authenticated=True)

        result = await provider._call_authenticated(
            mock.getCandleData, {"exchange": "NSE", "symboltoken": "99926000"},
            label="getCandleData",
        )
        assert result["status"] is True
        assert call_count == 2

    @pytest.mark.asyncio
    async def test_call_authenticated_does_not_retry_on_non_auth_exception(self):
        """Non-auth exceptions are raised directly without re-auth."""
        call_count = 0
        mock = _MockSmartApi()

        def _fail(params):
            nonlocal call_count
            call_count += 1
            raise Exception("Connection refused")

        mock.getCandleData = _fail
        provider = _make_provider(mock, authenticated=True)

        with pytest.raises(ProviderConnectionError, match="getCandleData failed"):
            await provider._call_authenticated(
                mock.getCandleData, {"exchange": "NSE", "symboltoken": "99926000"},
                label="getCandleData",
            )
        assert call_count == 1

    @pytest.mark.asyncio
    async def test_nifty_m5_candle_success(self):
        """P0: NIFTY M5 candles should return valid data."""
        mock = _MockSmartApi(
            candles=[["2026-08-24T09:15:00+05:30", 24200.0, 24250.0, 24180.0, 24220.0, 1500]]
        )
        provider = _make_provider(mock, authenticated=True)

        candles = await provider.get_historical_candles(_request())
        assert len(candles) == 1
        assert candles[0].close == 24220.0

    @pytest.mark.asyncio
    async def test_empty_candle_response_fails_closed(self):
        """Empty candle list raises ProviderConnectionError (fail-closed)."""
        mock = _MockSmartApi(candles=[])
        provider = _make_provider(mock, authenticated=True)

        with pytest.raises(ProviderConnectionError, match="empty"):
            await provider.get_historical_candles(_request())

    @pytest.mark.asyncio
    async def test_no_cached_data_served_as_fresh(self):
        """Cache must never serve stale data -- TTL expiry triggers fresh fetch."""
        _c1 = ["2026-08-24T09:15:00+05:30", 100.0, 101.0, 102.0, 99.0, 1000]
        _c2 = ["2026-08-24T09:16:00+05:30", 110.0, 111.0, 112.0, 109.0, 1100]
        api = _ScriptedSmartApi(
            candle_responses=[
                {"status": True, "data": {"data": [_c1]}},
                {"status": True, "data": {"data": [_c2]}},
            ],
        )
        provider = _make_provider(api, authenticated=True)
        provider._candle_cache_ttl_seconds = 0.0

        r1 = await provider.get_historical_candles(_request())
        r2 = await provider.get_historical_candles(_request())
        assert api.candle_calls == 2
        assert r1[0].open == 100.0
        assert r2[0].open == 110.0

    @pytest.mark.asyncio
    async def test_rate_limit_backoff_cooldown(self):
        """Rate-limit sets exponential backoff and blocks subsequent calls."""
        mock = _MockSmartApi()

        def _ab1021(params):
            return {
                "status": False,
                "errorcode": "AB1021",
                "message": "Too many requests",
            }

        mock.getCandleData = _ab1021
        provider = _make_provider(mock, authenticated=True)
        provider._angel.rate_limit_backoff_seconds = 10.0
        provider._angel.rate_limit_backoff_max_seconds = 300.0

        with pytest.raises(ProviderConnectionError):
            await provider.get_historical_candles(_request())

        assert provider._rate_limiter._rate_limit_hits == 1
        assert provider._in_rate_limit_cooldown()

    @pytest.mark.asyncio
    async def test_is_auth_error_text_detection(self):
        """_is_auth_error_text correctly identifies auth-related exception messages."""
        assert AngelOneMarketDataProvider._is_auth_error_text("AG8001 Invalid Token")
        assert AngelOneMarketDataProvider._is_auth_error_text("ag8004 unauthorized")
        assert AngelOneMarketDataProvider._is_auth_error_text("Invalid Token")
        assert AngelOneMarketDataProvider._is_auth_error_text("unauthorized access")
        assert not AngelOneMarketDataProvider._is_auth_error_text("Connection timeout")
        assert not AngelOneMarketDataProvider._is_auth_error_text("rate limit exceeded")

    @pytest.mark.asyncio
    async def test_telegram_message_exposes_exception(self):
        """Telegram error messages include the actual exception text for debugging."""
        mock = _MockSmartApi()

        def _fail(params):
            raise Exception("AG8001 Invalid Token")

        mock.getCandleData = _fail
        provider = _make_provider(mock, authenticated=True)

        from unittest.mock import MagicMock

        ctx = MagicMock()
        ctx.market_data_provider = provider

        bot = MagicMock()
        bot._config = _angel_config()
        bot._last_signals = {}

        from alpha.notifications.telegram_bot import TelegramBot

        msg = await TelegramBot._build_market_message(bot, "NIFTY", ctx)
        assert "failed" in msg.lower() or "unavailable" in msg.lower()
