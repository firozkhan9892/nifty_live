# Phase 4 — Evidence & Trade Intelligence

Every generated signal is persisted as a measurable lifecycle record so
the platform can answer *"which signals turned into winning trades, why
were the rest rejected, and how calibrated is our confidence?"*.

## Signal Lifecycle

A `SignalRecord` advances through a fixed set of stages:

```
SIGNAL_CREATED → CONFIDENCE_EVALUATED → ACCEPTED / REJECTED
              → RISK_DECISION → ENTRY → POSITION_OPEN → MTM
              → EXIT → REALIZED_PNL → FINAL_OUTCOME
```

- **Rejected** signals (service validation, confidence below threshold,
  risk rejection, execution failure) are finalized as `cancelled` and
  never reach the entry stages.
- **Entered** signals accumulate MAE/MFE on every mark-to-market cycle
  until they exit or are finalized as incomplete.
- Each stage is published as a `SignalLifecycleEvent` on the shared
  event bus and written to the audit log (observability).

## Module Layout

| Module | Responsibility |
|---|---|
| `alpha/evidence/models.py` | `SignalRecord`, `RejectionCategory`, `MarketRegime`, `SignalOutcome`, `EvidenceReport` + stats models |
| `alpha/evidence/storage.py` | JSONL `EvidenceStore` (append, update-by-id, filters) |
| `alpha/evidence/regime.py` | `RegimeDetector` interface + `IndicatorRegimeDetector` (ADX / VWAP / ATR / EMA rules) |
| `alpha/evidence/journal.py` | `EvidenceJournal` — records the lifecycle, idempotent, exception-safe |
| `alpha/evidence/engine.py` | `EvidenceEngine.compute()` → `EvidenceReport`, `render_markdown()` |

The module mirrors the existing `alpha/analytics` architecture
(JSONL persistence + engine) so there is **no second database or event
bus** — the journal reuses `EventBus`, `AuditLogger`, and the
analytics-grade helpers (e.g. `_compute_grade`).

## Storage

Signals are stored as one JSON line per record in date-partitioned files:

```
data/analytics/evidence/YYYY-MM-DD.evidence.jsonl
```

`EvidenceStore` supports `save`, `update` (read–merge–rewrite by
`signal_id`), `get`, `list_records` (filters: date range, strategy,
symbol, regime, outcome, direction, timeframe, rejected, has_exit),
`open_records`, and `count`.

## Configuration

```yaml
evidence:
  enabled: true
  journal_dir: data/analytics/evidence
  persist_rejected_signals: true
  persist_mtm_updates: true
  incomplete_trade_timeout_minutes: 1440
  calibration_buckets:
    - [95, 100]
    - [90, 95]
    - [85, 90]
    - [80, 85]
    - [75, 80]
    - [0, 75]
```

All fields have defaults — existing configs load unchanged.

## Statistics (`EvidenceEngine`)

- **Totals** — signals created / accepted / rejected / executed /
  closed / incomplete
- **Performance** — win rate, profit factor, expectancy, payoff ratio,
  gross profit/loss, max drawdown, avg holding time, avg MAE/MFE,
  avg risk/reward
- **Calibration** — observed win rate vs. average confidence per
  confidence bucket, with `calibration_error = |avg_confidence − win_rate|`
- **Breakdowns** — by strategy, symbol, direction, timeframe, regime
- **Rejection analytics** — total, by category, top reasons
  (record-only: never alters rejection behaviour)
- **Attribution** — per strategy: signal → decision → entry → exit → outcome

## CLI

```
alpha journal                      # terminal markdown report (all records)
alpha journal --period today       # since start of day
alpha journal --strategy ml_...    # filter by strategy
alpha journal --rejected           # rejected signals only
alpha journal --export json        # machine-readable report
alpha journal --output reports/evidence.md
```

## Runtime Wiring

The runner hooks the journal at every decision point (`Runner` in
`alpha/runtime/runner.py`):

1. Every generated signal → `record_signal_created` (accepted or
   rejected, tagged with regime + confidence grade)
2. Risk evaluation → `record_risk_decision`
3. Execution failure → `record_execution_rejected`
4. Fill → `record_entry` (links `analytics_trade_id`)
5. Each cycle → `record_mtm` (MAE/MFE accumulation)
6. SL/TP close → `record_exit` + backfills the legacy analytics
   `TradeRecord` exit fields (so `alpha perf-report` sees realized
   outcomes)
7. Shutdown → `finalize_incomplete`

New `RuntimeState` counters: `signals_rejected`, `signals_risk_rejected`,
`positions_opened`, `positions_closed`, `mtm_updates`.

## Reliability

- Additive JSONL persistence; journal methods are exception-safe and
  never break the trading flow.
- Restart idempotency: stage recording dedupes by `(signal_id, stage)`;
  the in-memory open-position index is rebuilt from `open_records()`.
- Incomplete trades (open with no exit) are finalized after the
  configured timeout.
- Rejection analytics are strictly record-only — they never modify
  signal generation, risk decisions, or execution.
