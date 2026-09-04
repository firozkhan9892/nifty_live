# Event Flow

```mermaid
sequenceDiagram
    participant S as SignalStrategy
    participant EB as EventBus
    participant RE as RiskEngine
    participant ES as ExecutionService
    participant BA as BrokerAdapter
    participant PS as PortfolioService
    participant MON as MonitoringService
    participant TG as TelegramNotifier

    S->>EB: Publish SignalEvent
    EB->>RE: Deliver SignalEvent
    RE->>RE: Evaluate risk rules
    alt Risk Approved
        RE->>EB: Publish RiskDecisionEvent (APPROVED)
        EB->>ES: Deliver RiskDecisionEvent
        ES->>BA: Submit order
        BA-->>ES: OrderResult
        ES->>EB: Publish ExecutionEvent
        EB->>PS: Deliver ExecutionEvent
        PS->>PS: Update position, P&L
        PS->>EB: Publish PositionEvent
        EB->>MON: Deliver PositionEvent
        MON->>TG: Send alert (if enabled)
    else Risk Rejected
        RE->>EB: Publish RiskDecisionEvent (REJECTED)
        EB->>MON: Deliver RiskDecisionEvent
        MON->>TG: Send rejection alert
    end

    Note over EB,MON: System Health Monitoring (periodic)
    MON->>MON: Run health checks
    alt Health degraded
        MON->>EB: Publish MonitoringEvent
        MON->>TG: Send error alert (if enabled)
    end
```

## Event Types

| Event | Publisher | Subscribers | Description |
|-------|-----------|-------------|-------------|
| `SignalEvent` | SignalStrategy | RiskEngine | New trade signal |
| `RiskDecisionEvent` | RiskEngine | ExecutionService, Monitoring | Approved/rejected signal |
| `ExecutionEvent` | ExecutionService | PortfolioService, Monitoring | Order lifecycle update |
| `PositionEvent` | PortfolioService | Monitoring, RiskEngine | Position opened/closed |
| `KillSwitchEvent` | RiskEngine | All components | Emergency halt |
| `SystemHealthEvent` | Any component | Monitoring | Component health status |
| `MonitoringEvent` | MonitoringService | TelegramNotifier | Warning/Alert threshold crossed |
