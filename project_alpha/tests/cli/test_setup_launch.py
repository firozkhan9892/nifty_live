"""Tests for first-launch readiness detection and the smart launcher."""
from __future__ import annotations

import textwrap
from pathlib import Path
from unittest.mock import patch

from alpha.gui.launcher import launch
from alpha.gui.setup_wizard import readiness


class TestReadiness:
    def test_required_broker_keys(self) -> None:
        assert readiness.REQUIRED_BROKER_KEYS == (
            "ANGEL_ONE_API_KEY",
            "ANGEL_ONE_CLIENT_ID",
            "ANGEL_ONE_PASSWORD",
        )

    def test_optional_telegram_keys(self) -> None:
        assert readiness.OPTIONAL_TELEGRAM_KEYS == (
            "TELEGRAM_BOT_TOKEN",
            "TELEGRAM_CHAT_ID",
        )

    def test_env_file_exists_when_present(self, tmp_path: Path) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text("ANGEL_ONE_API_KEY=abc\n")
        with patch.object(readiness, "_env_file_path", return_value=env_file):
            assert readiness.env_file_exists() is True

    def test_env_file_exists_when_missing(self, tmp_path: Path) -> None:
        env_file = tmp_path / ".env"
        with patch.object(readiness, "_env_file_path", return_value=env_file):
            assert readiness.env_file_exists() is False

    def test_read_env_values_parses_file(self, tmp_path: Path) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text(
            textwrap.dedent(
                """\
                TELEGRAM_BOT_TOKEN=123:ABC
                ANGEL_ONE_API_KEY=key-1
                """
            )
        )
        with patch.object(readiness, "_env_file_path", return_value=env_file):
            values = readiness.read_env_values()
            assert values["TELEGRAM_BOT_TOKEN"] == "123:ABC"
            assert values["ANGEL_ONE_API_KEY"] == "key-1"

    def test_read_env_values_returns_empty_when_missing(self, tmp_path: Path) -> None:
        env_file = tmp_path / ".env"
        with patch.object(readiness, "_env_file_path", return_value=env_file):
            assert readiness.read_env_values() == {}

    def test_missing_credentials_none(self, tmp_path: Path) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text(
            textwrap.dedent(
                """\
                ANGEL_ONE_API_KEY=key
                ANGEL_ONE_CLIENT_ID=12345
                ANGEL_ONE_PASSWORD=secret
                """
            )
        )
        with patch.object(readiness, "_env_file_path", return_value=env_file):
            assert readiness.missing_credentials() == []

    def test_missing_credentials_partial(self, tmp_path: Path) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text("ANGEL_ONE_API_KEY=key\n")
        with patch.object(readiness, "_env_file_path", return_value=env_file):
            assert readiness.missing_credentials() == [
                "ANGEL_ONE_CLIENT_ID",
                "ANGEL_ONE_PASSWORD",
            ]

    def test_missing_credentials_blank_values(self, tmp_path: Path) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text(
            textwrap.dedent(
                """\
                ANGEL_ONE_API_KEY=
                ANGEL_ONE_CLIENT_ID=12345
                ANGEL_ONE_PASSWORD=secret
                """
            )
        )
        with patch.object(readiness, "_env_file_path", return_value=env_file):
            assert readiness.missing_credentials() == ["ANGEL_ONE_API_KEY"]

    def test_is_configured_false_when_no_env(self, tmp_path: Path) -> None:
        env_file = tmp_path / ".env"
        with patch.object(readiness, "_env_file_path", return_value=env_file):
            assert readiness.is_configured() is False

    def test_is_configured_false_when_incomplete(self, tmp_path: Path) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text("TELEGRAM_BOT_TOKEN=token\n")
        with patch.object(readiness, "_env_file_path", return_value=env_file):
            assert readiness.is_configured() is False

    def test_is_configured_true_when_complete(self, tmp_path: Path) -> None:
        env_file = tmp_path / ".env"
        env_file.write_text(
            textwrap.dedent(
                """\
                ANGEL_ONE_API_KEY=key
                ANGEL_ONE_CLIENT_ID=12345
                ANGEL_ONE_PASSWORD=secret
                """
            )
        )
        with patch.object(readiness, "_env_file_path", return_value=env_file):
            assert readiness.is_configured() is True


class TestLauncher:
    def test_launch_configured_skips_wizard(self) -> None:
        with patch("alpha.gui.launcher.is_configured", return_value=True):
            with patch("alpha.gui.launcher._open_wizard") as mock_wizard:
                with patch("alpha.gui.launcher._launch_runtime") as mock_runtime:
                    code = launch(reconfigure=False)
                    assert code == 0
                    mock_runtime.assert_called_once()
                    mock_wizard.assert_not_called()

    def test_launch_unconfigured_opens_wizard(self) -> None:
        with patch("alpha.gui.launcher.is_configured", return_value=False):
            with patch("alpha.gui.launcher._open_wizard") as mock_wizard:
                with patch("alpha.gui.launcher._launch_runtime") as mock_runtime:
                    code = launch(reconfigure=False)
                    assert code == 0
                    mock_wizard.assert_called_once()
                    mock_runtime.assert_not_called()

    def test_launch_reconfigure_always_opens_wizard(self) -> None:
        with patch("alpha.gui.launcher.is_configured", return_value=True):
            with patch("alpha.gui.launcher._open_wizard") as mock_wizard:
                with patch("alpha.gui.launcher._launch_runtime") as mock_runtime:
                    code = launch(reconfigure=True)
                    assert code == 0
                    mock_wizard.assert_called_once()
                    mock_runtime.assert_not_called()

    def test_main_reconfigure_parser(self) -> None:
        from alpha.gui.launcher import _build_parser
        args = _build_parser().parse_args(["--reconfigure"])
        assert args.reconfigure is True
        args = _build_parser().parse_args([])
        assert args.reconfigure is False
