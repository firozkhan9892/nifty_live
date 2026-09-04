# Upstox Agent Skill

Official Upstox API integration for Indian stock market trading and market data.

> Source: `github.com/upstox/upstox-skills` + `upstox.com/developer/api-documentation`
> SDK: `pip install upstox-python-sdk` (`import upstox_client`)

## Project Context

In this project, Upstox serves as the **secondary/fallback market data provider**:

- **PRIMARY broker**: Angel One SmartAPI (order execution + market data)
- **SECONDARY broker**: Upstox (market data fallback only)
- **Order failover**: DISABLED (`AUTO_ORDER_FAILOVER=false`) — never auto-place orders through Upstox
- **Market data failover**: ENABLED (`AUTO_MARKET_DATA_FAILOVER=true`) — auto-switch on Angel One rate-limit/outage

The failover logic lives in `src/alpha/intelligence/market_data/failover_provider.py`.

---

## Authentication

Upstox uses **OAuth 2.0 authorization code flow**. The app never handles user credentials directly.

### Step 1 — Authorize (redirect user to login)

```
GET https://api.upstox.com/v2/login/authorization/dialog
   ?response_type=code&client_id=<API_KEY>&redirect_uri=<REGISTERED_URI>&state=<random>
```

On success, Upstox redirects to `redirect_uri?code=<CODE>&state=<state>`. The `code` is single-use.

### Step 2 — Exchange code for token

```
POST https://api.upstox.com/v2/login/authorization/token
Content-Type: application/x-www-form-urlencoded
code=<CODE>&client_id=<API_KEY>&client_secret=<API_SECRET>&redirect_uri=<URI>&grant_type=authorization_code
```

### Step 3 — Token response

Returns `access_token` (Bearer), `expires_at`, `user_id`, `extended_token`.

- Access tokens expire at **3:30 AM the following day** — refresh daily
- `client_id` = API Key, `client_secret` = API Secret

### Token Setup

```python
import os
import upstox_client

configuration = upstox_client.Configuration()
configuration.access_token = os.environ["UPSTOX_ACCESS_TOKEN"]
api_client = upstox_client.ApiClient(configuration)
```

### Environment Variables

```bash
UPSTOX_API_KEY=your-api-key
UPSTOX_CLIENT_SECRET=your-api-secret
UPSTOX_ANALYTICS_TOKEN=your-analytics-token   # preferred for market data
UPSTOX_ACCESS_TOKEN=your-daily-access-token
UPSTOX_SANDBOX_ACCESS_TOKEN=your-sandbox-access-token
UPSTOX_REDIRECT_URI=your-registered-redirect-uri
```

**In this project, market-data fallback uses the Analytics Token, NOT the
daily OAuth access token.**

### Analytics Token (preferred for market-data fallback)

For read-only market data (LTP, quotes, historical candles) the Upstox
**Analytics Token** is preferred over the daily OAuth access token:

- **1-year validity** — generated once from the Upstox Developer Apps
  page → **Analytics** tab → **Generate Token** (no OAuth redirect, no
  daily refresh).
- **Strictly read-only** — cannot place, modify, or cancel orders, and
  cannot access portfolio/trading actions. Only GET APIs.
- **Market-data/Realtime APIs work without a static IP** — Quotes (OHLC
  v3, LTP v3), Historical Candles (v3), Option Chain, Instrument Search,
  and Websocket market-data feed. Account/portfolio reads require a
  whitelisted static IP.
- **One token per account** — generating a new one revokes the previous.
- Treat it as a sensitive credential; never log or commit it.

Used as the Bearer credential for the GET market-data APIs, e.g.:

```python
import os
import upstox_client

configuration = upstox_client.Configuration()
configuration.access_token = os.environ["UPSTOX_ANALYTICS_TOKEN"]  # Bearer for GET market data
api_client = upstox_client.ApiClient(configuration)
hist = upstox_client.HistoryV3Api(client)        # historical candles
mq = upstox_client.MarketQuoteV3Api(client)      # LTP / OHLC
```

**Never hardcode credentials. Always use environment variables.**

---

## Market Data APIs

Prefer **v3** classes (`MarketQuoteV3Api`, `HistoryV3Api`) — they take **no `api_version`** arg.

### Live Quotes — `MarketQuoteV3Api`

```python
mq = upstox_client.MarketQuoteV3Api(client)

# LTP (Last Traded Price)
ltp = mq.get_ltp(instrument_key="NSE_EQ|INE002A01018,NSE_INDEX|Nifty 50")

# OHLC
ohlc = mq.get_market_quote_ohlc(interval="1d", instrument_key="NSE_EQ|INE002A01018")

# Option Greeks
greeks = mq.get_market_quote_option_greek(instrument_key="NSE_FO|43885")
```

### Full Quote + Depth (v2)

```python
mq_v2 = upstox_client.MarketQuoteApi(client)
full = mq_v2.get_full_market_quote(symbol="INE002A01018", api_version="2.0")
# Returns: .ohlc, .last_price, .volume, .oi, .depth.buy[0], .depth.sell[0]
```

---

## Historical Candles

```python
hist = upstox_client.HistoryV3Api(client)

# Historical candles
resp = hist.get_historical_candle_data(
    instrument_key="NSE_EQ|INE002A01018",
    unit="minutes",       # minutes | hours | days | weeks | months
    interval="5",         # minutes: 1-300, hours: 1-5, days/weeks/months: 1
    from_date="2025-01-10",
    to_date="2025-01-06"
)

# Parse candles: [timestamp, open, high, low, close, volume, oi]
for candle in resp.data.candles:
    ts, o, h, l, c, vol, oi = candle

# Intraday candles
intra = hist.get_intra_day_candle_data(
    instrument_key="NSE_EQ|INE002A01018",
    unit="minutes",
    interval="1"
)
```

### Supported Intervals

| Interval | Upstox native | Notes |
|----------|---------------|-------|
| 1m       | Yes           | `1minute` |
| 5m       | No            | Aggregate from 1m candles |
| 15m      | No            | Aggregate from 1m candles |
| 30m      | Yes           | `30minute` |
| 1h       | No            | Aggregate from 30m candles |
| 1d       | Yes           | `day` |
| 1w       | Yes           | `week` |
| 1M       | Yes           | `month` |

---

## Live Market Feeds / WebSocket

### MarketDataStreamerV3 (Recommended)

```python
streamer = upstox_client.MarketDataStreamerV3(
    client,
    instrumentKeys=["NSE_INDEX|Nifty 50", "NSE_EQ|INE002A01018"],
    mode="full"  # ltpc | full | option_greeks
)
streamer.auto_reconnect(True, 5, 10)
streamer.on("message", lambda data: print("tick:", data))
streamer.connect()

# Subscribe/unsubscribe dynamically
streamer.subscribe(["NSE_EQ|INE040A01034"], "ltpc")
streamer.unsubscribe(["NSE_EQ|INE040A01034"])
```

### PortfolioDataStreamer

```python
pf = upstox_client.PortfolioDataStreamer(client)
pf.connect()
# Receives order/position/holding updates
```

### Events

- `open` — connection established
- `message` — tick data received
- `close` — connection closed
- `error` — error occurred
- `reconnecting` — auto-reconnect in progress

### Raw WebSocket (Advanced)

```python
ws = upstox_client.WebsocketApi(client)
auth = ws.get_market_data_feed_authorize("2.0")
# Returns authorized redirect URI for WebSocket connection
```

---

## Instruments / Instrument Mapping

Format: `SEGMENT|IDENTIFIER`

| Type | Example | Format |
|------|---------|--------|
| Equity | `NSE_EQ|INE002A01018` | `SEGMENT|ISIN` |
| Index | `NSE_INDEX|Nifty 50` | `SEGMENT|Name` |
| F&O | `NSE_FO|43919` | `SEGMENT|NumericToken` |
| Commodity | `MCX_FO|434855` | `SEGMENT|NumericToken` |

### Instrument Search API

```python
instr = upstox_client.InstrumentsApi(client)

# Search by name
res = instr.search_instrument("Reliance", exchanges="NSE", segments="EQ")

# ATM-relative option search
atm_call = instr.search_instrument(
    "Nifty 50",
    exchanges="NSE",
    segments="FO",
    instrument_types="CE",
    expiry="next_week",
    atm_offset=0  # 0=ATM, ±n
).data[0]
```

### Search Parameters

- `exchanges`: ALL, NSE, BSE, MCX
- `segments`: EQ, FO, CURR, COMM, INDEX, OPT, FUT
- `instrument_types`: CE, PE, FUT
- `expiry`: current_week, next_week, next_month, far_month, yyyy-MM-dd
- `atm_offset`: 0=ATM, ±n for OTM/ITM
- `page_number`, `records`: 1-30

### Result Fields

`instrument_key`, `trading_symbol`, `lot_size`, `tick_size`, `freeze_quantity`, `expiry`, `strike_price`, `underlying_symbol`, `isin`

---

## Option Chain

```python
options = upstox_client.OptionsApi(client)

# Get available expiries
expiries = sorted({c.expiry for c in options.get_option_contracts("NSE_INDEX|Nifty 50").data})

# Get option chain for specific expiry
chain = options.get_put_call_option_chain("NSE_INDEX|Nifty 50", "2025-01-30").data

for strike in chain:
    ce, pe = strike.call_options, strike.put_options
    # ce.market_data.{ltp, volume, oi, ...}
    # ce.option_greeks.{delta, gamma, theta, vega, iv, pop}
    # strike.pcr, strike.underlying_spot_price
```

### Index Keys

- `NSE_INDEX|Nifty 50`
- `NSE_INDEX|Nifty Bank`
- `BSE_INDEX|SENSEX`

---

## Portfolio

```python
portfolio = upstox_client.PortfolioApi(client)

# Holdings
holdings = portfolio.get_holdings(api_version="2.0")
# .trading_symbol, .quantity, .average_price, .last_price, .pnl

# Positions
positions = portfolio.get_positions(api_version="2.0")
# .quantity(net), .realised, .unrealised

# MTF positions
mtf = portfolio.get_mtf_positions()

# Convert position product type
portfolio.convert_positions(upstox_client.ConvertPositionRequest(
    instrument_token="NSE_EQ|INE002A01018",
    new_product="D",
    old_product="I",
    transaction_type="BUY",
    quantity=1
), api_version="2.0")
```

### Realised P&L

```python
pnl_api = upstox_client.TradeProfitAndLossApi(client)
meta = pnl_api.get_trade_wise_profit_and_loss_meta_data(api_version="2.0")
data = pnl_api.get_trade_wise_profit_and_loss_data(
    segment="EQ",
    financial_year="2425",
    from_date="01-04-2024",
    to_date="31-03-2025",
    api_version="2.0"
)
```

---

## Orders

### Place Order (v3 — Preferred)

```python
order_v3 = upstox_client.OrderApiV3(client)

body = upstox_client.PlaceOrderV3Request(
    quantity=1,
    product="D",           # I=intraday, D=delivery, CO=cover, OCO, MTF
    validity="DAY",        # DAY | IOC
    price=2500.0,
    tag="skill-order",
    instrument_token="NSE_EQ|INE002A01018",
    order_type="LIMIT",    # MARKET | LIMIT | SL | SL-M
    transaction_type="BUY",  # BUY | SELL
    disclosed_quantity=0,
    trigger_price=0.0,
    is_amo=False,
    market_protection=0
)
resp = order_v3.place_order(body)
# resp.data.order_ids
```

### Modify Order (v3)

```python
order_v3.modify_order(upstox_client.ModifyOrderRequest(
    quantity=20,
    validity="DAY",
    price=2510.0,
    order_id="250121010502101",
    order_type="LIMIT",
    disclosed_quantity=0,
    trigger_price=0,
    market_protection=0
))
```

### Cancel Order (v3)

```python
order_v3.cancel_order("250121010502101")
```

### Multi-Order (v2 — requires `slice` param)

```python
order_v2 = upstox_client.OrderApi(client)

order_v2.place_multi_order([upstox_client.MultiOrderRequest(
    quantity=1,
    product="D",
    validity="DAY",
    price=2500.0,
    tag="basket",
    slice=False,
    instrument_token="NSE_EQ|INE002A01018",
    order_type="LIMIT",
    transaction_type="BUY",
    disclosed_quantity=0,
    trigger_price=0.0,
    correlation_id="r-1"
)])

order_v2.cancel_multi_order(tag="basket")
order_v2.exit_positions(tag="intraday")
```

### Order State (v2)

```python
order_v2.get_order_book(api_version="2.0")
order_v2.get_order_status(order_id="...", api_version="2.0")
order_v2.get_order_details(order_id="...", api_version="2.0")
order_v2.get_trade_history(api_version="2.0")
order_v2.get_trades_by_order(order_id="...", api_version="2.0")
```

### Order Status Values

`open`, `complete`, `cancelled`, `rejected`, `trigger pending`

### Key Constants

| Category | Values |
|----------|--------|
| Transaction | `BUY`, `SELL` |
| Order type | `MARKET`, `LIMIT`, `SL`, `SL-M` |
| Product | `I` (intraday), `D` (delivery/CNC), `CO` (cover), `OCO`, `MTF` |
| Validity | `DAY`, `IOC` |
| Exchange | `NSE`, `NFO`, `CDS`, `BSE`, `BFO`, `BCD`, `MCX` |

---

## Order Validation

Always validate before placing live orders:

```python
from scripts.upstox_helpers import validate_order

result = validate_order(
    instrument_token="NSE_EQ|INE002A01018",
    transaction_type="BUY",
    order_type="LIMIT",
    product="D",
    quantity=1,
    price=2500.0,
    lot_size=None  # pass lot_size from resolve_instrument_key for F&O
)
# result = {valid: bool, errors: list, warnings: list, order_preview: dict}
```

### Validation Checks

1. `instrument_token` format `SEGMENT|IDENTIFIER`
2. Known product code
3. F&O lot-size multiple (pass `lot_size` from `resolve_instrument_key`)
4. LIMIT requires price > 0; MARKET gets a caution
5. quantity > 0

---

## Sandbox Mode

```python
configuration = upstox_client.Configuration(sandbox=True)
configuration.access_token = os.environ["UPSTOX_SANDBOX_ACCESS_TOKEN"]
api_client = upstox_client.ApiClient(configuration)
```

No separate base URL — the SDK `sandbox` flag switches the environment.

**Always test in sandbox before going live.**

---

## Error Handling

| HTTP | Meaning | Action |
|------|---------|--------|
| 400  | Bad request / invalid params | Check body/required fields |
| 401  | Unauthorized | Token expired/invalid — re-auth |
| 403  | Forbidden | API not enabled / IP not whitelisted |
| 404  | Not found | Wrong order_id / instrument_key |
| 429  | Rate limit | Back off, exponential retry |
| 500  | Server error | Retry after brief wait |
| 503  | Unavailable | Retry |

### Common UDAPI Error Codes

| Code | Meaning |
|------|---------|
| `UDAPI10000` | Unsupported operation |
| `UDAPI100016` | Invalid credentials |
| `UDAPI10005` | Too many requests |
| `UDAPI100050` | Invalid token |
| `UDAPI100073` | Client ID inactive |
| `UDAPI100500` | Unexpected error |

### Exception Handling

```python
from upstox_client.rest import ApiException

try:
    order_v3.place_order(body)
except ApiException as e:
    if e.status == 401:
        print("Token expired — re-authenticate")
        raise SystemExit(1)
    if e.status == 429:
        print("Rate limited — back off")
    raise
```

### Rate Limits

- **Order placement** (place/modify/cancel/multi/GTT combined): 10/s, 500/min, 2000/30min
- **SEBI-registered algo**: 50/s
- **Other standard APIs**: 50/s, 500/min, 2000/30min

### Debug Mode

```python
upstox_client.Configuration.debug = True
```

Status page: https://status.upstox.com

---

## v2 vs v3 API Classes

| Concern | v3 (preferred) | v2 (legacy) |
|---------|----------------|-------------|
| Orders | `OrderApiV3` — no `api_version` | `OrderApi` — `api_version` required |
| GTT | `OrderApiV3.place_gtt_order()` | — |
| LTP/OHLC/Greeks | `MarketQuoteV3Api` — no `api_version` | `MarketQuoteApi` — `api_version` required |
| Candles | `HistoryV3Api` — no `api_version` | `HistoryApi` |
| Funds/Margin | `UserApi.get_user_fund_margin_v3()` | `UserApi.get_user_fund_margin()` |

Multi-order, order book, trades, brokerage, P&L, options, holidays, convert-position remain on v2 classes.

---

## Safety Guardrails

Before `place_order` / `modify_order` / `cancel_order` / `place_gtt_order`:

1. **Confirmation required** — show full order preview, get explicit user confirmation
2. **Default order type LIMIT** — never MARKET unless explicitly requested
3. **Default quantity** 1 (share/lot) when unspecified
4. **Lot-size validation** — reject F&O qty not a multiple of `lot_size`
5. **Market Price Protection** — MARKET orders auto-bounded by Upstox MPP; set `market_protection` (%) for own buffer
6. **Kill switch** — `UserApi.update_kill_switch([{segment, action}])` with `DISABLE` cancels pending orders + blocks new ones (~12-hour re-enable lock)
7. **Sandbox first** when testing
8. **No hardcoded secrets** — always `os.environ`

### Kill Switch Segments

`NSE_EQ`, `BSE_EQ`, `NSE_FO`, `BSE_FO`, `NCD_FO`, `BCD_FO`, `MCX_FO`, `NSE_COM`

---

## Project Integration Notes

### How This Skill Is Used

1. **Market data fallback only** — When Angel One is rate-limited or unavailable, the `FailoverMarketDataProvider` automatically switches to Upstox for candle/quote data
2. **Instrument mapping** — `InstrumentMapper` translates between Angel One tokens and Upstox instrument keys
3. **Order execution** — Angel One remains the sole order execution broker; Upstox orders are never auto-placed
4. **Recovery** — After cooldown, health-checks determine if Angel One has recovered; traffic switches back automatically

### Key Files

- `src/alpha/intelligence/market_data/upstox_provider.py` — Upstox market data provider
- `src/alpha/intelligence/market_data/failover_provider.py` — Failover/circuit-breaker logic
- `src/alpha/intelligence/market_data/instrument_mapper.py` — Angel One ↔ Upstox mapping
- `src/alpha/cli/bootstrap.py` — Provider initialization and wiring
- `src/alpha/infrastructure/config/models.py` — `UpstoxConfig` and `FailoverConfig` models
- `config/base.yaml` — Default configuration (failover disabled by default)

### Configuration

```yaml
# config/base.yaml
upstox:
  api_key: ""            # from env: UPSTOX_API_KEY
  api_secret: ""         # from env: UPSTOX_CLIENT_SECRET
  analytics_token: ""    # from env: UPSTOX_ANALYTICS_TOKEN (preferred)
  access_token: ""       # from env: UPSTOX_ACCESS_TOKEN (legacy, optional)
  exchange: NSE
  enabled: true          # enable Upstox market-data fallback

failover:
  enabled: true                       # master switch
  auto_market_data_failover: true     # auto-switch market data
  auto_order_failover: false          # NEVER auto-switch orders
  rate_limit_threshold: 3             # consecutive rate-limits before circuit open
  failure_threshold: 3                # consecutive failures before circuit open
  cooldown_seconds: 30                # min time in fallback before recovery check
  recovery_check_seconds: 15          # interval between primary health checks
  max_cooldown_seconds: 300           # max cooldown before permanent switch
```

### State Machine

```
PRIMARY_HEALTHY
     |  rate-limit / transient failure
     v
PRIMARY_RATE_LIMITED  (circuit open)
     |  cooldown expires
     v
FALLBACK_ACTIVE  (Upstox in use)
     |  primary health check passes
     v
PRIMARY_RECOVERY_CHECK
     |  confirmed healthy
     v
PRIMARY_HEALTHY  (switch back to Angel One)
```
