"""Validation report generator.

Produces HTML and Markdown reports from ValidationReport data.

Usage::

    from alpha.validation.report_generator import generate_report

    md_content = generate_report(report, fmt="markdown")
    html_content = generate_report(report, fmt="html")
"""

from __future__ import annotations

import html
import io
import logging
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from alpha.validation.validation import ThresholdResult, ValidationReport

logger = logging.getLogger(__name__)


def generate_report(report: ValidationReport, fmt: str = "markdown") -> str:
    """Generate a validation report.

    Args:
        report: ValidationReport from ValidationPipeline.run().
        fmt: Output format — "markdown" or "html".

    Returns:
        Report content as string.
    """
    if fmt == "html":
        return _generate_html(report)
    return _generate_markdown(report)


def _generate_markdown(report: ValidationReport) -> str:
    lines: list[str] = []

    lines.append("# Alpha Validation Report")
    lines.append("")
    lines.append(f"**Run Timestamp:** {report.run_timestamp}")
    lines.append(f"**Periods Tested:** {', '.join(f'{s} to {e}' for s, e in report.periods)}")
    lines.append(f"**Thresholds Tested:** {', '.join(f'{t:.0f}%' for t in report.threshold_levels)}")
    lines.append("")

    # Recommendation
    lines.append("## Recommendation")
    lines.append("")
    lines.append(f"**Recommended Threshold:** {report.recommended_threshold:.0f}%")
    lines.append(f"**Reason:** {report.recommended_reason}")
    lines.append("")

    # Per-strategy results
    if report.strategy_validations:
        lines.append("## Strategy Results")
        lines.append("")
        lines.append(_strategy_table(report.strategy_validations))
        lines.append("")

    # Combined results
    if report.combined_validation:
        lines.append("## Combined Strategy Results")
        lines.append("")
        lines.append(_strategy_table([report.combined_validation]))
        lines.append("")

    # Detailed threshold sweep for each strategy
    if report.strategy_validations:
        lines.append("## Threshold Sweep Details")
        lines.append("")
        for sv in report.strategy_validations:
            lines.append(f"### {sv.strategy_id}")
            lines.append("")
            lines.append(_threshold_sweep_table(sv.threshold_results))
            lines.append("")

    if report.combined_validation:
        lines.append("### Combined Strategies")
        lines.append("")
        lines.append(_threshold_sweep_table(report.combined_validation.threshold_results))
        lines.append("")

    return "\n".join(lines)


def _generate_html(report: ValidationReport) -> str:
    parts: list[str] = []
    parts.append("<!DOCTYPE html>")
    parts.append("<html><head><meta charset='utf-8'>")
    parts.append("<title>Alpha Validation Report</title>")
    parts.append(_css())
    parts.append("</head><body>")

    parts.append("<h1>Alpha Validation Report</h1>")
    parts.append(f"<p><b>Run Timestamp:</b> {_h(report.run_timestamp)}</p>")
    parts.append(f"<p><b>Periods Tested:</b> {', '.join(f'{s} to {e}' for s, e in report.periods)}</p>")
    parts.append(f"<p><b>Thresholds Tested:</b> {', '.join(f'{t:.0f}%' for t in report.threshold_levels)}</p>")

    parts.append("<h2>Recommendation</h2>")
    parts.append(f"<p><b>Recommended Threshold:</b> {report.recommended_threshold:.0f}%</p>")
    parts.append(f"<p><b>Reason:</b> {_h(report.recommended_reason)}</p>")

    if report.strategy_validations:
        parts.append("<h2>Strategy Results</h2>")
        parts.append(_html_strategy_table(report.strategy_validations))

    if report.combined_validation:
        parts.append("<h2>Combined Strategy Results</h2>")
        parts.append(_html_strategy_table([report.combined_validation]))

    if report.strategy_validations:
        parts.append("<h2>Threshold Sweep Details</h2>")
        for sv in report.strategy_validations:
            parts.append(f"<h3>{_h(sv.strategy_id)}</h3>")
            parts.append(_html_threshold_sweep_table(sv.threshold_results))

    if report.combined_validation:
        parts.append("<h3>Combined Strategies</h3>")
        parts.append(_html_threshold_sweep_table(report.combined_validation.threshold_results))

    parts.append("</body></html>")
    return "\n".join(parts)


def _h(text: str) -> str:
    """HTML-escape text."""
    return html.escape(str(text))


def _strategy_table(strategy_validations: list) -> str:
    """Markdown table of strategy summary results."""
    header = "| Strategy | Best Threshold | Composite Score | Total Trades | Win Rate | Sharpe | Max DD |"
    sep = "|----------|---------------|-----------------|-------------|----------|--------|--------|"
    rows = [header, sep]

    for sv in strategy_validations:
        # Find threshold result matching best threshold
        best = None
        for tr in sv.threshold_results:
            if abs(tr.threshold - sv.best_threshold) < 0.01:
                best = tr
                break

        if best is None and sv.threshold_results:
            best = max(sv.threshold_results, key=lambda t: t.composite_score)

        if best is not None:
            stats = best.result.statistics
            rows.append(
                f"| {sv.strategy_id} "
                f"| {sv.best_threshold:.0f}% "
                f"| {sv.best_composite_score:.3f} "
                f"| {stats.total_trades} "
                f"| {stats.win_rate:.1%} "
                f"| {stats.sharpe_ratio:.2f} "
                f"| {stats.max_drawdown_pct:.1f}% |"
            )
        else:
            rows.append(f"| {sv.strategy_id} | N/A | N/A | 0 | N/A | N/A | N/A |")

    return "\n".join(rows)


def _threshold_sweep_table(threshold_results: list) -> str:
    """Markdown table showing each threshold's results."""
    header = "| Threshold | Composite | Sharpe | PF | Win Rate | Trades | Max DD | Final Capital |"
    sep = "|-----------|-----------|--------|-----|----------|--------|--------|---------------|"
    rows = [header, sep]

    for tr in sorted(threshold_results, key=lambda t: t.threshold):
        s = tr.result.statistics
        rows.append(
            f"| {tr.threshold:.0f}% "
            f"| {tr.composite_score:.3f} "
            f"| {s.sharpe_ratio:.2f} "
            f"| {s.profit_factor:.2f} "
            f"| {s.win_rate:.1%} "
            f"| {s.total_trades} "
            f"| {s.max_drawdown_pct:.1f}% "
            f"| {s.final_capital:,.0f} |"
        )

    return "\n".join(rows)


def _html_strategy_table(strategy_validations: list) -> str:
    """HTML table of strategy summary results."""
    rows = ["<table><thead><tr>"]
    rows.append("<th>Strategy</th><th>Best Threshold</th><th>Composite Score</th>")
    rows.append("<th>Total Trades</th><th>Win Rate</th><th>Sharpe</th><th>Max DD</th>")
    rows.append("</tr></thead><tbody>")

    for sv in strategy_validations:
        best = None
        for tr in sv.threshold_results:
            if abs(tr.threshold - sv.best_threshold) < 0.01:
                best = tr
                break
        if best is None and sv.threshold_results:
            best = max(sv.threshold_results, key=lambda t: t.composite_score)

        if best is not None:
            s = best.result.statistics
            rows.append(f"<tr><td>{_h(sv.strategy_id)}</td><td>{sv.best_threshold:.0f}%</td>")
            rows.append(f"<td>{sv.best_composite_score:.3f}</td><td>{s.total_trades}</td>")
            rows.append(f"<td>{s.win_rate:.1%}</td><td>{s.sharpe_ratio:.2f}</td>")
            rows.append(f"<td>{s.max_drawdown_pct:.1f}%</td></tr>")
        else:
            rows.append(f"<tr><td>{_h(sv.strategy_id)}</td><td colspan='6'>No results</td></tr>")

    rows.append("</tbody></table>")
    return "\n".join(rows)


def _html_threshold_sweep_table(threshold_results: list) -> str:
    """HTML table showing each threshold's results."""
    rows = ["<table><thead><tr>"]
    rows.append("<th>Threshold</th><th>Composite</th><th>Sharpe</th><th>PF</th>")
    rows.append("<th>Win Rate</th><th>Trades</th><th>Max DD</th><th>Final Capital</th>")
    rows.append("</tr></thead><tbody>")

    for tr in sorted(threshold_results, key=lambda t: t.threshold):
        s = tr.result.statistics
        rows.append(f"<tr><td>{tr.threshold:.0f}%</td><td>{tr.composite_score:.3f}</td>")
        rows.append(f"<td>{s.sharpe_ratio:.2f}</td><td>{s.profit_factor:.2f}</td>")
        rows.append(f"<td>{s.win_rate:.1%}</td><td>{s.total_trades}</td>")
        rows.append(f"<td>{s.max_drawdown_pct:.1f}%</td>")
        rows.append(f"<td>{s.final_capital:,.0f}</td></tr>")

    rows.append("</tbody></table>")
    return "\n".join(rows)


def _css() -> str:
    return """<style>
body { font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif; margin: 2rem; background: #fafafa; color: #333; }
h1 { color: #1a1a2e; border-bottom: 2px solid #16213e; padding-bottom: 0.5rem; }
h2 { color: #16213e; margin-top: 2rem; }
h3 { color: #0f3460; }
table { border-collapse: collapse; width: 100%; margin: 1rem 0; background: white; box-shadow: 0 1px 3px rgba(0,0,0,0.1); }
th, td { border: 1px solid #ddd; padding: 8px 12px; text-align: right; }
th { background: #16213e; color: white; text-align: center; }
tr:nth-child(even) { background: #f8f9fa; }
tr:hover { background: #e8f4f8; }
</style>"""
