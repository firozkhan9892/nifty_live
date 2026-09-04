"""Telegram notification client.

Sends formatted messages to a Telegram chat via the Bot API.
Designed to be optional — missing or invalid config does not crash
the application when Telegram is disabled.
"""

from __future__ import annotations

import logging
from typing import Any

from alpha.infrastructure.config.models import TelegramConfig
from alpha.notifications.exceptions import TelegramConfigError, TelegramDeliveryError

logger = logging.getLogger(__name__)

_REQUEST_TIMEOUT_SECONDS: float = 10.0


class TelegramNotifier:
    """Sends notifications through a Telegram bot.

    Usage:
        config = TelegramConfig(enabled=True, bot_token="...", chat_id="...")
        notifier = TelegramNotifier(config)
        notifier.send_message("Hello from Project Alpha!")

    When disabled or misconfigured, all send methods are no-ops.
    """

    def __init__(self, config: TelegramConfig | None = None) -> None:
        self._config = config or TelegramConfig()
        self._session: Any | None = None

    @property
    def enabled(self) -> bool:
        """Whether the notifier will actually send messages."""
        return self._config.enabled and bool(self._config.bot_token) and bool(self._config.chat_id)

    def send_message(self, text: str) -> bool:
        """Send a plain text message to the configured chat.

        Args:
            text: The message text to send.

        Returns:
            True if sent (or no-op when disabled), False on delivery failure.

        Raises:
            TelegramConfigError: If config is invalid and notifier is enabled.
        """
        if not self.enabled:
            return True
        self._validate_config()
        return self._do_send(text)

    def send_signal_alert(self, text: str) -> bool:
        """Send a signal alert if enabled in config.

        Args:
            text: Pre-formatted signal alert text.

        Returns:
            True if sent or no-op.
        """
        if not self.enabled or not self._config.alert_on_signal:
            return True
        return self._do_send(text)

    def send_risk_decision_alert(self, text: str) -> bool:
        """Send a risk decision alert if enabled in config.

        Args:
            text: Pre-formatted risk decision alert text.

        Returns:
            True if sent or no-op.
        """
        if not self.enabled or not self._config.alert_on_risk_rejection:
            return True
        return self._do_send(text)

    def send_execution_alert(self, text: str) -> bool:
        """Send an execution alert if enabled in config.

        Args:
            text: Pre-formatted execution alert text.

        Returns:
            True if sent or no-op.
        """
        if not self.enabled or not self._config.alert_on_execution:
            return True
        return self._do_send(text)

    def send_portfolio_summary(self, text: str) -> bool:
        """Send a portfolio summary message.

        Args:
            text: Pre-formatted summary text.

        Returns:
            True if sent or no-op.
        """
        if not self.enabled:
            return True
        return self._do_send(text)

    def send_error_alert(self, text: str) -> bool:
        """Send an error alert if enabled in config.

        Args:
            text: Pre-formatted error alert text.

        Returns:
            True if sent or no-op.
        """
        if not self.enabled or not self._config.alert_on_error:
            return True
        return self._do_send(text)

    def _validate_config(self) -> None:
        """Validate that config has bot_token and chat_id.

        Raises:
            TelegramConfigError: If token or chat_id is empty.
        """
        if not self._config.bot_token:
            raise TelegramConfigError("bot_token is empty")
        if not self._config.chat_id:
            raise TelegramConfigError("chat_id is empty")

    def _do_send(self, text: str) -> bool:
        """Actually send via Telegram Bot API using urllib.

        Returns:
            True on success, False on failure.
        """
        try:
            import json
            import urllib.parse
            import urllib.request

            url = (
                f"https://api.telegram.org/bot{self._config.bot_token}/sendMessage"
            )
            payload = {
                "chat_id": self._config.chat_id,
                "text": text,
                "disable_web_page_preview": True,
            }
            data = urllib.parse.urlencode(payload).encode()
            req = urllib.request.Request(url, data=data, method="POST")
            req.add_header("Content-Type", "application/x-www-form-urlencoded")

            with urllib.request.urlopen(req, timeout=_REQUEST_TIMEOUT_SECONDS) as resp:
                if resp.status != 200:
                    logger.warning(
                        "Telegram API returned %s",
                        resp.status,
                        extra={"http_status": resp.status},
                    )
                    return False
                body = json.loads(resp.read().decode())
                if not body.get("ok"):
                    logger.warning("Telegram API returned ok=False")
                    return False
                return True

        except Exception as exc:
            logger.exception("Telegram send failed: %s", exc)
            raise TelegramDeliveryError(f"Failed to send Telegram message: {exc}") from exc
