"""Check JWT expiry and simulate repeated monitor calls."""
import asyncio, datetime, json, time, base64
from alpha.common.utils import utc_now
from alpha.infrastructure.config.loader import load_config
from alpha.intelligence.market_data.angel_one_provider import AngelOneMarketDataProvider, _strip_bearer
from alpha.intelligence.market_data.models import TimeFrame
from alpha.intelligence.market_data.provider import HistoricalCandleRequest

def _format_dt(dt):
    ist = dt + datetime.timedelta(hours=5, minutes=30)
    return ist.strftime("%Y-%m-%d %H:%M")

def _decode_jwt_exp(token):
    try:
        parts = token.split(".")
        if len(parts) != 2:
            return None
        payload_b64 = parts[1]
        payload_b64 += "=" * (-len(payload_b64) % 4)
        payload = json.loads(base64.urlsafe_b64decode(payload_b64))
        exp = payload.get("exp")
        if exp:
            return datetime.datetime.fromtimestamp(exp, tz=datetime.timezone.utc)
        return None
    except Exception:
        return None

async def main():
    config = load_config()
    provider = AngelOneMarketDataProvider(config=config)
    
    print("=" * 60)
    print("SIMULATING MONITOR SEQUENCE: login -> candle -> wait -> candle")
    print("=" * 60)
    
    # Step 1: Login
    print("\n--- Call 1: login() ---")
    t0 = time.monotonic()
    await provider.login()
    t1 = time.monotonic()
    print(f"  Login: {t1 - t0:.2f}s")
    
    jwt = provider._jwt_token
    exp = _decode_jwt_exp(jwt)
    now_utc = utc_now()
    print(f"  JWT: {jwt[:30]}...")
    print(f"  JWT exp: {exp}")
    print(f"  Now UTC: {now_utc}")
    if exp:
        remaining = (exp - now_utc).total_seconds()
        print(f"  JWT remaining: {remaining:.0f}s ({remaining/3600:.1f}h)")
        print(f"  JWT expiry margin: 300s (5min)")
        print(f"  JWT is valid for monitor: {'YES' if remaining > 600 else 'NO - WILL EXPIRE!'}")
    
    # Step 2: getCandleData (simulates monitor at slot 1)
    print("\n--- Call 2: get_historical_candles (slot 1) ---")
    to_dt = utc_now()
    from_dt = to_dt - datetime.timedelta(days=7)
    request = HistoricalCandleRequest(
        instrument="NIFTY", interval=TimeFrame.M5,
        from_date=from_dt, to_date=to_dt,
    )
    t2 = time.monotonic()
    try:
        candles = await provider.get_historical_candles(request)
        t3 = time.monotonic()
        print(f"  SUCCESS: {len(candles)} candles in {t3 - t2:.2f}s")
        if candles:
            print(f"  Last: {candles[-1].timestamp} close={candles[-1].close}")
    except Exception as e:
        t3 = time.monotonic()
        print(f"  FAILED: {type(e).__name__}: {e}")
    
    print(f"  Rate limit hits: {provider._rate_limit_hits}")
    print(f"  Rate limit until: {provider._rate_limit_until}")
    print(f"  Authenticated: {provider._authenticated}")
    
    # Step 3: Simulate _ensure_fresh_session check (like monitor does)
    print("\n--- Simulating _ensure_fresh_session ---")
    exp2 = provider._jwt_expiry()
    if exp2:
        exp_dt = datetime.datetime.fromtimestamp(exp2, tz=datetime.timezone.utc)
        now2 = utc_now()
        diff = exp2 - now2.timestamp()
        print(f"  JWT exp: {exp_dt}")
        print(f"  Now: {now2}")
        print(f"  Seconds until expiry: {diff:.0f}")
        print(f"  Will re-auth? {diff < 300}")
    
    # Step 4: Simulate 15-minute gap (sleep 5s for testing)
    print("\n--- Simulating 15-min gap (sleeping 5s) ---")
    await asyncio.sleep(5)
    
    # Step 5: getCandleData (simulates monitor at slot 2)
    print("\n--- Call 3: get_historical_candles (slot 2, after gap) ---")
    to_dt2 = utc_now()
    from_dt2 = to_dt2 - datetime.timedelta(days=7)
    request2 = HistoricalCandleRequest(
        instrument="NIFTY", interval=TimeFrame.M5,
        from_date=from_dt2, to_date=to_dt2,
    )
    t4 = time.monotonic()
    try:
        candles2 = await provider.get_historical_candles(request2)
        t5 = time.monotonic()
        print(f"  SUCCESS: {len(candles2)} candles in {t5 - t4:.2f}s")
    except Exception as e:
        t5 = time.monotonic()
        print(f"  FAILED: {type(e).__name__}: {e}")
    
    print(f"  Rate limit hits: {provider._rate_limit_hits}")
    print(f"  Authenticated: {provider._authenticated}")

    # Step 6: Check if the same provider instance (shared) can get stuck
    print("\n--- Rate limit state summary ---")
    print(f"  _rate_limit_hits: {provider._rate_limit_hits}")
    print(f"  _rate_limit_until: {provider._rate_limit_until}")
    print(f"  _rate_limit_remaining: {provider._rate_limit_remaining():.1f}s")
    print(f"  _login_failure_hits: {provider._login_failure_hits}")
    print(f"  _next_login_attempt_at: {provider._next_login_attempt_at}")
    print(f"  _last_api_call_at: {provider._last_api_call_at}")
    print(f"  _authenticated: {provider._authenticated}")
    
    now_mono = time.monotonic()
    if provider._rate_limit_until and now_mono < provider._rate_limit_until:
        print(f"  *** STUCK IN COOLDOWN for {provider._rate_limit_until - now_mono:.0f}s more ***")
    else:
        print(f"  No active cooldown")

if __name__ == "__main__":
    asyncio.run(main())
