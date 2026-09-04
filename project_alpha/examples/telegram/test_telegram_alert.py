"""Demo script: send a test Telegram alert.

Usage:
    set TELEGRAM_BOT_TOKEN=your_bot_token
    set TELEGRAM_CHAT_ID=your_chat_id
    python examples/telegram/test_telegram_alert.py
"""

import os
import sys

from alpha.infrastructure.config.models import TelegramConfig
from alpha.notifications.telegram import TelegramNotifier


def main() -> int:
    bot_token = os.environ.get("TELEGRAM_BOT_TOKEN", "")
    chat_id = os.environ.get("TELEGRAM_CHAT_ID", "")

    if not bot_token or not chat_id:
        print("Error: TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID must be set.", file=sys.stderr)
        return 1

    config = TelegramConfig(enabled=True, bot_token=bot_token, chat_id=chat_id)
    notifier = TelegramNotifier(config)

    print("Sending test message...")
    success = notifier.send_message("Project Alpha Telegram test successful \u2705")
    if success:
        print("Test message sent successfully.")
        return 0
    else:
        print("Failed to send test message.", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
