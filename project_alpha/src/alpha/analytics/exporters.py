"""Export performance reports to CSV, Excel, JSON, and Markdown."""

from __future__ import annotations

import csv
import json
import logging
from pathlib import Path
from typing import Any

from alpha.analytics.models import PerformanceReport

logger = logging.getLogger(__name__)


def export_csv(report: PerformanceReport, path: str) -> str:
    """Export trade records and summary stats to CSV files.

    Creates two files:
      - {path}_trades.csv  (all trades)
      - {path}_summary.csv (key metrics)
    """
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)

    # Trade log CSV
    trade_path = p.with_name(p.stem + "_trades.csv")
    if report.trades:
        fields = list(report.trades[0].model_fields.keys())
        with open(trade_path, "w", newline="", encoding="utf-8") as f:
            writer = csv.DictWriter(f, fieldnames=fields)
            writer.writeheader()
            for t in report.trades:
                row = t.model_dump(mode="json")
                row = {k: ("" if v is None else v) for k, v in row.items()}
                writer.writerow(row)

    # Summary CSV
    summary_path = p.with_name(p.stem + "_summary.csv")
    summary_data = _summary_dict(report)
    with open(summary_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=["metric", "value"])
        writer.writeheader()
        for k, v in summary_data.items():
            writer.writerow({"metric": k, "value": v})

    return str(trade_path)


def export_excel(report: PerformanceReport, path: str) -> str:
    """Export report to Excel with multiple sheets."""
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)

    wb = Workbook()

    # --- Summary sheet ---
    ws = wb.active
    ws.title = "Summary"
    header_font = Font(bold=True, size=12)
    header_fill = PatternFill(start_color="1F4E79", end_color="1F4E79", fill_type="solid")
    header_font_white = Font(bold=True, size=11, color="FFFFFF")
    thin_border = Border(
        left=Side(style="thin"), right=Side(style="thin"),
        top=Side(style="thin"), bottom=Side(style="thin"),
    )

    summary = _summary_dict(report)
    row = 1
    ws.cell(row=row, column=1, value="PROJECT ALPHA PERFORMANCE REPORT").font = Font(bold=True, size=14)
    row += 2
    ws.cell(row=row, column=1, value="Metric").font = header_font_white
    ws.cell(row=row, column=1).fill = header_fill
    ws.cell(row=row, column=2, value="Value").font = header_font_white
    ws.cell(row=row, column=2).fill = header_fill
    row += 1
    for k, v in summary.items():
        ws.cell(row=row, column=1, value=k)
        ws.cell(row=row, column=2, value=str(v))
        row += 1

    ws.column_dimensions["A"].width = 35
    ws.column_dimensions["B"].width = 20

    # --- Trades sheet ---
    if report.trades:
        ws2 = wb.create_sheet("Trades")
        fields = list(report.trades[0].model_fields.keys())
        for col_idx, field in enumerate(fields, 1):
            cell = ws2.cell(row=1, column=col_idx, value=field)
            cell.font = header_font_white
            cell.fill = header_fill
        for row_idx, t in enumerate(report.trades, 2):
            row_data = t.model_dump(mode="json")
            for col_idx, field in enumerate(fields, 1):
                val = row_data.get(field, "")
                if val is None:
                    val = ""
                ws2.cell(row=row_idx, column=col_idx, value=str(val))

    # --- Grade Distribution ---
    if report.grade_distribution:
        ws3 = wb.create_sheet("Grades")
        headers = ["Grade", "Trades", "Win Rate", "Avg RR", "Profit Factor"]
        for col_idx, h in enumerate(headers, 1):
            cell = ws3.cell(row=1, column=col_idx, value=h)
            cell.font = header_font_white
            cell.fill = header_fill
        for row_idx, g in enumerate(report.grade_distribution, 2):
            ws3.cell(row=row_idx, column=1, value=g.label)
            ws3.cell(row=row_idx, column=2, value=g.count)
            ws3.cell(row=row_idx, column=3, value=f"{g.win_rate}%")
            ws3.cell(row=row_idx, column=4, value=g.avg_rr)
            ws3.cell(row=row_idx, column=5, value=g.profit_factor)

    # --- Strategy Performance ---
    if report.strategy_performance:
        ws4 = wb.create_sheet("Strategies")
        headers = ["Strategy", "Trades", "Win Rate", "Profit Factor", "Avg Confidence", "Avg RR", "Total P&L"]
        for col_idx, h in enumerate(headers, 1):
            cell = ws4.cell(row=1, column=col_idx, value=h)
            cell.font = header_font_white
            cell.fill = header_fill
        for row_idx, s in enumerate(report.strategy_performance, 2):
            ws4.cell(row=row_idx, column=1, value=s.strategy_id)
            ws4.cell(row=row_idx, column=2, value=s.trades)
            ws4.cell(row=row_idx, column=3, value=f"{s.win_rate}%")
            ws4.cell(row=row_idx, column=4, value=s.profit_factor)
            ws4.cell(row=row_idx, column=5, value=f"{s.avg_confidence}%")
            ws4.cell(row=row_idx, column=6, value=s.avg_rr)
            ws4.cell(row=row_idx, column=7, value=s.total_pnl)

    wb.save(str(p))
    return str(p)


def export_json(report: PerformanceReport, path: str) -> str:
    """Export full report to JSON."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)

    data = report.model_dump(mode="json")
    with open(p, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2, default=str, ensure_ascii=False)

    return str(p)


def export_markdown(report: PerformanceReport, path: str) -> str:
    """Export report as a Markdown file."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)

    lines = _build_markdown(report)
    p.write_text("\n".join(lines), encoding="utf-8")
    return str(p)


# ------------------------------------------------------------------
# Helpers
# ------------------------------------------------------------------

def _summary_dict(r: PerformanceReport) -> dict[str, Any]:
    cs = r.confidence_stats
    return {
        "Total Trades": r.executed_trades,
        "BUY Count": r.buy_count,
        "SELL Count": r.sell_count,
        "Cancelled": r.cancelled_trades,
        "Win Rate": f"{r.win_rate}%",
        "Loss Rate": f"{r.loss_rate}%",
        "Wins": r.wins,
        "Losses": r.losses,
        "Total P&L": f"{r.total_pnl:,.2f}",
        "Gross Profit": f"{r.gross_profit:,.2f}",
        "Gross Loss": f"{r.gross_loss:,.2f}",
        "Avg Profit": f"{r.avg_profit:,.2f}",
        "Avg Loss": f"{r.avg_loss:,.2f}",
        "Profit Factor": r.profit_factor,
        "Expectancy": f"{r.expectancy:,.2f}",
        "Avg Risk/Reward": r.avg_risk_reward,
        "Avg Duration (min)": r.avg_trade_duration,
        "Max Drawdown": f"{r.max_drawdown:,.2f}",
        "Max Drawdown %": f"{r.max_drawdown_pct}%",
        "Recovery Factor": r.recovery_factor,
        "Sharpe Ratio": r.sharpe_ratio,
        "Avg Confidence": f"{cs.average}%",
        "Median Confidence": f"{cs.median}%",
        "Highest Confidence": f"{cs.highest}%",
        "Lowest Confidence": f"{cs.lowest}%",
    }


def _build_markdown(r: PerformanceReport) -> list[str]:
    cs = r.confidence_stats
    lines = [
        "# PROJECT ALPHA — Performance Report",
        "",
        f"**Generated:** {r.generated_at.strftime('%Y-%m-%d %H:%M UTC')}",
    ]
    if r.period_start and r.period_end:
        lines.append(f"**Period:** {r.period_start.strftime('%Y-%m-%d')} → {r.period_end.strftime('%Y-%m-%d')}")
    lines.append("")

    # General
    lines += [
        "## General Statistics",
        "",
        f"| Metric | Value |",
        f"|---|---|",
        f"| Total Trades | {r.executed_trades} |",
        f"| BUY Count | {r.buy_count} |",
        f"| SELL Count | {r.sell_count} |",
        f"| Cancelled | {r.cancelled_trades} |",
        "",
    ]

    # Performance
    lines += [
        "## Performance",
        "",
        f"| Metric | Value |",
        f"|---|---|",
        f"| Win Rate | {r.win_rate}% |",
        f"| Loss Rate | {r.loss_rate}% |",
        f"| Total P&L | {r.total_pnl:,.2f} |",
        f"| Gross Profit | {r.gross_profit:,.2f} |",
        f"| Gross Loss | {r.gross_loss:,.2f} |",
        f"| Avg Profit | {r.avg_profit:,.2f} |",
        f"| Avg Loss | {r.avg_loss:,.2f} |",
        f"| Profit Factor | {r.profit_factor} |",
        f"| Expectancy | {r.expectancy:,.2f} |",
        f"| Avg Risk/Reward | {r.avg_risk_reward} |",
        f"| Avg Duration | {r.avg_trade_duration} min |",
        f"| Max Drawdown | {r.max_drawdown:,.2f} ({r.max_drawdown_pct}%) |",
        f"| Recovery Factor | {r.recovery_factor} |",
        f"| Sharpe Ratio | {r.sharpe_ratio} |",
        "",
    ]

    # Confidence
    lines += [
        "## Confidence Analytics",
        "",
        f"| Metric | Value |",
        f"|---|---|",
        f"| Average | {cs.average}% |",
        f"| Median | {cs.median}% |",
        f"| Highest | {cs.highest}% |",
        f"| Lowest | {cs.lowest}% |",
        "",
    ]

    if cs.distribution:
        lines += ["### Confidence Distribution", "", "| Bucket | Trades | Win Rate | Avg RR | PF |", "|---|---|---|---|---|"]
        for b in cs.distribution:
            lines.append(f"| {b.label} | {b.count} | {b.win_rate}% | {b.avg_rr} | {b.profit_factor} |")
        lines.append("")

    # Grades
    if r.grade_distribution:
        lines += [
            "## Grade Distribution", "",
            "| Grade | Trades | Win Rate | Avg RR | PF |",
            "|---|---|---|---|---|",
        ]
        for g in r.grade_distribution:
            if g.count > 0:
                lines.append(f"| {g.label} | {g.count} | {g.win_rate}% | {g.avg_rr} | {g.profit_factor} |")
        lines.append("")

    # Strategy
    if r.strategy_performance:
        lines += [
            "## Strategy Performance", "",
            "| Strategy | Trades | Win Rate | PF | Avg Conf | Avg RR | P&L |",
            "|---|---|---|---|---|---|---|",
        ]
        for s in r.strategy_performance:
            lines.append(f"| {s.strategy_id} | {s.trades} | {s.win_rate}% | {s.profit_factor} | {s.avg_confidence}% | {s.avg_rr} | {s.total_pnl:,.2f} |")
        lines.append("")

    # Monthly
    if r.monthly_stats:
        lines += [
            "## Monthly Summary", "",
            "| Month | Trades | Win Rate | Total P&L | Avg P&L |",
            "|---|---|---|---|---|",
        ]
        for m in r.monthly_stats:
            lines.append(f"| {m.month} | {m.trades} | {m.win_rate}% | {m.total_pnl:,.2f} | {m.avg_pnl:,.2f} |")
        lines.append("")

    # Indicator analytics
    for section, buckets in [
        ("ADX", r.adx_buckets), ("RSI", r.rsi_buckets),
        ("Volume", r.volume_buckets), ("HTF Trend", r.htf_buckets),
        ("VWAP", r.vwap_buckets),
    ]:
        if buckets and any(b.count > 0 for b in buckets):
            lines += [
                f"## {section} Analytics", "",
                f"| {section} | Trades | Win Rate | Avg P&L | PF |",
                "|---|---|---|---|---|",
            ]
            for b in buckets:
                if b.count > 0:
                    lines.append(f"| {b.label} | {b.count} | {b.win_rate}% | {b.avg_pnl:,.2f} | {b.profit_factor} |")
            lines.append("")

    return lines
