"""Sample backtest script demonstrating the Project Alpha backtesting workflow.

Run:
    uv run python examples/backtest/sample_backtest.py
"""

from __future__ import annotations

from alpha.backtest.engine import BacktestEngine
from alpha.backtest.models import BacktestConfig


def main() -> None:
    """Run a sample backtest on NIFTY daily data."""
    config = BacktestConfig(
        start_date="2024-01-01",
        end_date="2024-06-01",
        symbols=["NIFTY"],
        timeframe="1d",
        initial_capital=1_000_000.0,
        commission_pct=0.0,
        commission_fixed=0.0,
        slippage_points=0.0,
    )

    engine = BacktestEngine(config)
    result = engine.run()

    stats = result.statistics
    print(f"Backtest complete: {stats.total_trades} trades")
    print(f"  Return: {stats.total_return_pct:+.2f}%")
    print(f"  Sharpe: {stats.sharpe_ratio:.2f}")
    print(f"  Max DD: {stats.max_drawdown_pct:.2f}%")
    print(f"  Win Rate: {stats.win_rate:.1%}")


if __name__ == "__main__":
    main()
