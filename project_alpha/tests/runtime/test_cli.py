"""Tests for runtime CLI integration."""

from __future__ import annotations

from unittest.mock import patch

from alpha.cli.app import build_parser, main


class TestRuntimeCLI:
    def test_runtime_subcommand_registered(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["runtime", "start"])
        assert args.command == "runtime"
        assert args.action == "start"

    def test_runtime_default_interval(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["runtime", "start"])
        assert args.interval == 60

    def test_runtime_custom_interval(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["runtime", "start", "--interval", "30"])
        assert args.interval == 30

    def test_runtime_symbols(self) -> None:
        parser = build_parser()
        args = parser.parse_args(["runtime", "start", "--symbols", "NIFTY,BANKNIFTY"])
        assert args.symbols == "NIFTY,BANKNIFTY"

    def test_runtime_help(self) -> None:
        """Ensure the runtime subcommand appears in help output."""
        with patch("sys.stdout.write") as mock_write:
            with patch("sys.stderr.write") as mock_stderr:
                try:
                    main(["runtime", "--help"])
                except SystemExit:
                    pass
            output = "".join(c[0][0] for c in mock_write.call_args_list)
            output += "".join(c[0][0] for c in mock_stderr.call_args_list)
            assert "runtime" in output
            assert "--interval" in output
            assert "--symbols" in output
