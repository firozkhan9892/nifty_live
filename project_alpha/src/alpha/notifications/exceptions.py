"""Notification-specific exceptions."""

from alpha.common.errors import NotificationError


class TelegramConfigError(NotificationError):
    """Telegram configuration is missing or invalid."""


class TelegramDeliveryError(NotificationError):
    """Failed to deliver a Telegram message."""
