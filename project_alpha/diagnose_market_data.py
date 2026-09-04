"""Diagnostic: reproduce market data failure during market hours.

Tests BOTH direct SmartAPI getCandleData AND provider.get_historical_candles()
to determine the exact root cause.
"""

import asyncio
import datetime
import json
import sys
import time

from alpha.common.utils import utc_now, import_smartapi
from alpha.infrastructure.config.loader import load_config
from alpha.intelligence.market_data.angel_one_provider import AngelOneMarketDataProvider
from alpha.intelligence.market_data.models import TimeFrame
from alpha.intelligence.market_data.provider import HistoricalCandleRequest


def _format_dt(dt: datetime.datetime) -> str:
    ist = dt + datetime.timedelta(hours=5, minutes=30)
    return ist.strftime("%Y-%m-%d %H:%M")


async def test_direct_smartapi(config):
    """Direct SmartAPI getCandleData call — bypasses provider entirely."""
    print("\n" + "=" * 60)
    print("TEST 1: Direct SmartAPI getCandleData")
    print("=" * 60)

    smartapi_cls = import_smartapi()
    if smartapi_cls is None:
        print("ERROR: smartapi-python not installed")
        return

    angel = config.angel_one
    print(f"  api_key: {angel.api_key[:8]}...")
    print(f"  client_code: {angel.client_code}")
    print(f"  password: {'*' * len(angel.password)}")

    # Step 1: Login
    print("\n--- Step 1: Login ---")
    smartapi = smartapi_cls.SmartConnect(api_key=angel.api_key)

    try:
        import pyotp
        totp = pyotp.TOTP(angel.totp_secret).now()
        print(f"  TOTP generated: {totp[:2]}****")
    except Exception as e:
        print(f"  TOTP error: {e}")
        totp = ""

    login_start = time.monotonic()
    try:
        session = smartapi.generateSession(
            clientCode=angel.client_code,
            password=angel.password,
            totp=totp,
        )
        login_elapsed = time.monotonic() - login_start
        print(f"  Login result type: {type(session)}")
        print(f"  Login elapsed: {login_elapsed:.2f}s")
        if isinstance(session, dict):
            print(f"  Login status: {session.get('status')}")
            print(f"  Login message: {session.get('message')}")
            data = session.get("data") or {}
            jwt = data.get("jwtToken", "")
            if jwt:
                print(f"  JWT token: {jwt[:20]}...")
                smartapi.setAccessToken(jwt)
            refresh = data.get("refreshToken", "")
            if refresh:
                smartapi.setRefreshToken(refresh)
        else:
            print(f"  Unexpected login response: {session}")
            return
    except Exception as e:
        print(f"  Login EXCEPTION: {type(e).__name__}: {e}")
        return

    # Step 2: getCandleData
    print("\n--- Step 2: getCandleData ---")
    to_dt = utc_now()
    from_dt = to_dt - datetime.timedelta(days=7)
    fromdate = _format_dt(from_dt)
    todate = _format_dt(to_dt)
    params = {
        "exchange": "NSE",
        "symboltoken": "99926000",
        "interval": "FIVE_MINUTE",
        "fromdate": fromdate,
        "todate": todate,
    }
    print(f"  Request params: {json.dumps(params, indent=2)}")

    time.sleep(1.5)  # respect throttle

    candle_start = time.monotonic()
    try:
        response = smartapi.getCandleData(params)
        candle_elapsed = time.monotonic() - candle_start
        print(f"\n  Response type: {type(response)}")
        print(f"  Response elapsed: {candle_elapsed:.2f}s")
        if isinstance(response, dict):
            print(f"  Status: {response.get('status')}")
            print(f"  Message: {response.get('message')}")
            print(f"  Error code: {response.get('errorcode')}")
            data = response.get("data")
            if isinstance(data, dict):
                inner = data.get("data") or data.get("candleData")
                if isinstance(inner, list):
                    print(f"  Candle count: {len(inner)}")
                    if inner:
                        last = inner[-1]
                        print(f"  Last candle: {last}")
                else:
                    print(f"  Data content: {data}")
            elif isinstance(data, list):
                print(f"  Candle count: {len(data)}")
                if data:
                    last = data[-1]
                    print(f"  Last candle: {last}")
            else:
                print(f"  Data: {data}")
        else:
            print(f"  Raw response: {response}")
    except Exception as e:
        candle_elapsed = time.monotonic() - candle_start
        print(f"  EXCEPTION: {type(e).__name__}: {e}")
        print(f"  Elapsed: {candle_elapsed:.2f}s")


async def test_provider(config):
    """Project Alpha provider.get_historical_candles() — the monitor path."""
    print("\n" + "=" * 60)
    print("TEST 2: Provider get_historical_candles()")
    print("=" * 60)

    provider = AngelOneMarketDataProvider(config=config)

    print(f"\n  Rate limit state BEFORE:")
    print(f"    _rate_limit_hits: {provider._rate_limit_hits}")
    print(f"    _rate_limit_until: {provider._rate_limit_until}")
    print(f"    _rate_limit_remaining: {provider._rate_limit_remaining():.1f}s")
    print(f"    _last_api_call_at: {provider._last_api_call_at}")
    print(f"    _login_failure_hits: {provider._login_failure_hits}")
    print(f"    _next_login_attempt_at: {provider._next_login_attempt_at}")
    print(f"    _authenticated: {provider._authenticated}")
    print(f"    Current time: {time.monotonic():.1f}")

    to_dt = utc_now()
    from_dt = to_dt - datetime.timedelta(days=7)
    request = HistoricalCandleRequest(
        instrument="NIFTY",
        interval=TimeFrame.M5,
        from_date=from_dt,
        to_date=to_dt,
    )
    print(f"\n  Request: instrument={request.instrument}, interval={request.interval.value}")
    print(f"  from_date: {request.from_date}")
    print(f"  to_date: {request.to_date}")

    provider_start = time.monotonic()
    try:
        candles = await provider.get_historical_candles(request)
        provider_elapsed = time.monotonic() - provider_start
        print(f"\n  SUCCESS: {len(candles)} candles in {provider_elapsed:.2f}s")
        if candles:
            last = candles[-1]
            print(f"  Last candle: timestamp={last.timestamp}, close={last.close}")
    except Exception as e:
        provider_elapsed = time.monotonic() - provider_start
        print(f"\n  EXCEPTION: {type(e).__name__}: {e}")
        print(f"  Elapsed: {provider_elapsed:.2f}s")

    print(f"\n  Rate limit state AFTER:")
    print(f"    _rate_limit_hits: {provider._rate_limit_hits}")
    print(f"    _rate_limit_until: {provider._rate_limit_until}")
    print(f"    _rate_limit_remaining: {provider._rate_limit_remaining():.1f}s")
    print(f"    _last_api_call_at: {provider._last_api_call_at}")
    print(f"    _login_failure_hits: {provider._login_failure_hits}")
    print(f"    _next_login_attempt_at: {provider._next_login_attempt_at}")
    print(f"    _authenticated: {provider._authenticated}")
    print(f"    Current time: {time.monotonic():.1f}")


async def test_provider_rate_limit_state(config):
    """Check if rate-limit cooldown is stuck."""
    print("\n" + "=" * 60)
    print("TEST 3: Provider rate-limit state check")
    print("=" * 60)

    provider = AngelOneMarketDataProvider(config=config)

    # Simulate what happens if rate_limit was triggered
    print(f"  api_min_interval_seconds: {config.angel_one.api_min_interval_seconds}")
    print(f"  api_max_wait_seconds: {config.angel_one.api_max_wait_seconds}")
    print(f"  rate_limit_backoff_seconds: {config.angel_one.rate_limit_backoff_seconds}")
    print(f"  rate_limit_backoff_max_seconds: {config.angel_one.rate_limit_backoff_max_seconds}")

    # Check _is_rate_limit_text for known patterns
    test_strings = [
        "Too many requests",
        "Access denied because of exceeding access rate",
        "AB1021",
        "AB1020",
        "rate limit",
        "normal response",
    ]
    print(f"\n  Rate limit text detection:")
    for s in test_strings:
        result = AngelOneMarketDataProvider._is_rate_limit_text(s)
        print(f"    '{s}' -> {result}")

    # Check _is_rate_limit_error for dict responses
    test_responses = [
        {"errorcode": "AB1021", "message": "Too many requests", "status": False},
        {"errorCode": "AB1020", "message": "Access denied", "status": False},
        {"message": "Normal response", "status": True, "data": []},
        "string error",
        None,
    ]
    print(f"\n  Rate limit error detection:")
    for r in test_responses:
        result = AngelOneMarketDataProvider._is_rate_limit_error(r)
        print(f"    {r!r:.60s} -> {result}")


async def main():
    print("=" * 60)
    print("MARKET DATA FAILURE DIAGNOSTIC")
    print(f"Time: {utc_now()} (UTC)")
    print(f"Local: {datetime.datetime.now()}")
    print("=" * 60)

    config = load_config()
    angel = config.angel_one
    print(f"\nConfig loaded:")
    print(f"  api_key: {angel.api_key[:8]}...")
    print(f"  client_code: {angel.client_code}")
    print(f"  api_min_interval_seconds: {angel.api_min_interval_seconds}")
    print(f"  api_max_wait_seconds: {angel.api_max_wait_seconds}")
    print(f"  rate_limit_backoff_seconds: {angel.rate_limit_backoff_seconds}")
    print(f"  rate_limit_backoff_max_seconds: {angel.rate_limit_backoff_max_seconds}")

    # Run tests sequentially with delays between them
    await test_direct_smartapi(config)
    await asyncio.sleep(2)
    await test_provider(config)
    await asyncio.sleep(1)
    await test_provider_rate_limit_state(config)

    print("\n" + "=" * 60)
    print("DIAGNOSTIC COMPLETE")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
