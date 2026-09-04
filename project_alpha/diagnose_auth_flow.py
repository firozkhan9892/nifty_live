"""Diagnostic: trace the EXACT monitor call path and auth flow.

Key question: does _call_authenticated correctly detect AG8001 and re-auth?
"""

import asyncio
import datetime
import json
import time

from alpha.common.utils import utc_now, import_smartapi
from alpha.infrastructure.config.loader import load_config
from alpha.intelligence.market_data.angel_one_provider import AngelOneMarketDataProvider
from alpha.intelligence.market_data.models import TimeFrame
from alpha.intelligence.market_data.provider import HistoricalCandleRequest


def _format_dt(dt: datetime.datetime) -> str:
    ist = dt + datetime.timedelta(hours=5, minutes=30)
    return ist.strftime("%Y-%m-%d %H:%M")


async def test_call_authenticated_flow(config):
    """Trace the EXACT _call_authenticated flow."""
    print("=" * 60)
    print("TEST: _call_authenticated flow (AG8001 handling)")
    print("=" * 60)

    provider = AngelOneMarketDataProvider(config=config)

    # Force login first
    print("\n--- Step 1: Login ---")
    login_start = time.monotonic()
    await provider.login()
    login_elapsed = time.monotonic() - login_start
    print(f"  Login elapsed: {login_elapsed:.2f}s")
    print(f"  JWT token: {provider._jwt_token[:30]}...")
    print(f"  _authenticated: {provider._authenticated}")

    # Now simulate what happens if the token is invalid
    # First, let's check if the token is actually valid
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

    print(f"\n--- Step 2: getCandleData via _call_authenticated ---")
    print(f"  fromdate: {fromdate}")
    print(f"  todate: {todate}")

    call_start = time.monotonic()
    try:
        response = await provider._call_authenticated(
            provider._smartapi.getCandleData,
            params,
            label="getCandleData",
        )
        call_elapsed = time.monotonic() - call_start
        print(f"\n  Response type: {type(response)}")
        print(f"  Response elapsed: {call_elapsed:.2f}s")
        if isinstance(response, dict):
            print(f"  Status: {response.get('status')}")
            print(f"  Message: {response.get('message')}")
            print(f"  Error code: {response.get('errorcode')}")
            print(f"  errorCode: {response.get('errorCode')}")
            data = response.get("data")
            if isinstance(data, dict):
                inner = data.get("data")
                if isinstance(inner, list):
                    print(f"  Candle count: {len(inner)}")
                    if inner:
                        last = inner[-1]
                        print(f"  Last candle: {last}")
            elif isinstance(data, list):
                print(f"  Candle count: {len(data)}")
                if data:
                    last = data[-1]
                    print(f"  Last candle: {last}")

            # Check if this is an auth error
            is_auth = provider._is_auth_error(response)
            is_rate = provider._is_rate_limit_error(response)
            print(f"\n  _is_auth_error: {is_auth}")
            print(f"  _is_rate_limit_error: {is_rate}")
        else:
            print(f"  Raw response: {response}")
    except Exception as e:
        call_elapsed = time.monotonic() - call_start
        print(f"\n  EXCEPTION: {type(e).__name__}: {e}")
        print(f"  Elapsed: {call_elapsed:.2f}s")


async def test_smartapi_internals(config):
    """Check SmartAPI client internal state after login."""
    print("\n" + "=" * 60)
    print("TEST: SmartAPI client internals")
    print("=" * 60)

    smartapi_cls = import_smartapi()
    angel = config.angel_one

    smartapi = smartapi_cls.SmartConnect(api_key=angel.api_key)

    import pyotp
    totp = pyotp.TOTP(angel.totp_secret).now()

    session = smartapi.generateSession(
        clientCode=angel.client_code,
        password=angel.password,
        totp=totp,
    )

    data = session.get("data") or {}
    jwt_raw = data.get("jwtToken", "")
    jwt_clean = jwt_raw
    if jwt_clean.lower().startswith("bearer "):
        jwt_clean = jwt_clean[7:]

    print(f"  JWT raw starts with: {jwt_raw[:30]}...")
    print(f"  JWT clean starts with: {jwt_clean[:30]}...")

    # Check if SmartAPI's internal state is set correctly
    print(f"\n  SmartAPI internal _access_token attr exists: {hasattr(smartapi, '_access_token')}")
    if hasattr(smartapi, '_access_token'):
        print(f"  SmartAPI _access_token: {str(getattr(smartapi, '_access_token', ''))[:30]}...")

    # Set token like the provider does
    smartapi.setAccessToken(jwt_clean)

    if hasattr(smartapi, '_access_token'):
        print(f"\n  After setAccessToken:")
        print(f"  SmartAPI _access_token: {str(getattr(smartapi, '_access_token', ''))[:30]}...")

    # Now try getCandleData
    to_dt = utc_now()
    from_dt = to_dt - datetime.timedelta(days=7)
    params = {
        "exchange": "NSE",
        "symboltoken": "99926000",
        "interval": "FIVE_MINUTE",
        "fromdate": _format_dt(from_dt),
        "todate": _format_dt(to_dt),
    }

    print(f"\n  Calling getCandleData...")
    try:
        response = smartapi.getCandleData(params)
        print(f"  Response: {json.dumps(response, default=str)[:500]}")
        if isinstance(response, dict):
            print(f"  Error code: {response.get('errorcode')}")
            print(f"  errorCode: {response.get('errorCode')}")
            print(f"  Message: {response.get('message')}")
    except Exception as e:
        print(f"  EXCEPTION: {type(e).__name__}: {e}")

    # Check if the token is still valid after the call
    if hasattr(smartapi, '_access_token'):
        print(f"\n  After getCandleData:")
        print(f"  SmartAPI _access_token: {str(getattr(smartapi, '_access_token', ''))[:30]}...")


async def main():
    print("=" * 60)
    print("AUTH FLOW DIAGNOSTIC")
    print(f"Time: {utc_now()} (UTC)")
    print("=" * 60)

    config = load_config()

    await test_call_authenticated_flow(config)
    await asyncio.sleep(2)
    await test_smartapi_internals(config)

    print("\n" + "=" * 60)
    print("DIAGNOSTIC COMPLETE")
    print("=" * 60)


if __name__ == "__main__":
    asyncio.run(main())
