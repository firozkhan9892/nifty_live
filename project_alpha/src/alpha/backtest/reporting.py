from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

from alpha.backtest.models import BacktestResult


def generate_json_report(result: BacktestResult, output_path: str | None = None) -> dict[str, Any]:
    """Generate a JSON-serializable report dictionary.

    Args:
        result: Completed backtest result.
        output_path: Optional path to write the JSON file.

    Returns:
        Report dictionary.
    """
    report = {
        "run_id": result.run_id,
        "timestamp": result.metadata.get("timestamp", ""),
        "config": result.config.model_dump(mode="json"),
        "statistics": result.statistics.model_dump(mode="json"),
        "summary": {
            "total_bars": result.total_bars,
            "total_trades": result.statistics.total_trades,
            "total_return_pct": result.statistics.total_return_pct,
            "cagr_pct": round(result.statistics.cagr * 100, 4),
            "sharpe_ratio": result.statistics.sharpe_ratio,
            "max_drawdown_pct": result.statistics.max_drawdown_pct,
            "win_rate_pct": round(result.statistics.win_rate * 100, 2),
            "profit_factor": result.statistics.profit_factor,
            "final_capital": result.statistics.final_capital,
        },
        "trades": [t.model_dump(mode="json") for t in result.trades],
        "equity_curve": [e.model_dump(mode="json") for e in result.equity_curve],
        "metadata": result.metadata,
    }

    if output_path:
        path = Path(output_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2, default=str))

    return report


def generate_csv_trade_log(result: BacktestResult, output_path: str) -> None:
    """Export the trade log as a CSV file.

    Args:
        result: Completed backtest result.
        output_path: Path for the CSV output.
    """
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = [
        "entry_time",
        "exit_time",
        "instrument",
        "side",
        "entry_price",
        "exit_price",
        "quantity",
        "pnl",
        "pnl_pct",
        "mae",
        "mfe",
        "holding_bars",
        "exit_reason",
        "commission",
        "strategy_id",
    ]

    with open(path, mode="w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for trade in result.trades:
            row = trade.model_dump(mode="json")
            writer.writerow({k: row.get(k, "") for k in fieldnames})


def export_equity_curve(result: BacktestResult, output_path: str) -> None:
    """Export the equity curve as a CSV file.

    Args:
        result: Completed backtest result.
        output_path: Path for the CSV output.
    """
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = ["timestamp", "equity", "cash", "exposure", "unrealized_pnl", "drawdown", "drawdown_pct"]

    with open(path, mode="w", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        for pt in result.equity_curve:
            row = pt.model_dump(mode="json")
            writer.writerow({k: row.get(k, "") for k in fieldnames})
