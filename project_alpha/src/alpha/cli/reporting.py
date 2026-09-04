"""CLI report generation from backtest output files.

Reads a backtest JSON result file and produces a human-readable
summary table for terminal display.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def generate_cli_report(
    result_path: str,
    output_path: str | None = None,
) -> str:
    """Generate a human-readable backtest report.

    Args:
        result_path: Path to backtest JSON result file.
        output_path: Optional path to write the report text.

    Returns:
        Formatted report string.

    Raises:
        FileNotFoundError: If result_path does not exist.
        ValueError: If the JSON is invalid or missing required fields.
    """
    path = Path(result_path)
    if not path.exists():
        raise FileNotFoundError(f"Backtest result not found: {result_path}")

    data = json.loads(path.read_text(encoding="utf-8"))
    _validate_report_data(data)

    lines = _build_report_lines(data)
    report = "\n".join(lines)

    if output_path:
        out = Path(output_path)
        if out.exists():
            base = out.stem
            suffix = out.suffix
            counter = 1
            while out.exists():
                out = out.with_name(f"{base}_{counter}{suffix}")
                counter += 1
            print(f"Path exists — writing to: {out}")
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(report, encoding="utf-8")

    return report


def _validate_report_data(data: dict[str, Any]) -> None:
    """Validate that the JSON data has the expected structure."""
    summary = data.get("summary")
    if not summary:
        raise ValueError("Backtest result missing 'summary' section")

    required = ["total_trades", "total_return_pct", "sharpe_ratio", "max_drawdown_pct"]
    for field in required:
        if field not in summary:
            raise ValueError(f"Backtest result summary missing '{field}'")


def _build_report_lines(data: dict[str, Any]) -> list[str]:
    """Build the report line by line."""
    config = data.get("config", {})
    summary = data.get("summary", {})
    statistics = data.get("statistics", {})
    trades = data.get("trades", [])
    metadata = data.get("metadata", {})

    lines = [
        "=" * 60,
        "    Project Alpha — Backtest Report",
        "=" * 60,
        "",
        f"  Run ID:        {metadata.get('run_id', data.get('run_id', 'N/A'))}",
        f"  Instrument:    {config.get('symbols', ['N/A'])[0]}",
        f"  Timeframe:     {config.get('timeframe', 'N/A')}",
        f"  Period:        {config.get('start_date', '?')} to {config.get('end_date', '?')}",
        f"  Initial Cap:   \u20b9{config.get('initial_capital', 0):,.0f}",
        "",
        "-" * 60,
        "  Performance Summary",
        "-" * 60,
        f"  Total Trades:         {summary.get('total_trades', 0):,}",
        f"  Win Rate:             {summary.get('win_rate_pct', 0):.1f}%",
        f"  Total Return:         {summary.get('total_return_pct', 0):+.2f}%",
        f"  CAGR:                 {summary.get('cagr_pct', 0):.2f}%",
        f"  Sharpe Ratio:         {summary.get('sharpe_ratio', 0):.2f}",
        f"  Max Drawdown:         {summary.get('max_drawdown_pct', 0):.2f}%",
        f"  Profit Factor:        {summary.get('profit_factor', 0):.2f}",
        f"  Final Capital:        \u20b9{summary.get('final_capital', 0):,.0f}",
    ]

    if statistics:
        lines.extend([
            "",
            "-" * 60,
            "  Detailed Statistics",
            "-" * 60,
            f"  Total Return:         {statistics.get('total_return_pct', 0):+.2f}%",
            f"  Annual Volatility:    {statistics.get('annualized_volatility', 0):.2%}",
            f"  Sortino Ratio:        {statistics.get('sortino_ratio', 0):.2f}",
            f"  Calmar Ratio:         {statistics.get('calmar_ratio', 0):.2f}",
            f"  Max Drawdown (INR):   \u20b9{statistics.get('max_drawdown', 0):,.0f}",
            f"  Expectancy:           \u20b9{statistics.get('expectancy', 0):+,.0f}",
            f"  Avg Win:              \u20b9{statistics.get('avg_win', 0):+,.0f}",
            f"  Avg Loss:             \u20b9{statistics.get('avg_loss', 0):+,.0f}",
            f"  Largest Win:          \u20b9{statistics.get('largest_win', 0):+,.0f}",
            f"  Largest Loss:         \u20b9{statistics.get('largest_loss', 0):+,.0f}",
            f"  Avg Holding:          {statistics.get('avg_holding_bars', 0):.1f} bars",
            f"  Exposure:             {statistics.get('exposure_pct', 0):.1f}%",
            f"  Total Commission:     \u20b9{statistics.get('total_commission', 0):,.0f}",
        ])

    if trades:
        winners = sum(1 for t in trades if t.get("pnl", 0) > 0)
        losers = sum(1 for t in trades if t.get("pnl", 0) <= 0)
        lines.extend([
            "",
            "-" * 60,
            f"  Trade Log: {len(trades)} trades ({winners} W / {losers} L)",
            "-" * 60,
        ])
        for i, trade in enumerate(trades[:10], 1):
            pnl = trade.get("pnl", 0)
            marker = "\u2713" if pnl > 0 else "\u2717"
            lines.append(
                f"  {i:3d}. {marker} {trade.get('side', '?'):5s} "
                f"{trade.get('instrument', '?'):8s} "
                f"\u20b9{trade.get('entry_price', 0):>8,.0f} -> "
                f"\u20b9{trade.get('exit_price', 0):>8,.0f} "
                f"PnL: \u20b9{pnl:+,.0f}"
            )
        if len(trades) > 10:
            lines.append(f"  ... and {len(trades) - 10} more trades")

    lines.extend([
        "",
        "=" * 60,
        "  Report generated by Project Alpha v1.0.0",
        "=" * 60,
    ])

    return lines
