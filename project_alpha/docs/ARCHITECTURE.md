# Architecture

Project Alpha follows a layered architecture with strict dependency boundaries.

## Layer Overview

```
CLI (alpha.cli)
    |
Bootstrap
    |
+-- Notifications (alpha.notifications)     Monitoring (alpha.monitoring)
|       |                                         |
+-------+-----------------------------------------+
        |
+-------v-----------+
|   Infrastructure  |  Config, Logging, Event Bus (alpha.infrastructure)
+-------------------+
        |
+-------v-----------+
|   Common          |  Types, Events, Errors, Utils (alpha.common)
+-------------------+
        |
+-------v-----------+
|   Intelligence    |  Market Data, Signals, Features, ML (alpha.intelligence)
+-------------------+
        |
+-------v-----------+
|   Risk Engine     |  Risk Rules, Kill Switch (alpha.risk)
+-------------------+
        |
+-------v-----------+
|   Execution       |  Broker Adapters, Order Mgmt (alpha.execution)
+-------------------+
        |
+-------v-----------+
|   Portfolio       |  Positions, P&L, Sizing (alpha.portfolio)
+-------------------+
        |
+-------v-----------+
|   Backtest        |  Engine, Metrics, Reporting (alpha.backtest)
+-------------------+
```

## Component Dependency Rules

1. **Common** has zero internal dependencies
2. **Infrastructure** depends only on **Common**
3. **Intelligence** depends on **Common**, **Infrastructure**
4. **Risk** depends on **Common**, **Intelligence**
5. **Execution** depends on **Common**, **Risk**
6. **Portfolio** depends on **Common**, **Execution**
7. **Backtest** depends on **Common**, **Intelligence**, **Risk**, **Execution**, **Portfolio**
8. **Notifications** depends on **Common**, **Infrastructure**
9. **Monitoring** depends on **Common**, **Infrastructure**, **Notifications**
10. **CLI** depends on everything (orchestration layer)

## Event Flow

```
Strategy -> SignalEvent -> Risk Engine -> RiskDecisionEvent -> Execution -> ExecutionEvent -> Portfolio -> PositionEvent
                                                                                                |
                                                                                          Notifications
                                                                                                |
                                                                                          Monitoring
```

## Key Design Decisions

- **Pydantic v2** for all data models (validation, serialisation)
- **Event Bus** for inter-component communication (decoupled)
- **Structured JSON logging** via structlog
- **Append-only audit log** for business-critical events (JSONL)
- **Paper-first**: all trading starts in paper mode
- **Optional integrations**: broker, ML, Telegram are optional extras
