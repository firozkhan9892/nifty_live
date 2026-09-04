# Project Alpha — Project Summary

## Overview

**Project Alpha** is a quantitative trading research platform for Indian markets.
Built over 12 sprints, it provides a complete toolkit for developing, testing,
and deploying trading strategies — from historical backtesting to paper trading
and live monitoring.

**Version:** 1.0.0  
**Tests:** 978 (all passing)  
**Python:** 3.10+  
**License:** MIT

---

## Sprint History

### Sprint 1 — Core Infrastructure
Broker adapters, base types, configuration system, structured logging,
domain exception hierarchy.

### Sprint 2 — Strategy Engine
Base Strategy, Signal/Order/Position models, Portfolio, RiskManager,
StrategyRunner.

### Sprint 3 — Data Layer & Market Data
Candle model, MarketDataProvider ABC, CSV provider, cache, market session
detection, MarketDataService.

### Sprint 4 — Broker Integration
ZerodhaKite + HDFCBreeze adapters, instrument master, trade/order sync,
broker client unification.

### Sprint 5 — Execution & Accounting
ExecutionClient, OrderManager, TradeBook, PnL calculator, ledger,
accounting engine.

### Sprint 6 — Backtesting Engine
BacktestEngine, BrokerSimulator, fill logic, slippage/commission models,
performance metrics, reporting.

### Sprint 7 — Live Trading System
LiveEngine, alerting, heartbeat, graceful shutdown, state recovery,
ExchangeManager.

### Sprint 8 — Portfolio & Deployment
Equity/derivative portfolio, multi-broker reconciliation, position
management, watchlist manager, deployment templates.

### Sprint 9 — Feature Engineering
Feature domain models, FeatureCalculator ABC, price/return features,
technical indicators (RSI, EMA, VWAP, ATR), market structure features,
FeaturePipeline, FeatureStorage.

### Sprint 10 — Machine Learning
ML domain models, label generation, chronological/walk-forward/expanding/
rolling window splits, DatasetBuilder, baseline models, evaluation metrics,
ModelRegistry, MLPipeline.

### Sprint 11 — Telegram Alerts & Monitoring
TelegramNotifier, message formatting, HealthStatus/ComponentHealth models,
health checks (event bus, broker, market data, audit, config, ML),
MonitoringService, MonitoringEvent publishing.

### Sprint 12 — Production Release & CLI
CLI application (`alpha` command), bootstrap wiring, production safety checks,
report generation, package metadata, README, documentation, CHANGELOG, LICENSE.

---

## Architecture Principles

1. **Layered architecture** — strict dependency direction, no circular imports
2. **Event-driven** — components communicate via EventBus, not direct coupling
3. **Paper-first** — all trading starts in simulation, live requires explicit opt-in
4. **Fail safe** — errors stop trading, never start it
5. **Deterministic backtesting** — same inputs always produce same outputs
6. **Audit trail** — every business decision is recorded in append-only JSONL logs
7. **Optional integrations** — broker, ML, Telegram are optional extras

## Safety Design

| Feature | Behaviour |
|---------|-----------|
| Live trading | Disabled by default |
| Paper trading | No real orders |
| Backtesting | Historical simulation only |
| Kill switch | Automatic on max drawdown/daily loss |
| Risk rules | Every signal evaluated pre-trade |
| Safety checks | Config validated at startup |
| Audit log | Append-only, immutable |
| Telegram | Disabled by default |

## Test Distribution

| Area | Tests |
|------|-------|
| Common (types, events, errors, utils) | ~15 |
| Infrastructure (config, logging, messaging) | ~55 |
| Intelligence (market data, signals, features) | ~320 |
| ML Pipeline | ~117 |
| Execution | ~65 |
| Portfolio | ~30 |
| Risk | ~45 |
| Backtest | ~50 |
| Notifications | ~55 |
| Monitoring | ~55 |
| CLI | ~57 |
| **Total** | **978** |

## Key Technologies

- **Python 3.10+**
- **Pydantic v2** — all data models
- **NumPy** — numerical computations
- **structlog** — structured JSON logging
- **PyYAML** — configuration files
- **pytest** — testing (978 tests)
- **ruff** — linting
- **mypy** — type checking
- **hypothesis** — property-based testing

## Future Roadmap

### v1.1 — Strategy Library
- 10+ built-in strategies (trend, mean reversion, breakout, ML-based)
- Strategy performance ranking
- Walk-forward optimisation

### v1.2 — Live Trading
- Full live broker integration
- Position monitoring dashboard (web UI)
- Real-time risk monitoring

### v1.3 — Advanced ML
- XGBoost / LightGBM model training pipeline
- Feature importance analysis
- Regime detection and regime-aware strategies
- Online learning for adaptive models

### v1.4 — Infrastructure
- Docker containerisation
- Deployment to cloud (AWS/GCP)
- PostgreSQL for trade/audit storage
- Web-based dashboard

---

*Built with care for the Indian quantitative trading community.*
