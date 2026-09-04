# System Architecture

```mermaid
graph TB
    subgraph CLI["CLI Layer"]
        CLI_APP[alpha CLI]
    end

    subgraph NOTIF["Notification & Monitoring"]
        TG[TelegramNotifier]
        MON[MonitoringService]
        HC[Health Checks]
    end

    subgraph INFRA["Infrastructure"]
        CFG[Config Loader]
        LOG[AppLogger / AuditLogger]
        EB[EventBus]
    end

    subgraph COMMON["Common"]
        TYPES[Types]
        EVT[Events]
        ERR[Errors]
        UTIL[Utilities]
    end

    subgraph INTELL["Intelligence"]
        MD[Market Data]
        SIG[Signal Service]
        FEAT[Feature Pipeline]
        ML[ML Pipeline]
    end

    subgraph RISK["Risk"]
        RE[RiskEngine]
        RULES[Risk Rules]
        KS[KillSwitch]
    end

    subgraph EXEC["Execution"]
        BA[BrokerAdapter]
        ES[ExecutionService]
    end

    subgraph PORT["Portfolio"]
        PS[PortfolioService]
        SIZING[Position Sizing]
    end

    subgraph BT["Backtest"]
        BE[BacktestEngine]
        METRICS[Statistics]
        RPT[Reporting]
    end

    CLI_APP --> INFRA
    CLI_APP --> NOTIF
    NOTIF --> EB
    EB --> INTELL
    EB --> RISK
    EB --> EXEC
    EB --> PORT
    INTELL --> SIG --> RE
    RE --> ES
    ES --> BA
    ES --> PS
    BE --> INTELL
    BE --> RISK
    BE --> EXEC
    BE --> PORT
    BE --> METRICS --> RPT
    TG --> NOTIF
    HC --> MON
    MON --> EB

    style CLI_APP fill:#4a90d9,stroke:#333,color:#fff
    style CFG fill:#7b68ee,stroke:#333,color:#fff
    style EB fill:#2ecc71,stroke:#333,color:#fff
    style BE fill:#e74c3c,stroke:#333,color:#fff
    style RE fill:#f39c12,stroke:#333,color:#fff
    style BA fill:#9b59b6,stroke:#333,color:#fff
```

## Layer Descriptions

| Layer | Responsibility | Key Classes |
|-------|---------------|-------------|
| **CLI** | User-facing commands | `alpha.cli.app`, `bootstrap`, `safety` |
| **Notifications** | Telegram alerts | `TelegramNotifier`, `format_*` |
| **Monitoring** | Health checks, system events | `MonitoringService`, `ComponentHealth` |
| **Infrastructure** | Config, logging, event bus | `AlphaConfig`, `AuditLogger`, `EventBus` |
| **Common** | Shared domain primitives | `BaseEvent`, `TradingSystemError`, `utils` |
| **Intelligence** | Data, signals, features, ML | `MarketDataService`, `SignalService`, `FeaturePipeline` |
| **Risk** | Pre-trade validation | `RiskEngine`, `KillSwitch`, `RiskRule` |
| **Execution** | Order management, broker bridge | `ExecutionService`, `BrokerAdapter` |
| **Portfolio** | Positions, P&L, sizing | `PortfolioService`, `Position` |
| **Backtest** | Historical simulation | `BacktestEngine`, `BacktestStatistics` |

## Dependency Rules

- Common has **zero** internal dependencies
- Infrastructure depends only on Common
- Intelligence depends on Common + Infrastructure
- Risk depends on Common + Intelligence
- Execution depends on Common + Risk
- Portfolio depends on Common + Execution
- Backtest depends on all above
- Notifications depends on Common + Infrastructure
- Monitoring depends on Common + Infrastructure + Notifications
- CLI depends on everything
