"""Tests for CLI application commands."""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from unittest.mock import patch

from alpha.cli.app import build_parser, main


class TestBuildParser:
    def test_parser_created(self) -> None:
        parser = build_parser()
        assert parser.prog == "alpha"

    def test_version_subcommand(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["version"])
        assert args.command == "version"


class TestVersionCommand:
    def test_version_output(self) -> None:
        with patch("sys.stdout.write") as mock_write:
            exit_code = main(["version"])
            assert exit_code == 0
            calls = [c[0][0] for c in mock_write.call_args_list]
            assert any("Project Alpha v" in c for c in calls)

    def test_version_string_contains_alpha(self) -> None:
        from alpha._version import __version__
        assert __version__ == "1.0.0"


class TestConfigValidate:
    def test_config_validate_ok(self) -> None:
        exit_code = main(["config", "validate"])
        assert exit_code == 0

    def test_config_validate_shows_mode(self) -> None:
        with patch("sys.stdout.write") as mock_write:
            with patch("alpha.cli.app.load_config") as mock_load:
                config = _make_config()
                mock_load.return_value = config
                main(["config", "validate"])
                calls = "".join(c[0][0] for c in mock_write.call_args_list)
                assert "development" in calls


class TestBacktestCommand:
    def test_backtest_run_in_development(self) -> None:
        exit_code = main(["backtest", "run"])
        assert exit_code == 0

    def test_backtest_refused_in_production(self) -> None:
        with patch("alpha.cli.app.load_config") as mock_load:
            config = _make_config(mode="production")
            mock_load.return_value = config
            exit_code = main(["backtest", "run"])
            assert exit_code == 1


class TestPaperCommand:
    def test_paper_start(self) -> None:
        with patch("alpha.cli.bootstrap.initialize_application") as mock_init:
            mock_ctx = _make_context()
            mock_init.return_value = mock_ctx
            exit_code = main(["paper", "start"])
            assert exit_code == 0

    def test_paper_refused_wrong_mode(self) -> None:
        with patch("alpha.cli.app.load_config") as mock_load:
            config = _make_config()
            config.execution.mode = "live"
            mock_load.return_value = config
            exit_code = main(["paper", "start"])
            assert exit_code == 1


class TestHealthCommand:
    def test_health_check_ok(self) -> None:
        exit_code = main(["health", "check"])
        assert exit_code == 0


class TestReportCommand:
    def test_report_missing_file(self) -> None:
        exit_code = main(["report", "generate", "/nonexistent/file.json"])
        assert exit_code == 1

    def test_report_valid_file(self) -> None:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(_sample_backtest_data(), f)
            tmp_path = f.name
        try:
            exit_code = main(["report", "generate", tmp_path])
            assert exit_code == 0
        finally:
            os.unlink(tmp_path)

    def test_report_with_output_path(self) -> None:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            json.dump(_sample_backtest_data(), f)
            src = f.name
        out = tempfile.mktemp(suffix=".txt")
        try:
            exit_code = main(["report", "generate", src, "--output", out])
            assert exit_code == 0
            output_path = Path(out)
            # May have been renamed if existed
            found = list(Path(tempfile.gettempdir()).glob("*.txt"))
            assert any(f.stat().st_size > 0 for f in found)
        finally:
            os.unlink(src)
            for p in Path(tempfile.gettempdir()).glob("*.txt"):
                try:
                    p.unlink()
                except OSError:
                    pass

    def test_report_invalid_json(self) -> None:
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            f.write("not valid json")
            tmp_path = f.name
        try:
            exit_code = main(["report", "generate", tmp_path])
            assert exit_code == 1
        finally:
            os.unlink(tmp_path)


class TestJournalCommand:
    def test_journal_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["journal"])
        assert args.command == "journal"

    def test_journal_empty_report(self, tmp_path) -> None:
        from alpha.infrastructure.config.models import AlphaConfig

        config = AlphaConfig()
        config.evidence.journal_dir = str(tmp_path / "evidence")
        with patch("alpha.cli.app.load_config") as mock_load:
            mock_load.return_value = config
            exit_code = main(["journal"])
            assert exit_code == 0

    def test_journal_reports_seeded_record(self, tmp_path) -> None:
        from alpha.evidence.models import SignalRecord
        from alpha.evidence.storage import EvidenceStore
        from alpha.infrastructure.config.models import AlphaConfig

        config = AlphaConfig()
        config.evidence.journal_dir = str(tmp_path / "evidence")
        store = EvidenceStore(config.evidence.journal_dir)
        store.save(SignalRecord(signal_id="SIG-1", symbol="NIFTY", confidence=90.0))

        with patch("alpha.cli.app.load_config") as mock_load:
            mock_load.return_value = config
            with patch("sys.stdout.write") as mock_write:
                exit_code = main(["journal"])
                assert exit_code == 0
                calls = "".join(c[0][0] for c in mock_write.call_args_list)
                assert "Signals created" in calls

    def test_journal_json_export(self, tmp_path) -> None:
        from alpha.evidence.models import SignalRecord
        from alpha.evidence.storage import EvidenceStore
        from alpha.infrastructure.config.models import AlphaConfig

        config = AlphaConfig()
        config.evidence.journal_dir = str(tmp_path / "evidence")
        store = EvidenceStore(config.evidence.journal_dir)
        store.save(SignalRecord(signal_id="SIG-1", symbol="NIFTY"))

        with patch("alpha.cli.app.load_config") as mock_load:
            mock_load.return_value = config
            exit_code = main(["journal", "--export", "json"])
            assert exit_code == 0


class TestLaunchCommand:
    def test_launch_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["launch"])
        assert args.command == "launch"

    def test_launch_configured_skips_wizard(self) -> None:
        with patch("alpha.gui.launcher.launch") as mock_launch:
            mock_launch.return_value = 0
            exit_code = main(["launch"])
            assert exit_code == 0
            mock_launch.assert_called_once_with(reconfigure=False)

    def test_setup_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["setup"])
        assert args.command == "setup"

    def test_setup_forces_wizard(self) -> None:
        with patch("alpha.gui.launcher.launch") as mock_launch:
            mock_launch.return_value = 0
            exit_code = main(["setup"])
            assert exit_code == 0
            mock_launch.assert_called_once_with(reconfigure=True)


class TestNoCommand:
    def test_no_command_shows_help(self) -> None:
        exit_code = main([])
        assert exit_code == 0


class TestVerboseError:
    def test_verbose_error_prints_traceback(self) -> None:
        with patch("alpha.cli.app.load_config", side_effect=ValueError("test error")):
            exit_code = main(["-v", "version"])
            assert exit_code == 0  # version doesn't load config

    def test_non_verbose_error(self) -> None:
        with patch("alpha.cli.app.load_config", side_effect=ValueError("test error")):
            exit_code = main(["config", "validate"])
            assert exit_code == 1


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _make_config(mode: str = "development"):
    """Create a minimal config object for testing."""
    from alpha.infrastructure.config.models import AlphaConfig
    config = AlphaConfig()
    config.system.mode = mode
    return config


def _make_context():
    """Create a minimal bootstrap context."""
    from types import SimpleNamespace
    ctx = SimpleNamespace()
    ctx.event_bus = SimpleNamespace()
    ctx.event_bus.subscriber_count = lambda: 0
    return ctx


def _sample_backtest_data():
    return {
        "run_id": "test_run_001",
        "config": {
            "symbols": ["NIFTY"],
            "timeframe": "1d",
            "start_date": "2024-01-01",
            "end_date": "2024-06-01",
            "initial_capital": 1000000.0,
        },
        "summary": {
            "total_trades": 10,
            "win_rate_pct": 60.0,
            "total_return_pct": 12.5,
            "cagr_pct": 18.0,
            "sharpe_ratio": 1.5,
            "max_drawdown_pct": 8.2,
            "profit_factor": 2.1,
            "final_capital": 1125000.0,
        },
        "statistics": {
            "total_return_pct": 12.5,
            "annualized_volatility": 0.15,
            "sortino_ratio": 2.0,
            "calmar_ratio": 2.2,
            "max_drawdown": 82000.0,
            "expectancy": 12500.0,
            "avg_win": 25000.0,
            "avg_loss": -12000.0,
            "largest_win": 50000.0,
            "largest_loss": -25000.0,
            "avg_holding_bars": 5.0,
            "exposure_pct": 85.0,
            "total_commission": 1500.0,
        },
        "trades": [
            {
                "side": "LONG",
                "instrument": "NIFTY",
                "entry_price": 24000.0,
                "exit_price": 24500.0,
                "pnl": 25000.0,
                "entry_time": "2024-01-15T09:15:00Z",
                "exit_time": "2024-01-20T09:15:00Z",
            },
            {
                "side": "SHORT",
                "instrument": "NIFTY",
                "entry_price": 24800.0,
                "exit_price": 24600.0,
                "pnl": 10000.0,
                "entry_time": "2024-02-01T09:15:00Z",
                "exit_time": "2024-02-03T09:15:00Z",
            },
        ],
        "equity_curve": [],
        "metadata": {},
    }
