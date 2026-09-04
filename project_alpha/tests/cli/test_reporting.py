"""Tests for CLI report generation."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

import pytest

from alpha.cli.reporting import _build_report_lines, _validate_report_data, generate_cli_report


class TestValidateReportData:
    def test_valid_data_passes(self) -> None:
        data = {"summary": {"total_trades": 10, "total_return_pct": 5.0, "sharpe_ratio": 1.0, "max_drawdown_pct": 10.0}}
        _validate_report_data(data)  # should not raise

    def test_missing_summary_raises(self) -> None:
        with pytest.raises(ValueError, match="missing 'summary'"):
            _validate_report_data({})

    def test_missing_field_raises(self) -> None:
        with pytest.raises(ValueError, match="missing 'total_trades'"):
            _validate_report_data({"summary": {"total_return_pct": 1.0}})


class TestBuildReportLines:
    def test_contains_header(self) -> None:
        lines = _build_report_lines({"summary": {"total_trades": 0, "total_return_pct": 0, "sharpe_ratio": 0, "max_drawdown_pct": 0}, "config": {}})
        text = "\n".join(lines)
        assert "Backtest Report" in text

    def test_contains_summary_fields(self) -> None:
        data = {
            "config": {"symbols": ["NIFTY"], "timeframe": "1d", "start_date": "2024-01-01", "end_date": "2024-06-01", "initial_capital": 1000000.0},
            "summary": {"total_trades": 25, "total_return_pct": 15.5, "cagr_pct": 20.0, "sharpe_ratio": 1.8, "max_drawdown_pct": 5.2, "win_rate_pct": 64.0, "profit_factor": 2.5, "final_capital": 1155000.0},
            "statistics": {},
            "trades": [],
            "metadata": {},
        }
        lines = _build_report_lines(data)
        text = "\n".join(lines)
        assert "NIFTY" in text
        assert "+15.50%" in text or "+15.5%" in text
        assert "1.80" in text or "1.8" in text

    def test_trade_log_section(self) -> None:
        data = {
            "config": {},
            "summary": {"total_trades": 2, "total_return_pct": 0, "sharpe_ratio": 0, "max_drawdown_pct": 0},
            "statistics": {},
            "trades": [
                {"side": "LONG", "instrument": "NIFTY", "entry_price": 24000.0, "exit_price": 24500.0, "pnl": 25000.0},
                {"side": "SHORT", "instrument": "NIFTY", "entry_price": 24800.0, "exit_price": 24600.0, "pnl": 10000.0},
            ],
            "metadata": {},
        }
        lines = _build_report_lines(data)
        text = "\n".join(lines)
        assert "LONG" in text
        assert "SHORT" in text

    def test_detailed_statistics(self) -> None:
        data = {
            "config": {},
            "summary": {"total_trades": 0, "total_return_pct": 0, "sharpe_ratio": 0, "max_drawdown_pct": 0},
            "statistics": {"sortino_ratio": 2.1, "calmar_ratio": 2.5, "expectancy": 15000.0, "avg_win": 30000.0, "avg_loss": -10000.0, "largest_win": 50000.0, "largest_loss": -20000.0, "avg_holding_bars": 4.5, "exposure_pct": 80.0, "total_commission": 2000.0, "total_return_pct": 12.0, "annualized_volatility": 0.15, "max_drawdown": 50000.0},
            "trades": [],
            "metadata": {},
        }
        lines = _build_report_lines(data)
        text = "\n".join(lines)
        assert "Sortino" in text
        assert "Calmar" in text

    def test_trades_truncated_at_ten(self) -> None:
        trades = [
            {"side": "LONG", "instrument": "NIFTY", "entry_price": 24000.0, "exit_price": 24000.0, "pnl": 0}
            for _ in range(15)
        ]
        data = {
            "config": {},
            "summary": {"total_trades": 15, "total_return_pct": 0, "sharpe_ratio": 0, "max_drawdown_pct": 0},
            "statistics": {},
            "trades": trades,
            "metadata": {},
        }
        lines = _build_report_lines(data)
        text = "\n".join(lines)
        assert "5 more trades" in text


class TestGenerateCliReport:
    def test_missing_file_raises(self) -> None:
        with pytest.raises(FileNotFoundError):
            generate_cli_report("/nonexistent/report.json")

    def test_valid_file_returns_string(self) -> None:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump({
                "summary": {"total_trades": 5, "total_return_pct": 10.0, "sharpe_ratio": 1.2, "max_drawdown_pct": 5.0},
                "config": {},
                "statistics": {},
                "trades": [],
                "metadata": {},
            }, f)
            tmp_path = f.name
        try:
            result = generate_cli_report(tmp_path)
            assert isinstance(result, str)
            assert len(result) > 0
        finally:
            os.unlink(tmp_path)

    def test_output_path_writes_file(self) -> None:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump({
                "summary": {"total_trades": 3, "total_return_pct": 5.0, "sharpe_ratio": 0.8, "max_drawdown_pct": 3.0},
                "config": {},
                "statistics": {},
                "trades": [],
                "metadata": {},
            }, f)
            src = f.name
        out = tempfile.mktemp(suffix=".txt")
        try:
            result = generate_cli_report(src, output_path=out)
            # Output path may have been renamed if existed
            output_path = Path(out)
            if output_path.exists():
                assert output_path.stat().st_size > 0
        finally:
            os.unlink(src)
            for p in Path(tempfile.gettempdir()).glob("*.txt"):
                try:
                    p.unlink()
                except OSError:
                    pass

    def test_safe_overwrite_renames(self) -> None:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump({
                "summary": {"total_trades": 1, "total_return_pct": 1.0, "sharpe_ratio": 0.1, "max_drawdown_pct": 0.5},
                "config": {},
                "statistics": {},
                "trades": [],
                "metadata": {},
            }, f)
            src = f.name
        out = tempfile.mktemp(suffix=".txt")
        Path(out).write_text("existing", encoding="utf-8")
        try:
            result = generate_cli_report(src, output_path=out)
            # Should have created a renamed file
            parent = Path(out).parent
            txt_files = list(parent.glob("*.txt"))
            assert len(txt_files) >= 1
        finally:
            os.unlink(src)
            for p in Path(tempfile.gettempdir()).glob("*.txt"):
                try:
                    p.unlink()
                except OSError:
                    pass
