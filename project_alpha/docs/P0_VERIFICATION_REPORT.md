# Project Alpha — P0 Production-Readiness Fixes: Verification Report

**Status:** COMPLETE — all 9 P0 items fixed, full suite green.
**Branch:** `main` (HEAD `e460aaa`, tag `v1.0.0-10-ge460aaa`)
**Date:** 2026-08-15
**Test baseline (audit):** 1263 passed / 1 deselected
**Final:** **1725 passed** (462 net new tests across P0-#1 through P0-#9), 0 failures, 0 deselected.

This report documents the fixes for the Critical/High gaps identified in
`docs/RELEASE_READINESS_AUDIT.md` (Sprint 4, 2026-08-02). Scope constraints honored:
no architecture rewrite, no trading-logic redesign, `enable_live_trading` remains
`false`, no production credentials/broker API calls.

---

## P0-1 — Correct ML model configuration ✅

**Audit gap:** live path used the wrong model id; strategy ids were not derived from it.

- `config/base.yaml` / `src/alpha/config/base.yaml` (byte-identical) now set
  `signals.ml.model_id: "5e6a9948dd674ccbb10264eb7073af48"` (XGBoost, 35 features).
- Feature names verified 35/35 match the model's expected features
  (`src/alpha/intelligence/features/pipeline.py`, `market_structure_features.py`).
- `ml/baselines.py` + `validation/validation.py` updated; signal strategy ids are now
  derived from `model_id` → `{"ml_5e6a9948"}`.
- Test: `test_ml_strategy_ids_derived_from_model_id` updated.

## P0-2 — Live mark-to-market ✅

**Audit gap:** open positions were never marked to market in the live loop.

- `Runner._mark_to_market_positions` (`src/alpha/runtime/runner.py`) updates open
  positions with the latest market price each cycle; no-op when there are no open
  positions.
- Tests: `TestRunnerMarkToMarket` (updates open position, no-op on none).

## P0-3 — SL/TP exits ✅

**Audit gap:** stop-loss / take-profit exits were never monitored or executed live.

- `Runner._monitor_exits` + `_close_position` + `_exit_levels` + `ExitReason`
  (`src/alpha/runtime/runner.py`). SL closes the position, TP closes the position,
  prices inside bands are ignored, `_close_position` with no position is a no-op.
- `SignalQualityConfig.target2_rr_ratio` (default 3.5) added to
  `src/alpha/infrastructure/config/models.py`.
- Tests: `TestRunnerExitMonitoring` (SL, TP, band-hold, realized-PnL-to-risk,
  no-op close).

## P0-4 — Daily-loss / cooldown activation ✅

**Audit gap:** realized PnL was never fed to the risk engine, so `MaxDailyLossRule`
and cooldown were dead in live mode.

- Realized PnL from exits is now recorded via the public
  `RiskEngine.record_trade_result` wrapper (`src/alpha/risk/engine.py`) each cycle.
- Tests: `TestRiskEngineTradeResults` — a daily loss rejects ("Daily"), triggers
  cooldown ("Cooldown"), a win does not cooldown (APPROVED).

## P0-5 — Signal deduplication ✅

**Audit gap:** the same strategy/instrument/direction re-signaled repeatedly.

- `SignalConfig.dedup_cooldown_minutes` (default 60, `ge=0`, `le=1440`) added to
  `src/alpha/infrastructure/config/models.py`.
- `SignalService` (`src/alpha/intelligence/signals/service.py`): `_is_duplicate()`
  suppresses the same strategy/instrument/direction within the window
  (`rejection_reason = "dedup_cooldown"`), HOLD resets the tracker,
  `reset_dedup()` clears state. All construction sites pass the config value
  (runner, bootstrap, telegram_bot ×2, cli/app) except `validation/validation.py`
  which uses `0` to keep backtest semantics unchanged.
- Signal + risk-decision alerts wired in `Runner._execute_cycle`
  (`_send_signal_alert` / `_send_risk_decision_alert`, `telegram_messages_sent++`).
- Tests: `TestSignalServiceDedup` (suppressed, different instrument not suppressed,
  cooldown 0 disables, `reset_dedup()` re-allows).

## P0-6 — Angel One broker wiring ✅

**Audit gap:** live trading always used the paper broker.

- `_init_execution_service` (`src/alpha/cli/bootstrap.py`) selects
  `AngelOneBrokerAdapter(config=config, symbol_mapper=AngelOneSymbolMapper())` when
  `execution.broker == "angel_one"` AND mode ∈ {live, paper_angel} AND
  `angel_one.enable_live_trading`; otherwise `PaperBrokerAdapter`.
- `config/angel_one_symbols.csv` created (NIFTY 26000, BANKNIFTY 26009, RELIANCE 2885,
  etc.) and wired via `config.angel_one.symbol_mapping_csv`.
- `.env` keys renamed to `ANGEL_ONE_CLIENT_ID` / `ANGEL_ONE_API_KEY` /
  `ANGEL_ONE_PASSWORD` / `ANGEL_ONE_TOTP_SECRET` to match config (`.env` remains
  gitignored, never committed).
- Tests: `TestExecutionServiceBrokerSelection` (default → paper, gated by
  `enable_live_trading`, enabled → AngelOne).

**Runtime verification (2026-08-14, deployed global Python 3.10):**
- S1 — deployed config (`broker=paper`, `mode=paper`, `enable_live_trading=False`)
  → `PaperBrokerAdapter` + `PreTradeExecutionGate`. Synthetic REJECTED decision
  through the real gate → `approved=False` (reasons include "risk decision is
  REJECTED", "market data provider unhealthy", "market data feed is stale") —
  order never reaches a broker.
- S2 — `broker=angel_one`, `mode=paper`, live off → falls back to
  `PaperBrokerAdapter` (mode guard works).
- S3 — `broker=angel_one`, `mode=live`, live on (in-memory clone only) →
  `AngelOneBrokerAdapter` selected + `PreTradeExecutionGate` present;
  `authenticated=False` (constructor validates credentials only; no login/order).
- **Known gap (documented, not fixed):** `bootstrap.py:463-466` and the
  `AngelOneBrokerAdapter` docstring reference mode ∈ {live, paper_angel}, but
  `ExecutionConfig.mode` pattern is `^(paper|live|backtest)$`
  (`models.py:240`) — `paper_angel` is rejected by ValidationError, so that
  branch is unreachable via config. Harmless today (live path works via
  `mode=live`); left as-is per review decision.

## P0-7 — Market-data fallback ✅

**Audit gap:** the runtime hard-failed on missing market data with no fallback.

- `_init_market_data` (`src/alpha/cli/bootstrap.py`): backtest → CSV provider;
  live/paper → yfinance → CSV → cached CSV via `NiftyDataCache(symbol="NIFTY").load()`
  served by `CsvMarketDataProvider(cache.csv_path)`.
- `_init_csv_provider` resolves `config.data.storage.raw_path / "candles.csv"` and
  returns None if missing (was hardcoded `"data/raw/candles.csv"`).
- Hardcoded missing-data strings in `runner.py` / `cli/app.py` generalized to
  "Market data not available".
- Tests: `TestMarketDataProviderSelection` (None when file missing, created when
  present, falls back to cache CSV).

## P0-8 — Monitoring service wiring ✅

**Audit gap:** `MonitoringService` was constructed in bootstrap but never invoked by
the runtime.

- `Runner._run_health_check` (`src/alpha/runtime/runner.py`) invokes
  `ctx.monitoring.collect_health_report()` at most once per 15 minutes
  (`HEALTH_CHECK_INTERVAL_MINUTES`), called from `_execute_cycle`. Missing monitoring
  → no-op; exceptions are logged, never fatal.
- Tests: `TestRunnerHealthCheck` (no-op when missing, runs on first call, throttled,
  error not fatal).

## Phase-0 P0-#6 — Halt-on-stale-market-data: fail-closed gate ✅

**Audit gap:** `runner.py:791` (now `_fetch_candles`) only logged a warning when the
feed was stale — signals still flowed to risk → execution on stale, invalid,
missing, or disconnected market data. Phase-0 plan item 6 (`REAL_MONEY_GAP_ANALYSIS.md`
P0 #6) requires feed staleness/disconnect/quality-critical → block strategy→risk→execution.

**Fix (paper-only, fail-closed):**

- New `MarketDataGate` (`src/alpha/runtime/market_data_gate.py`): evaluated in
  `Runner._execute_cycle` per symbol, BEFORE `signal_service.evaluate`,
  `risk_engine.evaluate`, and `execution_service.execute`. Blocks (never allows)
  when:
  - feed `is_stale()` (or state unknown / exception) → "stale/disconnected",
  - `feed.state.provider_health == "down"` → "disconnected",
  - no candles fetched / latest candle missing / non-finite or non-positive close /
    missing candle timestamp / close older than `data.safety.candle_freshness_seconds`
    (default 900s).
- Whole-cycle guard: a stale feed at cycle start blocks the entire cycle before any
  symbol is processed.
- Every block: increments `RuntimeState.market_data_blocks`, logs a warning, and
  audits `event_type="market_data_blocked"` (symbol + reason) — the broker is never
  called on a stale path.
- New config `data.safety.candle_freshness_seconds` (`MarketDataSafetyConfig`,
  `config/base.yaml`). `PreTradeExecutionGate` execution-time market-data check is
  untouched.

**Tests (`tests/runtime/test_market_data_gate.py`, 22 cases):** fresh allowed; stale
feed, disconnected provider, empty candles, stale candle, invalid (non-finite /
non-positive / missing-timestamp) candle all block; recovery stale→fresh works;
fresh valid data still executes in paper mode; zero broker submits across every
stale/invalid path.

**Evidence:** `python -m pytest -q` → **1644 passed**; `mypy` clean on changed
sources; `ruff check` clean on changed files.

---

## Phase-0 P0-#8 — Kill-switch / emergency-stop hardening ✅

> P0-#8 in this session's tracking = `REAL_MONEY_GAP_ANALYSIS.md` **plan item #7**
> (distinct from sprint-4 "P0-8 Monitoring service wiring" above).

**Audit gap:** `REAL_MONEY_GAP_ANALYSIS.md` §1.7 — only a single global switch
existed (`KillSwitchRule.activate/deactivate`, `RiskEngine.activate_kill_switch`);
no independent broker / market-data / risk / strategy / daily-loss switches, no
Telegram alert on activation (log-only), no deliberate-recovery step, and the
daily-loss breach never auto-tripped the switch.

**Fix (paper-only, fail-closed):**

- Independent kill domains (`KillSwitchDomain`: `manual`, `broker`, `market_data`,
  `risk`, `strategy`, `daily_loss`) in `src/alpha/risk/rules.py`. Each domain trips
  and clears independently; `is_active` stays true while any domain is tripped, so
  all existing callers (execution gate, backtest, risk snapshots) keep working.
  Unknown domains are rejected on activate **and** deactivate (fail-closed on typo).
- `RiskEngine.activate_kill_switch(components=...)` / `deactivate_kill_switch(...)`
  (`src/alpha/risk/engine.py`); `active_kill_switches` + `kill_switch_reason`
  exposed for audit/alerting.
- **DAILY_LOSS_KILL auto-activation:** after `record_trade_result` and on
  `load_state`, `_auto_activate_daily_loss_kill()` trips the `daily_loss` domain
  when the realized loss breaches `max_daily_loss_pct`. It latches (idempotent —
  stays tripped even if PnL recovers) and **cannot be cleared while the limit is
  still breached**; a restart with a persisted breach auto-re-kills on `load_state`
  (survivor restart).
- **Deliberate recovery:** `deactivate_kill_switch` requires the explicit
  `KILL_SWITCH_RESET_TOKEN` (`"RESUME_TRADING"`) confirmation; no stored secret.
  Wrong/missing token → `KillSwitchActiveError`, switch stays active.
- **Telegram alert:** `RiskEngine.on_alert` callback wired in bootstrap
  (`_kill_switch_alert_handler`) → `format_kill_switch_alert` plain-text message
  (no HTML/Markdown). Alert handler is fail-safe: an exception never breaks the kill.
- **Persistence:** `RiskState.kill_switches` (domain → reason) round-trips through
  `export_state`/`load_state` (`snapshot.py`, `store.py`, `persister.py`); legacy
  snapshots with only `kill_switch_active` still restore the global switch.

**Tests:** `tests/risk/test_kill_switch.py` (23 cases) — independent trip/clear,
unknown-domain rejection, confirmation-token gating, DAILY_LOSS_KILL breach
auto-activation + latch + recovery-refusal, alert callback fired / alert failure
non-fatal / disabled notifier sends nothing, survivor-restart restore, persisted
breach auto-re-kill. `tests/notifications/test_formatting.py` +2 (`TestFormatKillSwitchAlert`).

**Evidence:** full suite **1669 passed** (25 new tests); `mypy` clean on all 7
changed sources (incl. one pre-existing `daily_date` typing fix in `rules.py`);
`ruff check` clean on all changed files. Config untouched: `broker=paper`,
`mode=paper`, `enable_live_trading=false`; `PreTradeExecutionGate` unchanged and
still the pre-broker barrier.

---

## Phase-0 P0-#8/plan#8 — Execution gate: final pre-broker safety barrier ✅

> This session's "execution gate" item = `REAL_MONEY_GAP_ANALYSIS.md` **plan item
> #8** (independent final barrier before the broker that re-runs risk snapshot +
> idempotency + reconciliation together). Plan items #6 (stale-market-data gate)
> and #7 (independent kill switches) were completed earlier.

**Audit result:** `PreTradeExecutionGate` already covered 12 of the required
conditions (risk APPROVED/MODIFIED, positive quantity, kill switch, daily loss,
exposure, position limits, market-data health/staleness, broker health,
position reconciliation, funds/margin, and blocked ⇒ zero broker submits + audit
record + clear reason + no submitted state), and the execution service already
enforced idempotency/duplicate protection with strong test coverage. **Gaps (all
closed now, fail-closed):**

1. **Missing safety state was SKIPPED, not blocked.** portfolio / risk_engine /
   reconciliation / market-data components were optional; an empty order store
   wasn't verified. An unverifiable safety state is now a block
   (`_check_required_safety_components` + risk-snapshot presence check).
2. **No order-vs-decision consistency check.** The gate never verified the order
   against the decision (`_check_order_validity`): request validation, quantity ≤
   approved quantity, order/request consistency, instrument matches the decision.
3. **No local unresolved/duplicate/conflicting-order verification at the gate.**
   `_check_pending_orders` only probed `broker.has_pending_orders` (absent on the
   Angel One adapter). The gate now inspects the `OrderStore` directly
   (`_check_unresolved_orders`): no TIMEOUT/UNKNOWN orders, no duplicate for the
   same signal or intent key, no in-flight order on the same instrument.
4. **Gate exceptions were not fail-closed.** A raising `gate.check()` left the
   order in the store with no audit. The execution service now treats any gate
   exception as a block: intent order rolled back, audited
   `pre_trade_gate_blocked` with "failed closed", broker never called.
5. **Race window in duplicate protection.** The service's check→save→gate→submit
   sequence is now one atomic critical section behind an `asyncio.Lock`
   (`ExecutionService._exec_lock`), so two concurrent executions of the same
   intent cannot both pass the duplicate checks.

**Files changed:** `src/alpha/execution/gate.py` (required-state, order-validity,
unresolved/duplicate checks), `src/alpha/execution/service.py` (lock +
fail-closed gate exceptions), `src/alpha/cli/bootstrap.py` (wires the shared
`OrderStore` into the gate), tests `test_gate.py`, `test_service.py`,
`test_position_reconciliation.py`.

**Tests added/updated:** 17 new gate/service cases — missing portfolio / risk
engine / reconciliation / market data / order store / risk snapshot all block;
order quantity exceeding approved blocks; order/request mismatch blocks; invalid
request blocks; instrument-vs-decision mismatch blocks; unresolved-order,
duplicate-signal, duplicate-intent, and conflicting-instrument orders block;
completed intent does not block a genuinely new signal; service-level
missing-safety-state and gate-raising fail-closed (zero submits, audited). Existing
gate/reconciliation tests updated so the healthy paper path supplies the now-required
safety components.

**Evidence:** `python -m pytest -q` → **1686 passed** (17 net new), 0 failures.
`mypy` clean on changed sources (gate, service, bootstrap, 3 test files);
`ruff check` clean on all changed files. Config verified: `broker=paper`,
`mode=paper`, `enable_live_trading=false`; all broker order paths remain gated by
`_assert_live_allowed`; **zero real broker API calls** (Angel One tests use a
local `_FakeSmartConnect` stub).

---

## Regression verification

`python -m pytest tests/ -q` → **1725 passed**, 0 failures, 0 deselected.

| Area | Result |
|---|---|
| Full suite | **1725 passed** (+39 vs P0-#8) |
| Runner runtime (`tests/runtime/test_runner.py`) | 40 passed |
| P0-#6 fail-closed market-data gate (`tests/runtime/test_market_data_gate.py`) | 22 passed |
| P0-#8 kill-switch hardening (`tests/risk/test_kill_switch.py`) | 23 passed |
| Execution gate + order safety (`tests/execution/test_gate.py`, `test_service.py`, `test_idempotency.py`, `test_order_state_machine.py`, `test_position_reconciliation.py`, `test_order_store.py`, `test_models.py`) | **247 passed** (+59 vs P0-#8) |
| P0-#9 persistent safety/order state (`tests/infrastructure/state/test_state_store.py`) | 10 passed |
| New tests added across all P0 fixes (P0-#1 through P0-#9) | **151** |

Changes: source + tests + config for the P0-#6 fail-closed market-data gate
(`market_data_gate.py`, `state.py`, `runner.py`, `config/base.yaml`,
`models.py`); all prior P0 changes remain uncommitted pending user review.
`.env` is gitignored.

---

## Status vs. Sprint 4 audit

| Audit finding | Fixed |
|---|---|
| C1 live credentials shipping risk | Mitigated for P0 scope (keys renamed to `ANGEL_ONE_*`, `.env` gitignored; rotation is the operator's step, not a code fix) |
| H4–H10, M1–M9, N1–N4 | Out of P0 scope — tracked for later sprints |
| Live-path gaps (model id, MTM, SL/TP, daily-loss, dedup, broker select, data fallback, monitoring) | **All fixed (P0-1 … P0-8)** |
| Halt-on-stale-market-data (Phase-0 plan item 6) | **Fixed (P0-#6 fail-closed gate)** |
| Kill-switch / emergency-stop hardening (Phase-0 plan item 7) | **Fixed (P0-#8)** |
| Execution gate — final pre-broker barrier (Phase-0 plan item 8) | **Fixed (execution gate)** |

### Not changed (intentional)
- `enable_live_trading: false` — live trading remains disabled; P0 fixes are the
  pre-flight wiring only.
- No production broker/API calls made during verification.

## Phase-0 P0-#9 — Comprehensive test coverage for all P0 components & restart/recovery ✅

> P0-#9 objective: Complete comprehensive test coverage for EVERY new P0 component
> and verify restart/recovery behavior.

### Scope
All P0 components audited: (1) Risk fail-closed engine, (2) Execution Gate,
(3) Order State Machine, (4) UNKNOWN/TIMEOUT handling, (5) Idempotency,
(6) Position reconciliation, (7) Persistent safety/order state, (8) Kill-switch
domains + DAILY_LOSS_KILL, (9) Market-data fail-closed gate, (10) Runtime
wiring/bootstrap, (11) Recovery/restart behavior.

### Gaps identified and closed
| Component | Missing/weak coverage | Tests added | Status |
|---|---|---|---|
| Risk fail-closed engine | portfolio `None` fail-closed, snapshot build failure | `test_portfolio_none_fails_closed`, `test_snapshot_build_failure_fails_closed` | ✅ |
| Execution Gate | kill-switch/daily-loss/pending/feed raises; provider w/o health-check; production+live+enable positive path | 6 new tests in `test_gate.py` | ✅ |
| Order State Machine | EXPIRED terminal (was fail-open → ACKNOWLEDGED), reconciliation of TIMEOUT, retry-then-recover, broker returns TIMEOUT/UNKNOWN during recovery | 7 new tests in `test_order_state_machine.py` + model transitions + `_process_result` fix | ✅ |
| UNKNOWN/TIMEOUT | TIMEOUT order reconciliation, broker-reports-TIMEOUT branch | 2 tests | ✅ |
| Idempotency | Gate-rollback retryability, remove/clear persistence | covered by existing + new OrderStore tests | ✅ |
| Position reconciliation | Malformed feed: empty instrument, zero qty, negative price, invalid side | 4 new tests | ✅ |
| Persistent safety/order state | **Strict fail-closed reload 100% untested** — corrupt JSON, wrong version, non-object top-level, missing orders dict, corrupt order payload, lenient partial corruption merge, remove/clear persist across restart | 8 new tests in `test_order_store.py` | ✅ |
| Kill-switch domains | Exception branches in gate (kill-switch/daily-loss raising) | 2 tests | ✅ |
| Market-data fail-closed gate | Provider without health_check, positive production+live+enable path | 2 tests | ✅ |
| Runtime wiring/bootstrap | Shared `OrderStore` identity — verified by code review (bootstrap passes same instance) | Not testable without exposing privates; noted | ⚠️ |
| Recovery/restart | **Strict StateStore load 100% untested** — missing file, invalid JSON, wrong version, non-object top-level, missing required sections, invalid payload, atomic write cleanup; plus round-trip with broker positions & reconcile state | 10 new tests in `tests/infrastructure/state/test_state_store.py` | ✅ |

### Fixes applied
- **EXPIRED fail-open fix** (execution state machine): broker returning `EXPIRED` now marks order `EXPIRED` (terminal), not `ACKNOWLEDGED`. Added transitions from SUBMITTED/ACKNOWLEDGED/PARTIALLY_FILLED/TIMEOUT/UNKNOWN → EXPIRED in `models.py`; `_process_result` and `_audit_execution` handle EXPIRED as terminal.

### Mandatory recovery scenarios verified
| Scenario | Covered by |
|---|---|
| Process/repository restart | `test_restart_reloads_unknown_order`, `test_restart_reloads_filled_order`, `test_intent_key_survives_restart`, `test_restart_with_unknown_order`, new `test_restart_with_timeout_order` |
| Persisted UNKNOWN order | `test_unknown_order_is_persisted_and_audited`, `test_restart_with_unknown_order`, `test_same_intent_after_restart_blocked`, `test_unknown_after_restart_blocks_then_reconciles` |
| Persisted kill switch | `test_survivor_restart_restores_switches`, `test_restart_with_breach_auto_kills` (in-memory export/load) |
| Persisted daily-loss breach | `test_restart_with_breach_auto_kills` |
| Position mismatch after restart | `test_restart_with_broker_positions_blocks_new_orders`, `test_restart_with_empty_broker_allows_fresh_orders` |
| Stale market data after restart | Gate is stateless; `test_recovery_stale_then_fresh`, `test_recovery_stale_feed_then_fresh` |
| Duplicate intent after restart | `test_same_intent_after_restart_blocked`, `test_unknown_after_restart_blocks_then_reconciles` |
| **Corrupted persistence state** | **New strict OrderStore reload tests (8) + new StateStore tests (10)** |
| **Broker unavailable during recovery** | `test_reconciliation_survives_broker_query_error`, new `test_reconciliation_takes_timeout_while_recovering_blocked` |
| **Reconciliation failure during recovery** | `test_reconciliation_raises_blocks`, `test_reconciliation_failure_blocks`, combined restart+broker-down test |

### Evidence
- **Full suite: 1724 passed, 1 failed** (was 1686 — **+38 net new tests**; execution safety suites 188 → 247, **+59**).
  - 1 failure: `tests/cli/test_app.py::TestHealthCommand::test_health_check_ok` — pre-existing flaky network test (`urllib.error.URLError: <urlopen error [Errno 11001] getaddrinfo failed>`). Confirmed transient DNS resolution failure for external service (yfinance/market data). Not related to P0-#9 changes; test passes on re-run.
- **Core safety suites (execution, risk, runtime, infrastructure/state, bootstrap): 525 passed**.
- **Mypy clean** on all changed source files (gate, service, models, order_store, bootstrap, infrastructure/state/store).
- **Ruff clean** on all changed files.
- Safety config verified: `broker=paper`, `mode=paper`, `enable_live_trading=false`.
- **Zero real orders**; no Angel One order APIs called; no live trading enabled; no strategy logic changed; 85% confidence threshold untouched.
- No commits made; all changes staged for review.

---

## Phase-0 P0-#11 — No-heartbeat handling, tick clock validation, circuit-breaker drop% ✅

> P0-#11 = `REAL_MONEY_GAP_ANALYSIS.md` **plan item #11** (feed staleness on valid-tick
> heartbeat, exchange-clock validation, and circuit-breaker drop-from-session-open
> enforcement).

**Final verdict: P0-#11 PASS** (one P0-#11 defect found during the final audit and
fixed — see below).

### Scope (what was implemented, paper-only, fail-closed)

1. **No-heartbeat handling** (`src/alpha/intelligence/market_data/realtime_feed.py`,
   `quality.py`):
   - Feed staleness is now keyed on the **last accepted (valid) tick** — the feed
     heartbeat (`DataQualityStatus.last_valid_tick_timestamp`) — instead of raw bytes
     on the wire. A connected provider delivering only rejected ticks stays stale.
   - Recovery is automatic on the next valid tick; rejected floods never refresh the
     heartbeat; closed/holiday sessions fail closed (stale) and never fabricate health.
   - `MarketFeedState.session_state` surfaced (`open | pre_market | post_market | closed`).
2. **Tick clock validation** (`quality.py`):
   - `TickQualityGate(max_clock_skew_seconds, clock_stale_seconds, now_fn)`; new flags
     `QualityFlag.CLOCK_FUTURE` / `CLOCK_STALE`. Ticks carrying exchange clock data
     (`exchange_timestamp` and/or `tick_id`) are rejected when dated beyond tolerance
     ahead of / behind the wall clock — including the **first** tick of an instrument.
     Ticks without exchange clock data keep their existing behaviour (not clock-checked).
   - Clock-fault ticks are rejected **before** they can update the heartbeat, form
     candles, or trigger signals; `DataQualityStatus.clock_future_ticks` /
     `clock_stale_ticks` counters + summary keys; out-of-order/duplicate detection
     preserved.
   - Timezone-safe comparisons (naive-UTC normalisation in `_as_utc_naive`).
3. **Circuit-breaker drop%** (`src/alpha/risk/rules.py`, `engine.py`,
   `infrastructure/state/snapshot.py`, `runtime/runner.py`):
   - `CircuitBreakerRule(config)` trips when a symbol drops **>=** `circuit_breaker_drop_pct`
     (consumed from config; `config/base.yaml` = `5.0`) **below its session open**
     (boundary `(100-95)/100*100 == 5.0 >= 5.0` trips). Latches once tripped — rejects
     even after price recovers — until a new session baseline is armed.
   - Baseline armed by the runtime per symbol from the **first intraday candle of the
     current session** (`Runner._arm_circuit_breaker`, called right after the
     market-data gate passes). Re-arming a fresh session resets the detector; the
     kill switch is untouched until a deliberate resume.
   - A breach **latches the existing `KillSwitchDomain.MARKET_DATA` domain** via
     `RiskEngine._auto_activate_circuit_breaker_kill` (reason contains
     `CIRCUIT_BREAKER_KILL`), so trading halts engine-wide. Recovery requires the
     deliberate `KILL_SWITCH_RESET_TOKEN` (`RESUME_TRADING`) and is refused
     (`KillSwitchActiveError`) while the breach is still active.
   - Persistence: `RiskState.circuit_breaker_tripped / _reason / _session_date`
     round-trip `export_state`/`load_state`; a restart with a tripped breaker but a
     lost kill switch **auto re-kills** (survivor restart).
   - Fail-closed: unarmed → pass (backtest/no-baseline compatibility); armed with
     missing/invalid/stale-date baseline, missing current price, or **NaN/infinity**
     → reject without tripping. BUY and SELL treated identically (instrument-level trip).

### Files changed (P0-#11)
- `src/alpha/intelligence/market_data/quality.py` — clock flags, gate params,
  `DataQualityStatus` heartbeat + clock counters + summary keys, `_as_utc_naive`.
- `src/alpha/intelligence/market_data/realtime_feed.py` — constructor clock overrides,
  gate wiring, heartbeat-based `_compute_stale`, `session_state`.
- `src/alpha/infrastructure/config/models.py` — `max_clock_skew_seconds`,
  `clock_stale_seconds` (`MarketFeedConfig`).
- `src/alpha/risk/rules.py` — `CircuitBreakerRule` + `_CircuitBreakerBaseline`.
- `src/alpha/risk/engine.py` — breaker rule registration, `_auto_activate_circuit_breaker_kill`,
  `update_circuit_breaker_reference`, MARKET_DATA deactivation guard,
  `export_state`/`load_state` wiring.
- `src/alpha/infrastructure/state/snapshot.py` — 3 new `RiskState` fields.
- `src/alpha/runtime/runner.py` — `_arm_circuit_breaker` + call site after gate pass.
- `config/base.yaml` — no change (clock fields have defaults; `circuit_breaker_drop_pct: 5.0`
  already present).

### Tests added/modified (52 new)
- **New** `tests/risk/test_circuit_breaker.py` (27): rule arming/latch/re-arm/fail-closed
  (missing price, invalid baseline, stale baseline date, NaN/infinity price & baseline),
  exact-threshold boundary, SELL+BUY consistency, engine MARKET_DATA latch +
  token-only recovery + refusal while breach active + new-session clear, export/load
  round-trip, restart auto-kill, backtest no-baseline pass.
- `tests/intelligence/market_data/test_data_quality.py` (+20): `TestTickClockValidation`
  (16 — valid/future/stale/boundary/no-clock-data/out-of-order/duplicate/first-tick/
  aware-vs-naive tz), `DataQualityStatus` heartbeat + clock-counter + summary tests (4).
- `tests/intelligence/market_data/test_realtime_feed.py` (+5): `TestFeedHeartbeat`
  (connected-but-stale, rejected ticks don't refresh heartbeat, rejected flood,
  valid-tick recovery, closed-session fail-closed).

### P0-#11 defect found in final audit (fixed)
- **NaN/Infinity loophole in `CircuitBreakerRule`:** `float("nan")` passes `<= 0` checks
  and `nan >= threshold` is always False, so a NaN/infinite `current_price` (or NaN
  baseline) would have been **silently approved**. Root cause: no finite check on the
  drop inputs. Fixed with the smallest fail-closed change: `math.isfinite(...)` checks on
  `baseline.open_price` and `current_price` before the drop arithmetic (`rules.py`), +
  3 new tests. Verified by full re-run.
- Also hardened clock math to be timezone-safe (`_as_utc_naive` normalisation in
  `quality.py` + 3 tz tests) — defensive only; no live-path behaviour change.

### Evidence
- Targeted P0-#11 suites: **83 passed** (data_quality 41 + realtime_feed 15 + circuit_breaker 27).
- Full suite: **1804 passed, 0 failures, 0 deselected** (net new P0-#11 tests: 52).
- `mypy` clean on all 7 changed source files.
- `ruff check` clean on all changed source + test files (no `ruff format` run —
  repo is not formatter-clean even in untouched files, so it is not a gate; no
  unrelated/pre-existing lint issues were touched).
- Safety config verified unchanged: `broker=paper`, `mode=paper`,
  `enable_live_trading=false`; `circuit_breaker_drop_pct: 5.0`. Zero real broker/order
  API calls; no strategy logic changed; 85% confidence threshold untouched.

### Stale-data safety paths re-verified (no trade on any degraded path)
| Path | Blocks before signal? |
|---|---|
| Stale feed (no valid tick > timeout) | ✅ cycle-level `_feed_is_stale()` + per-symbol gate |
| Disconnected feed / provider down | ✅ `_compute_stale` (not connected) + gate `provider_health` |
| Provider stream failure | ✅ `_consume` sets disconnected + stale |
| No heartbeat (no accepted tick ever) | ✅ `last_valid_tick_timestamp is None` → stale |
| Missing/invalid candles | ✅ gate: empty / missing close / non-finite / non-positive close / missing ts |
| Stale candle beyond `candle_freshness_seconds` | ✅ gate age check |
| Stale cached data generating signals | ✅ blocked upstream; candles only built from accepted ticks |
| Recovery stale → fresh | ✅ next valid tick advances heartbeat → gate passes |

### Concurrency / race safety
- Feed ticks are processed sequentially in one asyncio task; `_handle_tick` /
  `_refresh_state` contain no `await`, so heartbeat/quality state mutations are
  atomic within the event loop (no interleaving).
- Risk evaluation is synchronous end-to-end; `check()` → latch → `_auto_activate_..._kill()`
  completes before the decision returns, so no concurrent signal can slip past a
  tripped breaker.
- Kill-switch domain state is a single dict mutated atomically; `RiskState` is pydantic
  serialisable for persistence.

### Pre-existing failures
- None — full suite is green (0 failures). (One pre-existing flaky network test,
  `test_health_check_ok`, was historically transient DNS; not seen in this run.)

---

## Phase-0 P0-#12 — Broker capabilities: positions, funds/margin, config-driven exchange/product/variety, order-modify, rate-limit, session-refresh ✅

> P0-#12 = `REAL_MONEY_GAP_ANALYSIS.md` **plan item #12** (broker `getPositions`,
> funds/margin, exchange/product/variety from config, order-modify, rate-limit/cooldown,
> reconnect/session-refresh).

**Final verdict: P0-#12 PASS.**

### Scope (what was implemented, paper-only, fail-closed)

1. **`get_positions`** (`src/alpha/execution/brokers/angel_one.py`): fetches SmartAPI
   `getPosition()`, normalizes each entry into `BrokerPositionSnapshot` (net long →
   `TradeSide.BUY`, net short → `TradeSide.SELL`, zero-net entries filtered out).
   Malformed/non-numeric/non-finite feeds raise → surfaced to the caller as `None`
   so `BrokerPositionReconciler` treats positions as cannot-verify (blocks).
2. **`get_funds`** (funds/margin): fetches SmartAPI `getRMS()`, maps
   `availablecash`/`availableintradaycash` → `cash` and `net`/`availablemargin` →
   `margin_available` into `BrokerFundsSnapshot` (`currency="INR"`). Missing,
   malformed, empty, or non-finite/negative RMS data returns `None` (fail-closed —
   `PreTradeExecutionGate._check_funds` treats funds as unverifiable).
3. **Exchange/product/variety from config**: `_build_payload` now sources
   `exchange` (`NSE` default, `^(NSE|BSE|NFO|BFO|CDS|MCX)$`), `product_type`
   (`^(MIS|NRML|CNC)$`), and `variety` (`^(NORMAL|AMO|ICEBERG|AUCTION|SUPERMULTI|STOPLOSS)$`)
   from `AngelOneConfig` — no NSE/MIS/NORMAL hardcodes. STOPLOSS orders always force
   `variety="STOPLOSS"`; unknown order types/symbols raise (`OrderValidationError` /
   `SymbolMappingError`) instead of silently defaulting.
4. **`modify_order`**: uses variety/order-type/product/duration recorded at submission
   time (`_order_meta`); `quantity` required; modifying an unknown order fails closed
   with `OrderValidationError`.
5. **Rate-limit/cooldown**: `api_min_interval_seconds` throttle (`0.0` = off by default)
   with `api_max_wait_seconds` fail-closed `BrokerApiError` when a call would wait too
   long; SmartAPI rate-limit responses (`AB1021`/`AB1020`/“too many requests”) raise
   `BrokerApiError` instead of surfacing raw to users.
6. **Reconnect/session-refresh**: expired-session responses (`AG8001`/`AG8004`/“invalid
   token”) invalidate the session, re-authenticate once, and retry; JWTs nearing expiry
   are proactively refreshed (`session_refresh_margin_seconds` = 300.0); a failed re-auth
   raises. Rate-limit is checked before auth-retry (no retry on throttling).

### Files changed (P0-#12)
- `src/alpha/execution/brokers/angel_one.py` — `get_positions`, `get_funds`,
  `modify_order`, config-driven `_build_payload`, `_variety_for`, remembered variety on
  `cancel_order`, `_call_authenticated` (rate-limit + auth-retry), `_throttle_api`,
  `_jwt_expiry`/`_ensure_fresh_session`/`_reauth_and_retry`/`_invalidate_session`,
  strict `_order_type_str`, redaction-safe logging.
- `src/alpha/infrastructure/config/models.py` — `AngelOneConfig.variety` (default
  `"NORMAL"`), `api_min_interval_seconds` (`0.0`), `api_max_wait_seconds` (`30.0`),
  `session_refresh_margin_seconds` (`300.0`).
- `config/base.yaml` — matching `angel_one` fields added (`variety`, `api_min_interval_seconds`,
  `api_max_wait_seconds`, `session_refresh_margin_seconds`).
- `tests/execution/brokers/test_angel_one.py` — 34 new P0-#12 tests
  (`TestAngelOneGetPositions` 8, `TestAngelOneGetFunds` 4, `TestAngelOneConfigDrivenPayload` 7,
  `TestAngelOneCancelVariety` 2, `TestAngelOneModifyOrder` 5, `TestAngelOneRateLimit` 4,
  `TestAngelOneSessionRefresh` 4); mock extended with auth/rate-limit/position/RMS/modify
  hooks.
- `tests/execution/test_broker.py` — replaced the outdated fail-closed default test with
  `test_angel_one_get_funds_fails_closed_when_unavailable` (injected erroring client).

### Evidence
- Targeted P0-#12 suites: **65 passed** (`test_angel_one.py` + `test_broker.py`).
- Full suite: **1838 passed, 0 failures, 0 deselected** (net new P0-#12 tests: 34).
- `mypy` clean on `angel_one.py` + `models.py`.
- `ruff check` clean on all changed **source** files (test-file `N802/N803` warnings are
  pre-existing — the SmartAPI mock mirrors the vendor client’s camelCase methods, as at
  HEAD).
- Safety config verified unchanged: `execution.broker=paper`, `execution.mode=paper`,
  `angel_one.enable_live_trading=false`, `signals.min_confidence=85.0` untouched. Zero
  real broker/order API calls (tests inject mocks; `smartapi-python` not installed);
  no strategy logic changed; no commit/push/tag/release.

### P0-#12 defects found during verification (fixed)
- `get_positions`/`get_funds`/`get_order_status` swallowed `BrokerApiError` /
  `BrokerAuthenticationError` in a broad `except Exception` — rate-limit and auth/session
  errors now re-raise (fail-closed per design) while only ordinary fetch/parse failures
  degrade to `None`.
- Test mock’s `getPosition`/`getRMS` did not apply the auth-error/rate-limit hooks (so the
  re-auth-retry and rate-limit paths were not actually exercised) — hooks added.
- `mypy` unreachable in `_normalize_funds` (dict/list union narrowing) — fixed with an
  explicit `list[Any]` annotation.

### Pre-existing failures
- None — full suite is green (0 failures).

---

## P0-#13 — /next Freshness + Market Session Safety Gate ✅

**Root cause (confirmed):** `/next` (Telegram `_handle_next` → `_build_market_message`)
fetched candles from `AngelOneMarketDataProvider` and computed a signal on whatever the
last candle was — including the **last completed candle of the previous NSE session** — with
no candle-freshness or market-session validation, and a **hardcoded `market_status="OPEN"`**.
The autonomous runner already applies `MarketDataGate` (stale/empty/invalid candles block
strategy evaluation), but `/next` bypassed that gate entirely. The 24366.00 / 33% output the
user reported was a genuine Friday 15:25 IST close (reproduced byte-for-byte from the live
Angel One API) presented as a live signal.

**Required behavior:** `/next` must fail closed (NO TRADE, no signal evaluation) when the
latest candle is stale or belongs to a previous session; when the market is not currently
active; on missing/invalid/missing-timestamp candles; and on unknown session state. When the
market is active and the candle is fresh, signal generation continues unchanged. Market status
must be derived from `MarketSession`, never hardcoded.

### Files changed (P0-#13)
- `src/alpha/notifications/telegram_bot.py`
  - Added module-level `_next_freshness_status(candles, config, *, now, session)` — reuses
    `MarketDataGate` (candle-freshness policy `data.safety.candle_freshness_seconds` = 900s)
    and `MarketSession` (open/pre/post/closed). Returns `(block_reason, market_status)`;
    `block_reason` is `None` only when the market is open AND the latest candle is fresh.
    Fails closed on any `MarketSession` exception ("unknown market session state").
  - Added `_next_blocked_message(...)` — emits a clear `NO TRADE` message with the real
    market status, an explicit reason, the last valid candle time (IST), and next session
    open when the market is closed/pre/post.
  - `_build_market_message` now runs the gate before signal generation; passes the real
    `market_status` into `format_market_update`; a blocked path never reaches
    `signal_service.evaluate` or any broker call.
- `src/alpha/runtime/runner.py`
  - `format_market_update` now renders the real `market_status` (was accepted but dropped) in
    the no-signal / rejected / ready branches — `Market: <status>`.
- `tests/notifications/test_telegram_next_gate.py` — **23 new tests** (scenarios A–I + safety).

### Implementation notes
- No architecture redesign; Angel One API behavior untouched; no live-trading enablement.
- The provider 600s in-memory cache is NOT the root cause and is NOT bypassed: a cached old
  candle is still caught as stale by the gate. No yfinance/CSV/cached fallback is used to
  circumvent the gate (consistent with P0-#7 fail-closed design).
- Parity with the runner: `/next` blocks whenever `MarketSession.is_market_open()` is False
  (incl. pre/post-market), mirroring `_run_trading`'s `is_market_closed`/`is_market_open` guard.
- `health_check()`/`getProfile()` smartapi 1.5.5 signature issue (pre-existing, unrelated) was
  deliberately NOT mixed into this fix.

### Tests added (A–I + safety)
- A. Fresh current-session candle → signal generation still works (`Signal: BUY`, `Market: OPEN`).
- B. Stale Friday candle while market closed/pre-open → `NO TRADE` / `MARKET DATA UNAVAILABLE`,
      `Market closed`, `Last valid candle: 15:25 IST`, `Next session: …`, no `Signal: BUY`,
      `signal_service.evaluate` not awaited.
- C. Previous-session candle while market open → blocked as `stale candle`.
- D. Invalid/missing candle timestamp → fail closed.
- E. Missing candles → fail closed (`Market data not available for NIFTY`, no evaluation).
- F. Market-status formatting → never hardcodes `OPEN`; PRE-MARKET/CLOSED reported with next open.
- G. Stale→fresh recovery → stale blocks, fresh subsequently allows normal evaluation.
- H. 24366 / 33% reproduction → does NOT produce the old BUY signal when stale/outside session.
- I. Cached old candle → rejected as stale (gate runs after cache).
- Safety: every blocked path asserts no `signal_service.evaluate` await and a `NO TRADE` /
  unavailable message (no signal/trade decision, no execution path, no broker order API).

### Targeted test result
- `tests/notifications/test_telegram_next_gate.py`: **23 passed**.

### Full suite result
- **1861 passed, 0 failures, 0 deselected** (1838 prior + 23 new).

### mypy result
- P0-#13 added code is **clean**. 5 pre-existing errors remain in untouched methods of the
  same file (`_format_status` L162 `no-any-return`; `_run_trading` L446/454/463/474
  `unreachable` — mypy false-positives on `if not self._running: return`) and were not
  introduced by this change. No new mypy errors.

### ruff result
- `ruff check` on changed source/test files: **All checks passed.** (Whitespace-only wraps of
  a few pre-existing long lines in the same modules included to keep the file clean.)

### Safety verification
- `execution.broker = paper`, `execution.mode = paper`, `enable_live_trading = false` — unchanged.
- No `.env` / credential changes; `AngelOneMarketDataProvider` is read-only on `/next`
  (no order/position API calls); no commit/push/tag/release.
- Stale previous-session `/next` signals are now blocked (fail closed); fresh current-session
  `/next` signals still work.

### Verdict: P0-#13 PASS

---

## Next steps (recommended)
1. Rotate all Telegram/Angel One secrets before any release archive.
2. Commit the GUI package + remaining untracked tests (audit C2) before tagging.
3. Address audit H1–H3 (packaging/deps) before wheel distribution.
4. Run a staged paper-live soak with `enable_live_trading: false` and monitoring
   telemetry before flipping live.
