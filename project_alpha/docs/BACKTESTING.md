# Backtesting

## Overview

The backtesting engine simulates trading on historical data with realistic fills,
slippage, and commission.

## Usage

```python
from alpha.backtest.engine import BacktestEngine
from alpha.backtest.models import BacktestConfig

config = BacktestConfig(
    start_date="2024-01-01",
    end_date="2024-06-01",
    symbols=["NIFTY"],
    timeframe="1d",
    initial_capital=1_000_000,
)

engine = BacktestEngine(config)
result = engine.run()
```

## Features

- **Bar-by-bar simulation**: processes each candle in chronological order
- **Signal → Risk → Execution → Portfolio** pipeline per bar
- **Slippage**: fixed points or percentage-based
- **Commission**: percentage of turnover or fixed per trade
- **Metrics**: Sharpe, Sortino, Calmar, drawdown, win rate, profit factor, etc.
- **Outputs**: JSON report, CSV trade log, equity curve export

## CLI

```bash
alpha backtest run --config config/backtest.yaml
alpha report generate data/backtest_results.json
```

## Key Statistics

| Metric | Description |
|--------|-------------|
| Sharpe Ratio | Risk-adjusted return |
| Sortino Ratio | Downside risk-adjusted return |
| Calmar Ratio | Return / max drawdown |
| Max Drawdown | Largest peak-to-trough decline |
| Win Rate | % of profitable trades |
| Profit Factor | Gross profit / gross loss |
| Expectancy | Average P&L per trade |
