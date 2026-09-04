"""Standalone Telegram connectivity test for Project Alpha.

Sends one test message to the configured chat using the existing
Telegram notifier. No strategy, confidence, or market data involved.

Usage:
    python scripts/test_telegram.py
"""

import sys
import os
import traceback
import datetime

# Ensure src is on the path
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "src"))
os.environ.setdefault("ALPHA_CONFIG_PATH", "config/alpha.yaml")

from alpha.infrastructure.config.loader import load_config
from alpha.notifications.telegram import TelegramNotifier


def main() -> int:
    print("Loading config...")
    config = load_config()
    tg = config.notifications.telegram

    print(f"  bot_token: {tg.bot_token[:8]}...{tg.bot_token[-4:]}" if len(tg.bot_token) > 12 else f"  bot_token: {tg.bot_token}")
    print(f"  chat_id:   {tg.chat_id}")
    print(f"  enabled:   {tg.enabled}")

    notifier = TelegramNotifier(tg)
    print(f"  notifier.enabled: {notifier.enabled}")

    if not notifier.enabled:
        print("\nERROR:Notifier is not enabled. Check config/alpha.yaml and .env")
        return 1

    # Build test message
    ist = datetime.datetime.now(datetime.timezone(datetime.timedelta(hours=5, minutes=30)))
    timestamp = ist.strftime("%Y-%m-%d %H:%M:%S IST")

    message = (
        "\U0001f9ea Project Alpha Test\n"
        "\n"
        "Telegram connection successful.\n"
        "\n"
        f"Time: {timestamp}"
    )

    print(f"\nSending test message...")
    try:
        result = notifier.send_message(message)
        if result:
            print("Message sent successfully.")
            return 0
        else:
            print("Message send returned False (no exception).")
            return 1
    except Exception as e:
        print(f"\nERROR: Send failed with exception:")
        print(f"  Exception: {e}")
        print(f"  Type: {type(e).__name__}")
        print()
        traceback.print_exc()

        # If it's a TelegramDeliveryError, try to extract HTTP details
        if hasattr(e, "__cause__") and e.__cause__:
            cause = e.__cause__
            if hasattr(cause, "code"):
                print(f"\n  HTTP Status: {cause.code}")
            if hasattr(cause, "read"):
                try:
                    body = cause.read().decode()
                    print(f"  API Response: {body}")
                except Exception:
                    pass

        return 1


if __name__ == "__main__":
    sys.exit(main())
