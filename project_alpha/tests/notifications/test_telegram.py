"""Tests for TelegramNotifier."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest

from alpha.infrastructure.config.models import TelegramConfig
from alpha.notifications.exceptions import TelegramConfigError, TelegramDeliveryError
from alpha.notifications.telegram import TelegramNotifier


class TestTelegramNotifierInit:
    def test_default_config_disabled(self) -> None:
        n = TelegramNotifier()
        assert n.enabled is False

    def test_enabled_only_with_token_and_chat_id(self) -> None:
        n = TelegramNotifier(TelegramConfig(enabled=True, bot_token="abc:123", chat_id="123"))
        assert n.enabled is True

    def test_enabled_but_no_token(self) -> None:
        n = TelegramNotifier(TelegramConfig(enabled=True, bot_token="", chat_id="123"))
        assert n.enabled is False

    def test_enabled_but_no_chat_id(self) -> None:
        n = TelegramNotifier(TelegramConfig(enabled=True, bot_token="abc:123", chat_id=""))
        assert n.enabled is False

    def test_disabled_even_with_token(self) -> None:
        n = TelegramNotifier(TelegramConfig(enabled=False, bot_token="abc:123", chat_id="123"))
        assert n.enabled is False


class TestDisabledNoop:
    """When Telegram is disabled, all methods are no-ops."""

    @pytest.fixture
    def notifier(self) -> TelegramNotifier:
        return TelegramNotifier()

    def test_send_message_returns_true(self, notifier: TelegramNotifier) -> None:
        assert notifier.send_message("test") is True

    def test_send_signal_alert_returns_true(self, notifier: TelegramNotifier) -> None:
        assert notifier.send_signal_alert("test") is True

    def test_send_risk_decision_alert_returns_true(self, notifier: TelegramNotifier) -> None:
        assert notifier.send_risk_decision_alert("test") is True

    def test_send_execution_alert_returns_true(self, notifier: TelegramNotifier) -> None:
        assert notifier.send_execution_alert("test") is True

    def test_send_portfolio_summary_returns_true(self, notifier: TelegramNotifier) -> None:
        assert notifier.send_portfolio_summary("test") is True

    def test_send_error_alert_returns_true(self, notifier: TelegramNotifier) -> None:
        assert notifier.send_error_alert("test") is True


class TestEnabledBehaviour:
    def test_send_message_success(self) -> None:
        n = TelegramNotifier(TelegramConfig(enabled=True, bot_token="abc:123", chat_id="123"))
        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = b'{"ok": true}'
            mock_urlopen.return_value.__enter__.return_value = mock_resp
            assert n.send_message("Hello") is True

    def test_send_message_api_failure(self) -> None:
        n = TelegramNotifier(TelegramConfig(enabled=True, bot_token="abc:123", chat_id="123"))
        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_resp = MagicMock()
            mock_resp.status = 400
            mock_resp.read.return_value = b'{"ok": false}'
            mock_urlopen.return_value.__enter__.return_value = mock_resp
            assert n.send_message("Hello") is False

    def test_send_message_raises_on_network_error(self) -> None:
        n = TelegramNotifier(TelegramConfig(enabled=True, bot_token="abc:123", chat_id="123"))
        with patch("urllib.request.urlopen", side_effect=ConnectionError("Timeout")):
            with pytest.raises(TelegramDeliveryError):
                n.send_message("Hello")

    def test_send_message_validates_config(self) -> None:
        n = TelegramNotifier(TelegramConfig(enabled=True, bot_token="", chat_id="123"))
        assert n.enabled is False  # empty token
        assert n.send_message("test") is True  # no-op

    def test_validate_config_raises_on_empty_token(self) -> None:
        n = TelegramNotifier(TelegramConfig(enabled=True, bot_token="", chat_id="123"))
        with pytest.raises(TelegramConfigError, match="bot_token"):
            n._validate_config()

    def test_validate_config_raises_on_empty_chat_id(self) -> None:
        n = TelegramNotifier(TelegramConfig(enabled=True, bot_token="abc:123", chat_id=""))
        with pytest.raises(TelegramConfigError, match="chat_id"):
            n._validate_config()

    def test_alert_on_signal_disabled(self) -> None:
        config = TelegramConfig(
            enabled=True, bot_token="abc:123", chat_id="123", alert_on_signal=False
        )
        n = TelegramNotifier(config)
        with patch("urllib.request.urlopen") as mock_urlopen:
            assert n.send_signal_alert("test") is True
            mock_urlopen.assert_not_called()

    def test_alert_on_risk_rejection_disabled(self) -> None:
        config = TelegramConfig(
            enabled=True,
            bot_token="abc:123",
            chat_id="123",
            alert_on_risk_rejection=False,
        )
        n = TelegramNotifier(config)
        with patch("urllib.request.urlopen") as mock_urlopen:
            assert n.send_risk_decision_alert("test") is True
            mock_urlopen.assert_not_called()

    def test_alert_on_execution_disabled(self) -> None:
        config = TelegramConfig(
            enabled=True,
            bot_token="abc:123",
            chat_id="123",
            alert_on_execution=False,
        )
        n = TelegramNotifier(config)
        with patch("urllib.request.urlopen") as mock_urlopen:
            assert n.send_execution_alert("test") is True
            mock_urlopen.assert_not_called()

    def test_alert_on_error_disabled(self) -> None:
        config = TelegramConfig(
            enabled=True,
            bot_token="abc:123",
            chat_id="123",
            alert_on_error=False,
        )
        n = TelegramNotifier(config)
        with patch("urllib.request.urlopen") as mock_urlopen:
            assert n.send_error_alert("test") is True
            mock_urlopen.assert_not_called()

    def test_portfolio_summary_always_sends_when_enabled(self) -> None:
        n = TelegramNotifier(TelegramConfig(enabled=True, bot_token="abc:123", chat_id="123"))
        with patch("urllib.request.urlopen") as mock_urlopen:
            mock_resp = MagicMock()
            mock_resp.status = 200
            mock_resp.read.return_value = b'{"ok": true}'
            mock_urlopen.return_value.__enter__.return_value = mock_resp
            assert n.send_portfolio_summary("summary") is True


class TestTokenSafety:
    def test_token_not_logged_in_exception(self) -> None:
        n = TelegramNotifier(TelegramConfig(enabled=True, bot_token="super_secret_42", chat_id="123"))
        with patch("urllib.request.urlopen", side_effect=ConnectionError("fail")):
            with pytest.raises(TelegramDeliveryError) as exc_info:
                n.send_message("Hi")
            # The error message should not contain the token
            assert "super_secret" not in str(exc_info.value)
