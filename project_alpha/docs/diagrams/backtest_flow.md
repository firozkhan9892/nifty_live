# Backtest Flow

```mermaid
sequenceDiagram
    participant U as User/CLI
    participant BE as BacktestEngine
    participant CFG as Config
    participant MD as MarketData
    participant SIG as SignalService
    participant RE as RiskEngine
    participant EXEC as ExecutionService
    participant PORT as PortfolioService
    participant MET as Metrics
    participant RPT as Reporting

    U->>BE: run()
    BE->>CFG: Load BacktestConfig
    BE->>MD: Get historical candles
    loop For each candle bar
        BE->>SIG: Generate signals
        SIG-->>BE: List of SignalEvent
        loop For each signal
            BE->>RE: Evaluate risk
            alt Approved
                RE-->>BE: RiskDecision (APPROVED)
                BE->>EXEC: Execute order
                EXEC-->>BE: ExecutionResult
                BE->>PORT: Update positions
                PORT-->>BE: Position snapshot
            else Rejected
                RE-->>BE: RiskDecision (REJECTED)
            end
        end
        BE->>BE: Record equity point
    end
    BE->>MET: Calculate statistics
    MET-->>BE: BacktestStatistics
    BE->>RPT: Generate report
    RPT-->>U: BacktestResult

    Note over BE: All fills simulated with<br/>slippage + commission model
```

## Backtest Pipeline

```
Candles → Signal Generation → Risk Evaluation → Order Execution → Portfolio Update → Record → Next Bar
                                                                                              ↓
                                                                                  Statistics → Report
```

## Key Parameters

| Parameter | Default | Description |
|-----------|---------|-------------|
| `start_date` | — | Backtest start date (YYYY-MM-DD) |
| `end_date` | — | Backtest end date (YYYY-MM-DD) |
| `initial_capital` | ₹1,000,000 | Starting capital |
| `commission_pct` | 0.0 | Commission as % of turnover |
| `commission_fixed` | ₹0.0 | Fixed commission per trade |
| `slippage_points` | 0.0 | Slippage per fill in price points |
| `risk_free_rate` | 5.0% | Rate for Sharpe/Sortino |

## Outputs

- **JSON report**: Full result with config, statistics, equity curve, trade log
- **CSV trade log**: Per-trade details (entry/exit, P&L, MAE, MFE)
- **CSV equity curve**: Per-bar equity, cash, exposure, drawdown
