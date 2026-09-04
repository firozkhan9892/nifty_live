# Phase 5 — Advanced Risk & Capital Management Architecture

**Status:** Design only. No code is changed by this document.
**Scope:** Read-only audit of the current risk stack, plus a concrete design for Phase 5: risk-per-trade, dynamic position sizing, volatility-aware risk, portfolio exposure limits, drawdown-aware risk reduction, consecutive-loss protection, strategy risk budgets, and evidence-driven risk.
**Hard constraints:**
- Paper mode only. `angel_one.enable_live_trading` stays `false`; the runtime stays in `paper` / `development` mode.
- No broker/API calls, no production credentials, no automatic live adaptation, no self-modifying strategy, no automatic model retraining.
- Reuse the existing abstractions. No second risk engine, no second portfolio system, no second position model, no second database, no duplicate risk rules.
- No production thresholds are invented in this document. Every threshold is a **configurable policy boundary**; defaults are inherited from the existing `RiskConfig` or explicitly marked `TBD` pending backtest tuning.
- Deliverable: this document only. Implementation is a later phase.

---

## 1. Current Risk Architecture

### 1.1 Signal → Risk → Execution pipeline (as built)

```
Strategy/Strategies
   │  SignalEvent(strategy_id, instrument, action, confidence[0,1], quantity, metadata{...})
   ▼
SignalService  (src/alpha/intelligence/signals/service.py)
   │  confidence gate, dedup, scoring
   ▼
RiskEngine.evaluate(signal)            src/alpha/risk/engine.py:92
   │  iterates RiskRule list, each rule.check(signal, portfolio) -> RiskVerdict
   │  aggregates rejections + min(approved_quantity)
   ▼
RiskDecisionEvent(decision APPROVED|REJECTED|MODIFIED, approved_quantity, reason, risk_snapshot)
   ▼
ExecutionService.execute(decision)     src/alpha/execution/service.py:83
   │  builds Order (MARKET, approved_quantity), submits via BrokerAdapter
   ▼
ExecutionEvent  →  PortfolioService.process_trade(trade)   src/alpha/portfolio/service.py:61
   ▼
PositionEvent  →  evidence journal  →  EvidenceEngine.compute -> EvidenceReport
```

### 1.2 Components audited

| Component | File | Key facts |
|---|---|---|
| RiskEngine | `src/alpha/risk/engine.py:35` | Holds `PortfolioService`, `AlphaConfig`, `EventBus`, `AuditLogger`, `rules`. `evaluate()` returns `RiskDecisionEvent`. `record_trade_result(pnl)` feeds daily-loss + cooldown rules. Kill-switch activate/deactivate publishes `KillSwitchEvent`. |
| RiskRule ABC | `src/alpha/risk/rules.py:32` | `check(signal: SignalEvent, portfolio: Portfolio) -> RiskVerdict`. |
| RiskVerdict | `src/alpha/risk/rules.py:13` | `rule_name`, `approved`, `reason`, `approved_quantity`, `metadata`; `pass_()` / `fail()` factories. |
| Default rules | `src/alpha/risk/engine.py:64` | `KillSwitchRule`, `MaxPositionSizeRule`, `MaxOpenPositionsRule`, `MaxExposureRule`, `MaxDailyLossRule`, `MaxDrawdownRule`, `PerTradeRiskRule`, `CooldownRule`. |
| PortfolioService | `src/alpha/portfolio/service.py:26` | `process_trade`, `mark_to_market`, `snapshot`, publishes `PositionEvent`. |
| Portfolio | `src/alpha/portfolio/models.py:133` | `initial_capital`, `cash`, `positions`, `strategy_positions`; `total_exposure`, `total_value`, `total_realized_pnl`, `total_unrealized_pnl`, `exposure_pct`, `return_pct`, `get_strategy_positions`, `get_instrument_position`. |
| Position / Trade | `src/alpha/portfolio/models.py:39 / :23` | Long/short lifecycle, partial close, realized PnL, `strategy_id` on both. `Trade.turnover`. |
| Sizing helpers | `src/alpha/portfolio/sizing.py` | `fixed_quantity`, `fixed_capital`, `percent_risk_sizing`, `atr_based_sizing`, `lot_aware_quantity`. **Present but not wired into any caller.** |
| ExecutionService | `src/alpha/execution/service.py:52` | Retries, slippage report, audit, `ExecutionEvent`. Builds order instrument/strategy from `decision.risk_snapshot` keys (`service.py:162-163`). |
| PaperBrokerAdapter | `src/alpha/execution/paper_broker.py:14` | Market/Limit fills, slippage, rejection, health toggles. |
| RiskConfig | `src/alpha/infrastructure/config/models.py:38` | `max_daily_loss_pct`, `max_position_size_lots`, `max_portfolio_exposure_pct`, `max_drawdown_pct`, `per_trade_risk_pct`, `consecutive_loss_reduction`, `max_open_positions`, `cooldown_minutes`, `kill_switch_enabled`, `circuit_breaker_drop_pct`, `sizing`. |
| PositionSizingConfig | `src/alpha/infrastructure/config/models.py:27` | `method` (`fixed_quantity|fixed_capital|percent_risk|atr_based`), `default_quantity`, `default_capital`, `risk_per_trade_pct`, `atr_multiplier`, `lot_size`. **Defined but never consumed.** |
| SignalQualityConfig | `src/alpha/infrastructure/config/models.py:160` | `sl_atr_multiplier` (1.5), `target_rr_ratio` (2.0), `target2_rr_ratio` (3.5). Used by runner for SL/Target display and exit monitoring only. |
| Evidence | `src/alpha/evidence/` | `SignalRecord` lifecycle, `EvidenceEngine.compute -> EvidenceReport` (win rate, PF, expectancy, drawdown, calibration buckets, rejections, attribution). `EvidenceConfig.journal_dir`, `calibration_buckets`. |
| Wired consumers | `src/alpha/runtime/runner.py:833`, `src/alpha/backtest/engine.py:165,341,434`, `src/alpha/cli/bootstrap.py:294` | RiskEngine.evaluate called from runner and backtest; trade results recorded to risk rules after closes. |

### 1.3 What actually happens today (verified behavior)

1. **Strategies always emit `quantity=1`** (see `src/alpha/intelligence/signals/strategies/*.py`, e.g. `breakout.py:105`). The risk engine never receives a strategy-proposed size other than 1 lot.
2. Risk rules can only **reject** or **trim** (`approved_quantity`). There is no stage that *computes* a positive size.
3. `PositionSizingConfig` and `portfolio/sizing.py` are **dead configuration** — nothing in `src/` imports the sizing functions.
4. `RiskConfig.consecutive_loss_reduction` and `RiskConfig.circuit_breaker_drop_pct` are **defined but unused** by any rule.
5. `MaxPositionSizeRule` caps to `config.max_position_size_lots` (100); `PerTradeRiskRule` caps to risk budget when `stop_loss`/`current_price` exist in `signal.metadata`; both pass the signal otherwise.
6. `MaxDrawdownRule` keeps its own in-memory `_peak_value`; `Portfolio.peak_value()` (`models.py:213`) computes a different quantity (max single-position market value) and is **not** used for drawdown.
7. `RiskDecisionEvent.risk_snapshot` is an untyped `dict`; `ExecutionService` reaches into `risk_snapshot["instrument"]` / `["strategy_id"]`, which the runner patches in at `runner.py:845-846`. The contract is fragile.
8. Daily-loss and cooldown rules receive realized PnL only through explicit `record_trade_result` calls from the runner and backtest engine.
9. All rule state (daily PnL, drawdown peak, cooldown timer, kill switch) is **in-memory** and resets on process restart.

---

## 2. Current Limitations

| # | Limitation | Evidence |
|---|---|---|
| L1 | No dynamic position sizing. Quantity is always 1 lot; nothing computes size from capital/risk budget/volatility. | strategies emit `quantity=1`; sizing helpers unused. |
| L2 | Sizing configuration is dead code. `RiskConfig.sizing` and `PositionSizingConfig` exist but no caller uses them. | grep shows only definitions. |
| L3 | No volatility-aware risk. ATR is computed (`runner.py:140`) for display and `atr_based_sizing` exists, but nothing uses volatility for sizing or rule thresholds. | `atr_based_sizing` unreferenced in `src/`. |
| L4 | No consecutive-loss protection rule, despite `consecutive_loss_reduction` config existing. | `consecutive_loss_reduction` unused. |
| L5 | No per-strategy risk budgets. `Portfolio.strategy_positions` tracks strategy → positions, but no rule enforces per-strategy limits. | `MaxExposureRule` is portfolio-wide only. |
| L6 | Exposure limits are portfolio-wide only. No symbol, sector/correlation, or direction (long/short) granularity. | `MaxExposureRule` uses `portfolio.total_exposure` only. |
| L7 | Drawdown handling is binary (reject all once breached). No tiered de-risking (normal → reduced → cooldown → hard stop). | `MaxDrawdownRule` returns pass/fail only. |
| L8 | Rule state is not persistent. Daily PnL, drawdown peak, cooldown, kill switch all reset on restart. | In-memory attributes in rule instances. |
| L9 | Two different drawdown calculations exist and disagree. | `MaxDrawdownRule._peak_value` vs `Portfolio.peak_value()`. |
| L10 | Per-trade risk silently passes when `stop_loss`/`current_price` are missing from `signal.metadata`. | `rules.py:154-155`. |
| L11 | Risk snapshot / execution hand-off is untyped and patched after the fact. | `runner.py:845-846`; `service.py:162-163`. |
| L12 | No evidence feedback. Risk behavior is static regardless of a strategy's realized win rate, PF, expectancy, or calibration. | No link from `EvidenceEngine` to risk rules. |
| L13 | Cooldown is a flat time window after any loss; no severity (drawdown-aware) variation. | `CooldownRule`. |
| L14 | Exit levels (SL/T1/T2) are computed in the runner outside the risk decision; the risk engine never validates them. | `runner.py:892`. |
| L15 | No capital/margin sanity check before ordering beyond integer counts. | `OrderRequest.validate_request` checks presence only. |

---

## 3. Proposed Phase 5 Architecture

### 3.1 Design principle

Keep the single `RiskEngine` and the single `RiskRule`/`RiskVerdict` contract. Phase 5 turns the engine from a **flat list of veto rules** into a **staged pipeline of check + sizing stages**, where every stage still returns a `RiskVerdict` and the engine still aggregates to one `RiskDecisionEvent`. No second engine, no second portfolio, no duplicate rules.

### 3.2 Target pipeline

```
SignalEvent
  │
  ▼
┌──────────────────────────────────────────────────────────────────────┐
│ RiskEngine.evaluate(signal)  (existing entry point, extended)        │
│                                                                    │
│  STAGE 0  Circuit breakers (kill switch, circuit breaker drop)     │
│  STAGE 1  Signal acceptance   MaxPositionSize, MaxOpenPositions    │
│  STAGE 2  Position sizing      compute target quantity from        │
│                                policy (risk budget + stop/ATR +    │
│                                lot size) → REPLACES strategy size  │
│  STAGE 3  Portfolio constraints  exposure total / symbol /         │
│                                strategy / direction (+correlated)  │
│  STAGE 4  Portfolio state      daily loss, drawdown tier,          │
│                                consecutive losses, cooldown        │
│  STAGE 5  Evidence-aware check optional, read-only advisory        │
│                                                                    │
│  Every stage → RiskVerdict; engine computes approved_quantity      │
└──────────────────────────────────────────────────────────────────────┘
  │
  ▼
RiskDecisionEvent (typed risk_snapshot; no runner patching)
  │
  ▼
ExecutionService  (unchanged contract; reads typed snapshot)
```

- Stages 0,1,3,4 are **hard veto/trim** (existing semantics, new rules).
- Stage 2 is a **sizing** stage: it produces a positive `approved_quantity` based on policy. It is where `portfolio/sizing.py` finally becomes wired.
- Stage 5 is **advisory-only**: it may further reduce `approved_quantity` or attach metadata, never increases it, and never auto-tunes policy.

### 3.3 New vs reused components

| Concern | Reuse | New (design only) |
|---|---|---|
| Engine, event contract | `RiskEngine`, `RiskDecisionEvent` | staged evaluation inside `evaluate()` |
| Rule contract | `RiskRule`, `RiskVerdict` | new rule classes implementing the same interface |
| Position/portfolio state | `Portfolio`, `Position`, `Trade`, `PortfolioService` | none (extend `Portfolio` semantics only if needed) |
| Sizing math | `portfolio/sizing.py` (`percent_risk_sizing`, `atr_based_sizing`, `lot_aware_quantity`, …) | a `PositionSizer` orchestrator that calls them |
| Config | `RiskConfig`, `PositionSizingConfig` | new fields/sub-sections (Section 5) |
| Evidence | `EvidenceEngine`, `EvidenceJournal`, `EvidenceReport` | `RiskEvidenceProvider` read-only facade |
| Persistence | evidence journal directory + existing storage patterns | `RiskStateStore` for rule state |
| Execution | `ExecutionService`, `PaperBrokerAdapter` | typed `risk_snapshot` model |

### 3.4 Explicitly out of scope (no auto-adaptation)

- Automatic policy changes from evidence.
- Automatic model retraining or strategy mutation.
- Live order placement of any kind.
- Any new database; rule state uses the existing storage conventions (journal JSONL / metadata db).

---

## 4. Data Flow

### 4.1 Current flow (baseline, unchanged)

See Section 1.1.

### 4.2 Proposed flow with Phase 5 additions

```
1. Strategy emits SignalEvent(quantity=1, metadata{stop_loss?, current_price?, atr?, ...})
2. RiskEngine.evaluate(signal):
   a. Load RiskState (persisted) + portfolio snapshot
   b. STAGE 0: KillSwitch / circuit breaker  ──► hard REJECT if active
   c. STAGE 1: acceptance rules ──► possible REJECT or trim
   d. STAGE 2: PositionSizer:
        target_qty = f(method, risk_per_trade_pct, capital, price, stop/atr,
                       lot_size, max_position_size_lots)
        approved_quantity = min(signal.quantity if 0 → computed, target_qty, stage-1 trims)
   e. STAGE 3: exposure rules (total/symbol/strategy/direction) ──► trim/reject
   f. STAGE 4: daily-loss, drawdown tier, consecutive-loss, cooldown ──► trim/reject
   g. STAGE 5: RiskEvidenceProvider read-only advisory trim
   h. Build typed RiskDecisionSnapshot; publish RiskDecisionEvent; audit
3. ExecutionService reads typed snapshot (instrument, strategy_id, approved_quantity)
4. ExecutionEvent → PortfolioService.process_trade → PositionEvent
5. Position close → record_trade_result(pnl) → RiskState update (daily pnl,
   drawdown peak, consecutive loss streak, cooldown timer) AND evidence journal exit
6. EvidenceEngine.compute → EvidenceReport → RiskEvidenceProvider (advisory)
```

### 4.3 Data owned by each stage

- **Stage 0:** kill switch flag, circuit-breaker drop trigger (from live market drop, paper only).
- **Stage 1:** signal fields + `Portfolio.active_positions` count + per-instrument position.
- **Stage 2:** `PositionSizingConfig`, current price, stop-loss or ATR, `Portfolio.initial_capital`, lot size.
- **Stage 3:** `Portfolio.total_exposure` + per-symbol and per-strategy aggregates + proposed trade notional.
- **Stage 4:** `RiskState` (daily realized PnL, peak equity, drawdown pct, consecutive losses, cooldown until).
- **Stage 5:** `EvidenceReport` per strategy (win rate, PF, expectancy, drawdown, calibration).

---

## 5. Configuration Design

All thresholds are **policy boundaries**. Existing fields keep their meaning and defaults. New fields default conservatively and are explicitly non-adaptive.

### 5.1 Extend `RiskConfig` (`src/alpha/infrastructure/config/models.py:38`)

| Field | Type | Default | Meaning |
|---|---|---|---|
| `enabled` | bool | `True` | Master switch for Phase 5 stages (sizing + new rules). When `False`, engine behaves exactly as today. |
| `risk_free_capital_floor_pct` | float | `TBD` | If equity falls below this % of initial capital, force tier=HARD_STOP. |
| `exposure_max_per_symbol_pct` | float | `TBD` | Max notional per instrument as % of equity. |
| `exposure_max_per_strategy_pct` | float | `TBD` | Max notional per strategy as % of equity (strategy risk budget). |
| `exposure_max_long_pct` | float | `TBD` | Max total long exposure % of equity. |
| `exposure_max_short_pct` | float | `TBD` | Max total short exposure % of equity. |
| `correlation_group_limits` | list[dict] | `[]` | Symbol groups treated as correlated; per-group notional cap. (Policy only; no correlation math in scope.) |
| `drawdown_tiers` | list[dict] | see below | Ordered tiers `{min_drawdown_pct, max_drawdown_pct, sizing_factor, block_new_entries}`. |
| `consecutive_loss_*` | — | reuse | Keep `consecutive_loss_reduction` (int); add `consecutive_loss_cooldown_minutes` (int) for streak-triggered cooldown. |
| `evidence` | `RiskEvidencePolicyConfig` | see below | Advisory evidence thresholds (win-rate/PF bands). All advisory; no auto-change. |

Default `drawdown_tiers` (all values policy; validated 0 ≤ min < max ≤ 100):

```
normal   : 0–drawdown1            sizing_factor=1.0  block=False
reduced  : drawdown1–drawdown2    sizing_factor=0.5  block=False
cooldown : drawdown2–drawdown3    sizing_factor=0.0  block=True   (entries paused)
hard_stop: drawdown3–100          sizing_factor=0.0  block=True   (kill-switch level)
```

`drawdown1/2/3` are new `RiskConfig` floats, default `TBD`, validated `0 < d1 < d2 < d3 < 100`.

### 5.2 Extend `PositionSizingConfig` (`models.py:27`)

| Field | Type | Default | Meaning |
|---|---|---|---|
| `method` | str | `percent_risk` | `fixed_quantity | fixed_capital | percent_risk | atr_based` (already validated). |
| `risk_per_trade_pct` | float | `1.0` | Used by `percent_risk` / `atr_based`. |
| `atr_multiplier` | float | `2.0` | Used by `atr_based` and for stop distance fallback. |
| `lot_size` | int | `1` | Rounding unit (derivatives). |
| `max_quantity` | int | `TBD` | Sizing ceiling (also enforced by Stage-1 `MaxPositionSizeRule`). |
| `use_evidence_reduction` | bool | `False` | When `True`, Stage 5 may reduce size for strategies below evidence bands. Advisory only. |

### 5.3 New `RiskEvidencePolicyConfig` (under `RiskConfig.evidence`)

| Field | Type | Default | Meaning |
|---|---|---|---|
| `enabled` | bool | `False` | Master switch for advisory evidence stage. |
| `min_closed_trades` | int | `TBD` | Minimum closed trades before advisory applies. |
| `min_win_rate_pct` | float | `TBD` | Below → size factor `0.5`. |
| `min_profit_factor` | float | `TBD` | Below → size factor `0.5`. |
| `max_drawdown_pct` | float | `TBD` | Above → block new entries for that strategy. |
| `reduction_factor` | float | `0.5` | Multiplier applied when a band is breached. |

**Rule:** Stage 5 can only reduce or block; it never increases size and never mutates policy.

### 5.4 Config validation additions

- Tier monotonicity and range checks (pydantic validators).
- `exposure_max_*_pct` must satisfy `≤ 100` and be consistent with `max_portfolio_exposure_pct`.
- Sizing `method` already regex-validated; add cross-check: `percent_risk` requires `risk_per_trade_pct > 0`; `atr_based` requires `atr_multiplier > 0`.

---

## 6. Risk Rule Hierarchy

Reuse `RiskRule` (`rules.py:32`) and `RiskVerdict`. New rules subclass the same ABC so the engine's aggregation logic (`engine.py:108-139`) is unchanged.

### 6.1 Stage map

| Stage | Existing rule (reused) | New rule (Phase 5) |
|---|---|---|
| 0 | `KillSwitchRule` | `CircuitBreakerDropRule` (paper-triggered from price drop) |
| 1 | `MaxPositionSizeRule`, `MaxOpenPositionsRule` | `StopLossPresentRule` (rejects when sizing method requires stop and it is missing) |
| 2 | — | `DynamicSizingRule` (wraps `PositionSizer`) |
| 3 | `MaxExposureRule` (extended) | `SymbolExposureRule`, `StrategyBudgetRule`, `DirectionExposureRule`, `CorrelationGroupRule` |
| 4 | `MaxDailyLossRule`, `MaxDrawdownRule`, `CooldownRule` | `DrawdownTierRule`, `ConsecutiveLossRule` |
| 5 | — | `EvidenceAdvisoryRule` |

### 6.2 Ordering guarantees

Rules run in the order above. Each stage's `approved_quantity` is carried forward; the engine's existing `min(approved_quantity, verdict.approved_quantity)` reduction (`engine.py:127-128`) gives the correct nested semantics. Rejections from any hard stage produce `REJECTED`; a trim anywhere produces `MODIFIED` (existing behavior, `engine.py:130-136`).

### 6.3 Rule semantics preserved

- Approval: `RiskVerdict.pass_(rule_name)`.
- Hard block: `RiskVerdict.fail(rule_name, reason)`.
- Trim: `RiskVerdict.fail(rule_name, reason, approved_quantity=n)` (existing `MaxPositionSizeRule` / `PerTradeRiskRule` pattern).
- Advisory reduction (Stage 5) uses `approved_quantity` trim + `metadata={"advisory": true, "band": "win_rate"}` so the audit trail distinguishes advisory from hard decisions.

---

## 7. Position-Sizing Design

### 7.1 Goal

Make Stage 2 the single authority for the trade quantity. Today the strategy proposes `quantity=1`; after Phase 5 the sizing stage computes the quantity from policy and risk inputs, and the strategy quantity becomes the **initial hint** only (used only when `method=fixed_quantity`).

### 7.2 `PositionSizer` (new, thin orchestrator)

```
PositionSizer
  inputs: PositionSizingConfig, price, stop_loss | atr, capital=Portfolio.initial_capital,
          signal_quantity, evidence_factor (from Stage 5, default 1.0)
  output: target_quantity (int, lot-rounded)
```

- `fixed_quantity` → `max(1, config.default_quantity)` then `lot_aware_quantity`.
- `fixed_capital` → `fixed_capital(capital, price, lot_size, max_quantity)`.
- `percent_risk` → `percent_risk_sizing(capital, price, stop_loss, risk_pct, lot_size, max_quantity)`; **requires** a stop price (reject via `StopLossPresentRule` when missing).
- `atr_based` → `atr_based_sizing(capital, atr, risk_pct, atr_multiplier, lot_size, max_quantity)`; requires ATR in `signal.metadata` or computed from candle data before evaluation.
- Always apply `max_quantity` (sizing ceiling) and `max_position_size_lots`.

All math reuses `portfolio/sizing.py` — **no duplicate formulas**. The sizer only selects + calls them.

### 7.3 Where stop/ATR come from

- Preferred: `signal.metadata["stop_loss"]`, `["current_price"]`, `["atr"]` (strategies/runner already compute ATR at `runner.py:140-145` and SL/Target at `runner.py:216`).
- The runner should attach `stop_loss`/`atr` into `signal.metadata` before `evaluate()` (a wiring change, not a new risk abstraction). This also fixes L10 and L14: the risk decision then sees the same SL the exits use.

### 7.4 Evidence factor

Stage 5 returns `evidence_factor ∈ (0,1]`; `approved_quantity = floor(target_quantity × evidence_factor)` then lot-rounded. Default `1.0` when evidence disabled.

---

## 8. Portfolio Exposure Design

### 8.1 Dimensions

| Dimension | Metric | Rule | Source |
|---|---|---|---|
| Total | `total_exposure / equity` | `MaxExposureRule` (existing) | `Portfolio.total_exposure` |
| Symbol | per-instrument notional / equity | `SymbolExposureRule` (new) | `Portfolio.active_positions` grouped by `instrument` |
| Strategy | per-strategy notional / equity | `StrategyBudgetRule` (new) | `Portfolio.strategy_positions` + `get_strategy_positions` |
| Direction | sum long vs sum short notional / equity | `DirectionExposureRule` (new) | `Position.side` |
| Correlated group | group notional / equity | `CorrelationGroupRule` (new) | config `correlation_group_limits` |

### 8.2 Calculation detail

- Notional per open position = `position.market_value` (`models.py:66`).
- Proposed addition to symbol: `signal.quantity × current_price` (same convention as `MaxExposureRule`, `rules.py:84`).
- Strategy notional = sum of `market_value` over `portfolio.get_strategy_positions(strategy_id)`; proposed addition uses `signal.strategy_id`.
- Equity base for percentage limits = `max(Portfolio.initial_capital, Portfolio.total_value)` (avoids denominator blowup on losses) — **policy choice, documented, configurable** via `equity_measure: initial|current` on `RiskConfig`.

### 8.3 Interaction with existing `MaxExposureRule`

`MaxExposureRule` stays as the portfolio-wide ceiling. The new per-dimension rules are stricter (their caps ≤ the total cap). No rule may *raise* exposure; all are trims or rejects, preserving the invariant that approved notional is monotonically reduced across the pipeline.

---

## 9. Drawdown Design

### 9.1 Single source of truth for drawdown

Phase 5 introduces a `RiskState` record (persisted) that owns:

```
peak_equity          (max of total_value observed; initialized to initial_capital)
current_equity       Portfolio.total_value (cash + open market value)
drawdown_pct         (peak_equity - current_equity) / peak_equity * 100
```

This replaces the per-process `MaxDrawdownRule._peak_value` (L8/L9). `Portfolio.peak_value()` (`models.py:213`) is deprecated for risk purposes; its semantics (max single-position market value) are not drawdown and should not be used by rules.

### 9.2 Tiered de-risking (replaces binary drawdown)

`DrawdownTierRule` maps `drawdown_pct` onto `drawdown_tiers`:

| Tier | Behavior |
|---|---|
| normal | no change |
| reduced | `sizing_factor=0.5` applied in Stage 2 (size halved) |
| cooldown | block new entries; keep managing open positions |
| hard_stop | block new entries + auto-pause all strategies + publish `KillSwitchEvent` (existing mechanism, `engine.py:178`) |

- `MaxDrawdownRule` remains as the **hard** cap (last line of defense at `max_drawdown_pct`), unchanged.
- Tiers are evaluated at Stage 4, before sizing trim is finalized, so `reduced`/`cooldown` factor flows into `approved_quantity`.

### 9.3 Consecutive-loss protection (L4)

`ConsecutiveLossRule` (new) tracks a loss streak in `RiskState`:

- Increment on `record_trade_result(pnl<0)`, reset on `pnl≥0` (reuse the existing `record_trade_result` call sites, `runner.py:875/1254`, `backtest/engine.py:341/434`).
- When streak ≥ `consecutive_loss_reduction` (existing config), reduce size via `sizing_factor` and/or trigger `cooldown_minutes` via the existing `CooldownRule` timer.
- Reuses `CooldownRule.record_loss` — no new cooldown implementation (no duplicate rules).

### 9.4 Persistence of rule state (L8)

`RiskStateStore` (new) writes `RiskState` as JSONL alongside the evidence journal (`EvidenceConfig.journal_dir`), keyed by date, using the existing storage utilities. On startup, `RiskEngine` loads today's state; daily-loss and drawdown peak carry over within a day and reset by the same daily logic the rules already use (`rules.py:107-109`). Kill-switch state is also persisted so a restart does not silently resume trading.

---

## 10. Strategy Risk-Budget Design

### 10.1 Concept

Each strategy gets a risk budget expressed as:

1. **Capital budget** — `exposure_max_per_strategy_pct` (% of equity) enforced by `StrategyBudgetRule`.
2. **Optional loss budget** — per-strategy daily loss cap (`strategy_daily_loss_pct`, default `TBD`, `≤ risk.max_daily_loss_pct`) tracked in `RiskState` by `strategy_id`.
3. **Signal cap** — optional max signals per day per strategy (`strategy_max_signals_per_day`, default `TBD`).

### 10.2 Placement

The strategy already flows end-to-end: `SignalEvent.strategy_id` → `Position.strategy_id` → `Trade.strategy_id` → `RiskDecisionEvent` → audit. `Portfolio.strategy_positions` and `get_strategy_positions` (`models.py:203-205`) already aggregate by strategy. The new rules read these existing maps — **no new position-tracking model**.

### 10.3 Enforcement

- `StrategyBudgetRule` (Stage 3): reject/trim when `(strategy open notional + proposed) > equity × cap`.
- Daily loss budget and signal cap tracked in `RiskState.strategies[strategy_id]`, fed by the same `record_trade_result` path (which already receives `strategy_id` context via the audit trail; wiring to include strategy_id is a Phase-5 change).

### 10.4 Defaults & safety

Per-strategy caps default to conservative `TBD` values validated ≤ the portfolio-wide equivalents. A strategy with no entry in the budget table inherits the portfolio-wide cap — never an unlimited state.

---

## 11. Evidence Integration

### 11.1 Safe interface (read-only, advisory only)

```
RiskEvidenceProvider
  load(records or journal) -> EvidenceReport      (delegates to EvidenceEngine.compute)
  strategy_metrics(strategy_id) -> {win_rate, profit_factor, expectancy,
                                    drawdown, calibration bucket, closed_trades}
```

- Consumes the Phase 4 journal via `EvidenceEngine` (`src/alpha/evidence/engine.py:44`).
- No setter methods. No way to mutate policy, models, or the journal from the risk path.
- `EvidenceAdvisoryRule` (Stage 5) reads `strategy_metrics` and, only when `use_evidence_reduction`/`evidence.enabled` are on, trims `approved_quantity` with `metadata={"advisory": true, ...}`.

### 11.2 Which Phase 4 surfaces are used

| Phase 4 surface | Phase 5 use |
|---|---|
| `EvidenceReport.win_rate`, `.profit_factor`, `.expectancy` | Strategy budget advisory bands |
| `EvidenceReport.calibration` buckets | Confidence-quality advisory (optional) |
| `AttributionStats` (`strategy_id`, signals/closed/PF/PnL) | Per-strategy context for `StrategyBudgetRule` review |
| `RejectionAnalytics` (risk_rejected counts) | Monitoring, not decision logic |
| `SignalRecord.market_regime` | Optional regime-conditional sizing (design only; no default thresholds) |

### 11.3 Data flow (no auto-adaptation)

```
EvidenceJournal ──► EvidenceEngine.compute ──► EvidenceReport
                                                   │
                     RiskEvidenceProvider ◄────────┘  (read-only)
                     │
                     ▼
              EvidenceAdvisoryRule (Stage 5)  → trim RiskVerdict(metadata.advisory=true)
                     │
                     ▼
              RiskDecisionEvent → audit (advisory flag visible) → optional Telegram/CLI report
```

The **only** feedback loop is human-driven: the evidence CLI report is reviewed; a human changes config policy; behavior changes on next cycle. No runtime code changes thresholds.

---

## 12. Failure Modes

| # | Failure | Detection | Behavior |
|---|---|---|---|
| F1 | Sizing input missing (no stop/ATR/price) | `StopLossPresentRule` / sizer validation | Reject with explicit reason (`zero_quantity`-style), never size blindly |
| F2 | Sizing math yields 0 | `percent_risk_sizing` returns 0 | Reject (no zero-size "approval") |
| F3 | Lot rounding inflates risk above budget | Post-sizing check | Trim to largest lot ≤ budget (`lot_aware_quantity`) |
| F4 | Stale risk snapshot (backtest vs live) | snapshot timestamp | Reject if stale; document policy |
| F5 | RiskState corrupt / missing | JSONL parse failure | Fail closed: treat as HARD_STOP for the cycle, log + alert |
| F6 | Evidence journal empty | `EvidenceReport` zero records | Advisory stage no-ops (never uses zero-sample stats) |
| F7 | Rule raises | existing try/except (`engine.py:117-124`) | Log, continue (existing behavior preserved) |
| F8 | Restart during cooldown / kill switch | persisted RiskState load | Re-enter cooldown / keep kill switch active (no silent resume) |
| F9 | Configuration invalid (tiers, caps) | pydantic validators at load | Refuse to start risk engine (fail closed) |
| F10 | Drawdown tier + hard rule disagree | tier vs `MaxDrawdownRule` | Hard rule wins (stricter of the two) |

---

## 13. Safety Mechanisms

1. **Fail closed:** any Phase 5 rule error or missing input → reject or HARD_STOP, never a silent pass.
2. **Monotonicity invariant:** approved quantity only decreases across stages; no rule raises exposure or size.
3. **Advisory-only evidence:** Stage 5 can never increase size, never skip hard rules, never mutate policy.
4. **Kill switch unchanged:** `activate_kill_switch`/`deactivate_kill_switch` API and `KillSwitchEvent` publish are untouched; new hard-stop tiers reuse them.
5. **Paper gating:** live execution requires `enable_live_trading=true` (`bootstrap.py` + `runner.py:655`); Phase 5 code paths are covered by tests in paper mode only.
6. **Config fail-closed:** new validators reject contradictory policies (e.g. `drawdown_tiers` non-monotonic, strategy cap > total cap).
7. **Audit trail:** every decision (hard or advisory) recorded via `AuditLogger` with `advisory` flag; rejections feed `RejectionAnalytics`.
8. **No self-modification:** Phase 5 adds no mechanism that writes back to config or retrains models at runtime.

---

## 14. Test Strategy

### 14.1 Baseline (reuse existing)

- `tests/risk/test_rules.py` (37 tests), `tests/risk/test_engine.py` (25 tests), `tests/risk/test_exceptions.py`.
- `tests/portfolio/test_sizing.py`, `test_service.py`, `test_models.py`, `test_exceptions.py`.
- `tests/execution/test_service.py`, `test_paper_broker.py`, `tests/execution/brokers/`.
- Full suite currently 1373 tests passing; Phase 5 keeps them green (no behavior change when `risk.enabled=false`).

### 14.2 New tests (design targets)

| Area | Cases |
|---|---|
| PositionSizer | each method selects right helper; lot rounding; zero → reject; max_quantity floor/ceil; evidence factor |
| SizingRule | missing stop rejected; atr fallback; result used as approved_quantity |
| Exposure rules | symbol/strategy/direction/correlated-group caps; trim vs reject; combined with `MaxExposureRule` |
| DrawdownTierRule | tier boundaries; factor flow into Stage 2; cooldown blocks; hard_stop publishes `KillSwitchEvent` |
| ConsecutiveLossRule | streak counting; reset on win; reduction applied; reuses CooldownRule |
| StrategyBudgetRule | cap enforcement; unknown strategy inherits portfolio cap; daily-loss budget |
| RiskStateStore | round-trip persistence; daily reset; corrupt file → fail closed |
| EvidenceAdvisoryRule | disabled no-op; below band trims with advisory flag; zero-sample no-op; never increases |
| Config validation | tier monotonicity; cap consistency; sizing method cross-checks |
| Regression | `risk.enabled=false` produces byte-identical decisions to today's engine |

### 14.3 Verification

- Unit tests as above; integration test exercising the full pipeline in paper mode (signal → risk → paper fill → portfolio → journal).
- Backtest harness (`src/alpha/backtest/engine.py`) re-run to confirm drawdown/daily-loss accounting still matches after moving state to `RiskState`.
- Evidence journal remains intact (append-only); no schema change required for Phase 5 (advisory metadata is stored in `SignalRecord.details`).

---

## 15. Migration Strategy

Phase 5 ships as an **opt-in, backward-compatible** layer:

1. `RiskConfig.enabled` defaults `True` but the new stages are individually gated:
   - `sizing.enabled` (Stage 2),
   - `exposure.*` fields only active when > 0 (Stage 3),
   - `drawdown_tiers` only active when present (Stage 4),
   - `evidence.enabled` defaults `False` (Stage 5).
2. Default behavior parity: with sizing `fixed_quantity` at the current strategy quantity (1 lot) and no new caps, `approved_quantity` equals today's values. Verified by the parity test in §14.2.
3. Feature-flag rollout order: (a) RiskState persistence (no behavior change), (b) sizing stages, (c) exposure dimensions, (d) drawdown tiers + consecutive loss, (e) evidence advisory.
4. No data migration: evidence journal schema unchanged; `RiskState` is new and self-describing.
5. Documentation updates: `docs/RISK.md` (rule table, sizing, drawdown tiers), `docs/CONFIGURATION.md` (new fields), `docs/EVIDENCE_JOURNAL.md` (advisory integration).

---

## 16. Implementation Order

Each step is independently testable and keeps the suite green.

1. **RiskState + RiskStateStore** — persisted daily PnL, peak equity, drawdown pct, loss streak, cooldown, kill-switch flag; wire into `record_trade_result`. (Unblocks L8/L9.)
2. **Typed risk snapshot** — replace `risk_snapshot: dict` hand-off with a validated model; remove runner patching (`runner.py:845-846`). (Unblocks L11.)
3. **PositionSizer + DynamicSizingRule (Stage 2)** — wire `portfolio/sizing.py`; `StopLossPresentRule`. (Unblocks L1/L2/L3/L10.)
4. **Exposure dimensions (Stage 3)** — symbol / strategy / direction / correlated-group rules; extend `MaxExposureRule` conventions. (Unblocks L5/L6.)
5. **Drawdown tiers + ConsecutiveLossRule (Stage 4)** — `DrawdownTierRule`, `ConsecutiveLossRule` reusing `CooldownRule`; hard_stop publishes `KillSwitchEvent`. (Unblocks L7/L13.)
6. **Strategy budgets (Stage 3/4)** — `StrategyBudgetRule`, per-strategy daily loss + signal caps. (Unblocks L5.)
7. **RiskEvidenceProvider + EvidenceAdvisoryRule (Stage 5)** — read-only facade over `EvidenceEngine`. (Unblocks L12.)
8. **Config validators + docs** — pydantic cross-validators, `docs/RISK.md`, `docs/CONFIGURATION.md`.
9. **Integration + parity + full-suite verification** in paper mode.

---

## 17. Explicitly Rejected Approaches

| Approach | Why rejected |
|---|---|
| Build a second/parallel risk engine | Violates "reuse existing abstractions"; duplicates state, audit, and event contracts. |
| New database/ORM for risk state | Existing storage (JSONL journal, metadata db) suffices; a new DB is over-engineering and adds a failure surface. |
| Duplicate sizing formulas outside `portfolio/sizing.py` | The four sizing methods already exist with tests; duplicating creates drift. |
| Duplicate cooldown implementation for consecutive losses | Reuse `CooldownRule`; only streak counting is new. |
| Auto-adaptive risk (rules that mutate their own thresholds from evidence) | Forbidden by phase constraints; dangerous and unverifiable. Use human-in-the-loop review. |
| Auto model retraining or strategy mutation from drawdown | Forbidden by phase constraints. |
| Correlation computation (rolling covariance matrices) at runtime | Heavy, unproven value at this stage; a static config group list is transparent and reviewable. |
| Live/partial-live rollout during Phase 5 | Paper only; `enable_live_trading` remains `false`. |
| Rejecting missing stop-loss instead of sizing fallback to ATR | Config choice; `atr_based` is the fallback path, and missing both stop and ATR must reject (fail closed), never pass. |
| Making evidence advisory able to increase size | Advisory must be conservative-only; increases belong to human policy decisions. |

---

## Dependency Graph

```
RiskStateStore ──────┐
                     ▼
RiskConfig (extended) ◄── pydantic validators
     │
     ▼
PositionSizer ──────► portfolio/sizing.py (existing, now wired)
     │
     ▼
RiskEngine.evaluate (staged) ── uses existing RiskRule / RiskVerdict
     │  ├─ Stage 0: KillSwitchRule (existing), CircuitBreakerDropRule
     │  ├─ Stage 1: MaxPositionSizeRule, MaxOpenPositionsRule (existing), StopLossPresentRule
     │  ├─ Stage 2: DynamicSizingRule (→ PositionSizer)
     │  ├─ Stage 3: MaxExposureRule (existing) + Symbol/Strategy/Direction/Correlation rules
     │  ├─ Stage 4: MaxDailyLoss/MaxDrawdown (existing) + DrawdownTier/ConsecutiveLoss
     │  └─ Stage 5: EvidenceAdvisoryRule → RiskEvidenceProvider → EvidenceEngine (existing, read-only)
     ▼
RiskDecisionEvent (typed snapshot) ──► ExecutionService (unchanged)
     ▼
PortfolioService (unchanged) ──► PositionEvent ──► EvidenceJournal (existing, unchanged)
     ▼
record_trade_result ──► RiskStateStore (updates daily pnl / drawdown / streak / cooldown)
```

**Build order:** config extensions → RiskStateStore → typed snapshot → sizer → Stage 3 rules → Stage 4 rules → strategy budgets → Stage 5 evidence → integration tests.

---

## Final Report

### Findings — current risk architecture

1. A single, well-tested veto-rule engine (`RiskEngine`) drives risk via `RiskRule.check → RiskVerdict`, with aggregation producing `APPROVED/REJECTED/MODIFIED`. Default rules cover kill switch, position size, open-position count, portfolio exposure, daily loss, drawdown, per-trade risk, and cooldown.
2. Rule state (daily PnL, drawdown peak, cooldown, kill switch) is in-memory and resets on restart.
3. **Sizing is effectively absent:** all strategies emit `quantity=1`; `PositionSizingConfig` and `portfolio/sizing.py` (including `percent_risk_sizing` and `atr_based_sizing`) are defined but never wired.
4. `consecutive_loss_reduction` and `circuit_breaker_drop_pct` config exist but are unused; `MaxDrawdownRule` is binary; drawdown math differs between the rule and `Portfolio.peak_value()`.
5. Exposure is portfolio-wide only; per-strategy tracking exists in `Portfolio.strategy_positions` but is not enforced.
6. The risk→execution hand-off (`risk_snapshot` dict) is untyped and patched by the runner.
7. Evidence (Phase 4) provides rich per-strategy metrics (win rate, PF, expectancy, drawdown, calibration) with no consumption by risk rules.

### Proposed architecture

A staged risk pipeline inside the existing `RiskEngine` (stages 0–5), reusing `RiskRule`/`RiskVerdict`, `portfolio/sizing.py`, `Portfolio`/`Position`/`Trade`, `EvidenceEngine`, and the evidence journal. New pieces: persisted `RiskState` + `RiskStateStore`, a `PositionSizer` orchestrator, per-dimension exposure rules, drawdown tiers, consecutive-loss tracking, strategy budgets, and a read-only `RiskEvidenceProvider` + advisory rule. Everything is config-gated, fail-closed, and paper-only.

### Files likely to change (implementation phase, not this phase)

- `src/alpha/infrastructure/config/models.py` — extended `RiskConfig` / `PositionSizingConfig`, new `RiskEvidencePolicyConfig`, validators.
- `src/alpha/risk/engine.py` — staged evaluation; load/persist `RiskState`.
- `src/alpha/risk/rules.py` — new rules (sizing, exposure dims, tiers, consecutive loss, advisory).
- `src/alpha/portfolio/sizing.py` — unchanged formulas; add thin `PositionSizer` (or `src/alpha/risk/sizing.py`).
- `src/alpha/runtime/runner.py` — attach `stop_loss`/`atr` to `signal.metadata`; remove `risk_snapshot` patching; pass `strategy_id` into `record_trade_result`.
- `src/alpha/backtest/engine.py` — same `record_trade_result` wiring as runner.
- `src/alpha/risk/state.py` (new) — `RiskState` model + store.
- `src/alpha/risk/evidence.py` (new) — `RiskEvidenceProvider`.
- `src/alpha/evidence/` — no changes expected (journal schema unchanged; advisory details in `SignalRecord.details`).
- Tests: new `tests/risk/test_sizing.py`, `test_exposure.py`, `test_tiers.py`, `test_strategy_budget.py`, `test_risk_state.py`, `test_evidence_advisory.py`; parity test.
- Docs: `docs/RISK.md`, `docs/CONFIGURATION.md`, `docs/EVIDENCE_JOURNAL.md`.

### New models / interfaces required

- `RiskState` (dataclass/pydantic): `date`, `daily_realized_pnl`, `peak_equity`, `drawdown_pct`, `consecutive_losses`, `cooldown_until`, `kill_switch_active`, `strategies: dict[str, StrategyRiskState]`.
- `RiskStateStore`: `load(date) -> RiskState | None`, `save(state)`, `reset_date()`.
- `PositionSizer`: `size(signal, capital, config) -> int`.
- `TypedRiskSnapshot` (pydantic) replacing `risk_snapshot: dict`.
- `RiskEvidenceProvider`: `strategy_metrics(strategy_id) -> StrategyMetrics | None`.
- New `RiskRule` subclasses (Section 6.1).
- `StrategyRiskState`: `daily_realized_pnl`, `signals_today`, `budget_cap`.

### New configuration required

Sections 5.1–5.4: `risk.enabled`, sizing gates, `exposure_max_per_symbol_pct`, `exposure_max_per_strategy_pct`, `exposure_max_long_pct`, `exposure_max_short_pct`, `correlation_group_limits`, `drawdown_tiers` + `drawdown1/2/3`, `consecutive_loss_cooldown_minutes`, `strategy_daily_loss_pct`, `strategy_max_signals_per_day`, `equity_measure`, `evidence.*` policy block, sizing cross-checks.

### Test plan

§14: keep 1373 baseline green; add sizing/exposure/tier/streak/budget/state/advisory/config-parity tests; integration in paper mode; backtest accounting re-check; evidence journal append-only verification.

### Risks

1. Behavior drift between backtest and live drawdown accounting if `RiskState` replaces rule-local peaks — mitigated by parity tests and shared `record_trade_result` path.
2. Over-restrictive defaults silently reducing all sizing → staged rollout and default-parity verification.
3. Advisory evidence stage misread as "auto-adaptation" → gated off by default, audit flag, explicit non-adaptation statement.
4. Persisted state conflicts with multi-process runs → single-writer assumption documented; state keyed by date.
5. `TBD` thresholds shipped unresolved → each `TBD` is a policy decision to be set from backtest tuning before enabling the corresponding stage.

### Open questions

1. Equity denominator for percentage limits: `initial_capital` vs `total_value` (`equity_measure` field is the answer; which default?).
2. Should sizing use `signal.metadata` stop/ATR or should the runner compute/attach them centrally before evaluation?
3. Are correlated groups needed in Phase 5 or deferrable to a later phase (config exists but rules gated on non-empty groups)?
4. Should per-strategy daily-loss budgets roll up into the portfolio daily-loss rule or stand alone?
5. Are `drawdown1/2/3` best expressed as percentages of peak equity (proposed) or absolute capital?

### Recommended implementation order

§16 order: config → RiskState → typed snapshot → sizer → Stage 3 → Stage 4 → budgets → Stage 5 → integration. The design is complete; **no code changes are part of this phase.**
