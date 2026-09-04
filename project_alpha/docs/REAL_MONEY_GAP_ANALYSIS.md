# Project Alpha — Phase 0: Full Current-System Audit & Gap Analysis

Generated: 2026-08-12. Read-only audit. No code was modified.

Safety state verified at audit time:
`broker=paper`, `mode=paper`, `enable_live_trading=false`. Live order APIs are
reachable in code but gated behind `enable_live_trading` + `execution.mode`.
No live order placements can occur with current config.

---

## 0. Architecture map (verified, with exact files)

| Layer | File | Status |
|---|---|---|
| Config | `src/alpha/infrastructure/config/models.py`, `loader.py`, `config/base.yaml` | ✅ |
| Bootstrap | `src/alpha/cli/bootstrap.py` | ✅ |
| Market data | `angel_one_provider.py`, `realtime_feed.py`, `candle_engine.py`, `quality.py`, `service.py` | ✅ |
| Data quality | `intelligence/market_data/quality.py` | ✅ |
| Evidence | `evidence/journal.py`, `storage.py`, `engine.py` | ✅ |
| Signals | `intelligence/signals/service.py`, `strategies/*` | ✅ |
| Risk | `risk/engine.py`, `risk/rules.py` | ⚠️ |
| Execution | `execution/service.py`, `models.py`, `broker.py`, `paper_broker.py` | ⚠️ |
| Broker (Angel) | `execution/brokers/angel_one.py` | ⚠️ live-orders gated off |
| Portfolio | `portfolio/service.py`, `models.py`, `sizing.py` | ⚠️ no broker reconciliation |
| Monitoring | `monitoring/service.py`, `health.py` | ✅ |
| Runtime | `runtime/runner.py`, `state.py`, `lifecycle.py`, `scheduler.py` | ⚠️ |
| Telegram | `notifications/telegram_bot.py`, `telegram.py` | ✅ read-only commands |
| Safety preflight | `cli/safety.py` | ✅ |

Flow is exactly as required: provider → quality → candle engine → features →
signals+confidence → **RiskEngine** → **ExecutionService** → broker →
portfolio. Strategy never calls the broker — it emits `SignalEvent`; the risk
engine consumes it. Architecture separation is CORRECT.

---

## 1. Audit findings by area

### 1.1 Risk engine — `risk/engine.py`, `risk/rules.py`

| Item | Status | Location |
|---|---|---|
| Kill switch rule | ✅ | `rules.py:193 KillSwitchRule` |
| Max position size (lots) | ✅ | `rules.py:40 MaxPositionSizeRule` |
| Max open positions | ✅ | `rules.py:56 MaxOpenPositionsRule` |
| Max exposure % | ✅ | `rules.py:73 MaxExposureRule` (REQUIRES `metadata.current_price`) |
| Max daily loss % | ✅ | `rules.py:96 MaxDailyLossRule` (in-memory, resets on restart) |
| Max drawdown % | ⚠️ | `rules.py:124 MaxDrawdownRule` (peak tracked in-memory only) |
| Per-trade risk % | ✅ | `rules.py:145 PerTradeRiskRule` (REQUIRES SL + price metadata) |
| Cooldown after loss | ✅ | `rules.py:169 CooldownRule` |
| Max daily **realised** loss | ⚠️ | `MaxDailyLossRule` tracks realized only; no separate unrealized gate |
| Max trades/day | ❌ | no `max_trades_per_day` anywhere |
| Max concurrent positions (validated) | ✅ | via `MaxOpenPositionsRule` |
| Consecutive-loss circuit breaker | ❌ | `consecutive_loss_reduction` exists in config (`models.py:46`) but **no rule consumes it** |
| Margin / funds validation | ❌ | no funds/margin retrieval or check |
| Strategy-level limits | ❌ | no per-strategy limits |
| **Fail-closed on unknown/rule error** | 🔴 | `engine.py:117-124` — a rule exception is caught and `continue`d, then approval proceeds. **This violates the "never silently approve when risk state unknown" rule.** |
| Broker kill switch | ❌ | only trackable via `KillSeverity` in config; no independent switch |
| Market-data kill switch | ❌ | no linkage between feed staleness and risk engine |
| Daily-loss kill switch | ❌ | `MaxDailyLossRule` rejects but does NOT activate a kill switch |
| Kill-switch persistence | ❌ | `KillSwitchRule._active` is in-memory; **lost on restart** |
| External orchestration of kill switch | ✅ | `engine.py:178 activate_kill_switch` |

Notes:
- `RiskEngine.evaluate` returns `RiskDecisionEvent`; execution only continues on
  `APPROVED`/`MODIFIED` (`execution/service.py:92`).
- `record_trade_result` (`engine.py:257`) feeds realized P&L into daily-loss +
  cooldown rules — ✅ live-updating path exists.
- `MaxExposureRule`/`PerTradeRiskRule` silently PASS when price/SL metadata is
  missing (checks `<= 0` → `pass_`). That is **fail-open on missing data**.

### 1.2 Execution engine — `execution/service.py`, `models.py`

| Item | Status | Location |
|---|---|---|
| Order state machine (PENDING→SUBMITTED→ACCEPTED→FILLED) | ✅ | `models.py:89 transition()` |
| Failure states REJECTED/CANCELLED/EXPIRED | ✅ | `models.py:41-50` |
| Partial fills | ✅ | `models.py:100 add_fill()` |
| Retry policy | ✅ | `service.py:192 _submit_with_retries` |
| Timeout handling | ⚠️ | config exists (`execution.timeout_seconds`) but **never enforced** in service |
| Pre-trade execution gate | ❌ | nothing between risk decision and broker call |
| **Unknown order state** | 🔴 | an exception → retried; if all fail → `REJECTED`. **No UNKNOWN state, no reconciliation query before a new order** (violates spec) |
| **Idempotency/duplicate prevention** | 🔴 | `Order.order_id` is a fresh `generate_uuid()` per call (`models.py:62`); **no idempotency key from the signal**; retries of a timed-out submission can place duplicate live orders |
| Order modification | ❌ | no modify path |
| Cancel | ✅ | broker interface has `cancel_order` |
| Order status query | ⚠️ | broker interface has `get_order_status`; **ExecutionService never polls it** to resolve nonzero fills |
| Broker-disconnect order state | ❌ | not modeled |
| Order lifecycle persistence | ❌ | orders are in-memory only |
| Audit trail per order | ✅ | `service.py:263 _audit_execution` |

Critical bug candidates in `service.py`:
- `_build_order` reads `decision.risk_snapshot.get("instrument")` — the runner
  must patch `risk_snapshot["instrument"]` (runner.py:897). If absent → defaults
  to `"NIFTY"`. Fragile and dangerous for multi-symbol.
- `_STATUS_MAP` maps `ACCEPTED → EventOrderStatus.PENDING` but a fully accepted
  market order that is not yet reported FILLED is treated PENDING; the runner
  still calls `portfolio.process_trade` with `execution_event.filled_quantity`
  (possibly 0) and records a Trade with quantity 0 — position corruption risk.

### 1.3 Angel One broker adapter — `execution/brokers/angel_one.py`

| Item | Status | Location |
|---|---|---|
| Live-order gating | ✅ | `_assert_live_allowed` (`:124`) requires mode live/paper_angel + enable_live_trading |
| Credential requirement | ⚠️ | `_require_credentials` runs **only when enable_live_trading=True** (`:105-107`) |
| Login + JWT handling | ✅ | `:147 _do_login`, `_strip_bearer` |
| Login cooldown / rate-limit | ✅ | `:26,194` 60s cooldown |
| TOTP | ✅ | `:201` |
| Order payload build | ✅ | `:279 _build_payload` (exchange hardcoded "NSE") |
| **`clientorderid` not sent** | 🔴 | payload has no client-order id — Angel can't dedupe; duplicates possible |
| Response → OrderResult normalization | ✅ | `:316` |
| **get_order_status uses hardcoded `variety="NORMAL"` cancel** (in `cancel_order`) | ⚠️ | `:239` — SL orders/variety mismatch risk |
| Position retrieval | ❌ | **no `getPositions`/position list method** in adapter |
| Funds/margin retrieval | ❌ | no method |
| Broker health | ✅ | `:266 health_check` via getProfile |
| **Rate-limit on order/quote APIs** | 🔴 | none — only login cooldown; quote "Access denied because of exceeding access rate" can surface raw to users |
| Reconnect/session reuse | ✅ | session retained; `_ensure_session` |

### 1.4 Portfolio & reconciliation — `portfolio/service.py`, `models.py`

| Item | Status | Location |
|---|---|---|
| Position open/modify/close | ✅ | `models.py:79 add_trade` |
| Realized / unrealized P&L | ✅ | `models.py:54-77` |
| Mark-to-market | ✅ | `models.py:118`, `service.py:107` |
| **Persistence** | 🔴 | Portfolio is in-memory; **lost on restart** (runner/boot always create fresh `Portfolio()`) |
| **Broker reconciliation** | 🔴 | none — broker positions never fetched; local state assumed correct |
| **Restart recovery of positions** | 🔴 | after a restart local portfolio is empty → risk limits computed on zero positions → **dangerous under live** |
| Position-mismatch detection | ❌ | none |
| Unknown-position handling | ❌ | none |
| Available/used margin | ❌ | none (cash proxy only) |

### 1.5 Telegram manual-order paths — `notifications/telegram_bot.py`

| Item | Status | Location |
|---|---|---|
| Read-only analysis commands | ✅ | `/next`, `/status`, `/watchlist`, `/report` |
| **Place-order command** | ❌ | **none** — no `/buy`, `/sell`, `/order`. GOOD. |
| Start trading | ⚠️ | `/start` → `_run_trading()` loop → `_build_market_message` — analysis only, **does not execute orders** ✅ |
| **`/start` `_run_trading` does not run risk or fill** | ✅ | it only scans + reports, no `execution_service` calls |
| Chat authorization | ✅ | `telegram_bot.py:537` only responds to configured chat_id |
| Command auth (passcode) | ❌ | any message from the configured chat is accepted |
| Rate limiting on Telegram | ❌ | none |
| Duplicate command protection | ⚠️ | `/stop` idempotent; `/start` guards `_running` |

### 1.6 Market-data safety gates — `quality.py`, `realtime_feed.py`, `candle_engine.py`

| Item | Status | Location |
|---|---|---|
| Duplicate tick detection | ✅ | `quality.py:211` |
| Out-of-order tick handling | ✅ | `quality.py:209` + `candle_engine.py:152` |
| Stale-data detection | ✅ | `quality.py:217`, `realtime_feed.py:414 is_stale()` |
| Price-jump detection | ✅ | `quality.py:218-224` |
| Timestamp validation | ⚠️ | used for staleness; no cross-session clock validation |
| Candle completeness gating | ✅ | `candle_engine.py` only emits complete candles |
| Missing-interval/gap detection | ✅ | `candle_engine.py:117-123`, `realtime_feed` counters |
| Heartbeat handling | ⚠️ | Angel comments/close drive staleness; no explicit app-level heartbeat |
| Reconnect + backoff | ✅ | `angel_one_provider.py:618-669` |
| Feed health state | ✅ | `MarketFeedState`, `SystemHealthEvent` |
| **Trading halt on stale data** | 🔴 | `runner.py:791` only `logger.warning("feed is stale")` — **signals still flow to risk→execution**. No gate stops new orders when data is stale. |

### 1.7 Kill switches — `risk/rules.py`, `engine.py`, events

| Item | Status | Location |
|---|---|---|
| Single global kill switch | ✅ | `KillSwitchRule` + `activate_kill_switch` + `KillSwitchEvent` |
| Independent BROKER/MARKET_DATA/RISK/STRATEGY/DAILY_LOSS | ❌ | one switch only |
| Persistence across restart | 🔴 | in-memory only |
| Audit on activation | ✅ | `engine.py:198` |
| Alert on activation | ⚠️ | logs only; no Telegram send in `activate_kill_switch` |
| Deliberate recovery | ⚠️ | `deactivate_kill_switch` exists but no password/confirmation |

### 1.8 Idempotency & duplicate-order protection

| Item | Status |
|---|---|
| Deterministic order identity from signal | ❌ |
| `clientorderid` forwarded to Angel | ❌ |
| Idempotent retry (safe resubmit) | ❌ |
| Dedup after restart / reconnect / Telegram repeat | ❌ (dedup only at SignalService level for identical signals, per `signals.dedup_cooldown_minutes`) |
| Duplicate-response tolerant processing | ⚠️ | `add_fill` guards over-fill but same order can still be re-executed |

### 1.9 Restart/recovery

| Item | Status |
|---|---|
| Evidence journal survives restart | ✅ `evidence/storage.py` JSONL |
| Audit survives | ✅ `logging/audit.py` append-only |
| Portfolio/positions survive | 🔴 no |
| Order state survives | 🔴 no |
| Kill switch survives | 🔴 no |
| Daily-loss counter survives | 🔴 no |
| Broker position reconciliation on boot | 🔴 no |

### 1.10 Config & live-trading locks — `loader.py`, `models.py`, `cli/safety.py`

| Item | Status |
|---|---|
| `enable_live_trading` default false | ✅ `models.py:297` |
| Broker select gates | ✅ `bootstrap.py:429-477` (live only if broker+mode+enable match) |
| Runner refuses production w/o enable | ✅ `runner.py:644-661` |
| Preflight safety checks | ✅ `cli/safety.py` |
| **ENV override can flip live on** | ⚠️ `loader.py:133` — `ALPHA_ANGEL_ONE__ENABLE_LIVE_TRADING=true` would set it. Intended convenience but a foot-gun; acceptable as long as Railway env is not misconfigured. |
| Missing ${VAR} resolves empty (no crash) | ⚠️ `loader.py:64` — silently empty, meaning `enable_live_trading` would just stay false. Safe direction. |

### 1.11 Persistence & audit/evidence

| Item | Status |
|---|---|
| Append-only audit + fsync | ✅ `audit.py:130` |
| Evidence journal (signal lifecycle, ids) | ✅ `journal.py` |
| **Order/position/risk snapshot persistence** | ❌ |

### 1.12 Monitoring/health

| Item | Status |
|---|---|
| Component checks (bus, broker, md, feed, audit, config, ml) | ✅ `health.py` |
| Alert routing to Telegram | ✅ `monitoring/service.py:117` |
| Periodic cadence | ✅ `runner.py:1533 _run_health_check` (15 min) |
| **Health gate blocks orders?** | ❌ monitoring is advisory only |
| Pre-live certification check | ❌ not present |

---

## 2. Classification summary

- ✅ PRESENT and production-grade: config system, event bus, data quality gates,
  candle engine completeness control, Angel feed reconnect/backoff, audit
  append-only, evidence journal, monitoring, read-only Telegram commands, gating
  of live broker behind `enable_live_trading`, safety preflight.
- ⚠️ PARTIAL: risk rules breadth, retry/timeout enforcement, order-accepted
  fill resolution, broker session reuse, drawdown/daily-loss counters (volatile),
  hardcoded NSE/variety in broker.
- ❌ MISSING: position reconciliation, portfolio/order/kill/daily-loss
  persistence, margin/funds checks, consecutive-loss breaker, max-trades/day,
  per-strategy limits, execution gate, UNKNOWN order state, idempotency,
  `clientorderid`, positions/funds API methods, independent kill switches,
  pre-live certification, monetary halt-on-stale-data.
- 🔴 UNSAFE for real money today:
  1. `risk/engine.py:117-124` fail-open on rule error.
  2. `execution/service.py` retry can double-submit; no `clientorderid`.
  3. No UNKNOWN-order-state reconciliation.
  4. Restart wipes portfolio+daily-loss+kill switch; no broker reconciliation.
  5. Runner does not block orders on stale market feed (`runner.py:791`).
  6. `unknown quantity on ACCEPTED-then-not-filled` order → 0-qty trades.

With `broker=paper`/`mode=paper` everything above is confined to paper; **none
of the 🔴 items is currently able to place a live order** because
`_assert_live_allowed` + `enable_live_trading=false` block the Angel broker.

---

## 3. GAP ANALYSIS → prioritized plan

### P0 — Mandatory before ANY real-money capability

1. **Risk engine fail-closed** — rule exceptions must reject the signal, never
   `continue`. Missing price/SL metadata must fail-closed (config toggle).
   `risk/engine.py`, `risk/rules.py`.
2. **Execution order state machine hardening** — add `UNKNOWN` status, accepted
   order polling via `get_order_status`, no 0-qty trade recording, timeout
   enforcement, reconciliation hook before any next order.
   `execution/models.py`, `execution/service.py`.
3. **Idempotency / duplicate-order protection** — deterministic order id from
   `signal_id` (+ timestamp), forward `clientorderid` to Angel, idempotent retry
   (never resubmit an UNKNOWN/possibly-accepted order), dedup across restart.
   `execution/models.py`, `execution/service.py`, `execution/brokers/angel_one.py`.
4. **Portfolio & broker reconciliation** — broker positions/funds fetch,
   `reconcile()` before permitting new orders, block on mismatch/unknown.
   `execution/brokers/angel_one.py`, `portfolio/service.py`.
5. **Persistence of safety-critical state** — kill switch, daily realized
   loss, peak, open positions, pending order state, trade history →
   JSONL/SQLite that survives restart and is reloaded at boot.
6. **Halt-on-stale-market-data** — feed staleness/disconnect/quality-critical
   → market-data kill switch → block strategy→risk→execution.
7. **Independent kill switches** + `DAILY_LOSS_KILL` auto-activation + survivor
   restart + Telegram alert + deliberate recovery.
8. **Execution gate** — final independent barrier before broker; runs risk
   snapshot + idempotency + reconciliation checks together.
9. **Tests for every new component** (unit/integration/failure/boundary) plus
   restart/recovery; keep the 1480-test suite green.

### P1 — Required for production robustness

10. Max trades/day, max concurrent positions enforcement in risk engine,
    consecutive-loss breaker consuming `consecutive_loss_reduction`, per-strategy
    limits, margin/funds validation interface with paper stub.
11. Stale-data/no-heartbeat handling upgrades, tick clock validation, circuit
    breaker drop% applied.
12. Broker: `getPositions`, funds/margin, exchange/product/variety from config
    (remove NSE/MIS/DEFAULT hardcodes), order-modify, rate-limit/cooldown for
    order+quote APIs, reconnect/session-refresh.
13. Pre-live certification gate (Phase 11 checklist) as a runnable module
    (`alpha certify`) gating any live start.
14. Recovery test suite: crash/restart/disconnect/reconnect/duplicate/partial
    fill/position mismatch + Telegram-kill switch command.
15. Harden `/start`/`/next` to validate market data health + risk gate before
    anything actionable.

### P2 — Improvements

16. Strategy-level risk budgets, dynamic sizing integration into risk engine
    (percent-risk sizing exists `sizing.py` but unused by runtime).
17. Command authorization (pin/passcode) + rate-limit on Telegram, allowlist.
18. Health-driven auto-kill on repeated critical events, EOD reconciliation
    report, marginal-price checks, more granular SILENCE on stale→resume.

---

## 4. Explicit "keep unchanged"

- Separation strategy→risk→execution (never direct broker calls).
- `enable_live_trading=false` + paper broker + `execution.mode=paper`.
- Data-quality gates, candle completeness, reconnect/backoff design.
- Read-only Telegram surface (no buy/sell commands) until P0 done.
- Audit/evidence immutability & fsync.
- Existing 1480 passing tests + mypy clean baseline.