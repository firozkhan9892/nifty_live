import sys, os
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
os.environ.setdefault("ALPHA_CONFIG_PATH", "config/alpha.yaml")

from alpha.infrastructure.config.loader import load_config
from alpha.notifications.telegram import TelegramNotifier

config = load_config()
tg = config.notifications.telegram

print("=== TelegramConfig ===")
print(f"  enabled:       {tg.enabled!r} (type={type(tg.enabled).__name__})")
print(f"  bot_token:     {tg.bot_token!r} (len={len(tg.bot_token)})")
print(f"  chat_id:       {tg.chat_id!r} (len={len(tg.chat_id)})")

notifier = TelegramNotifier(tg)
print(f"\n=== TelegramNotifier ===")
print(f"  notifier.enabled: {notifier.enabled}")

print(f"\n=== Env vars ===")
print(f"  TELEGRAM_BOT_TOKEN: {os.environ.get('TELEGRAM_BOT_TOKEN', '<MISSING>')!r}")
print(f"  TELEGRAM_CHAT_ID:   {os.environ.get('TELEGRAM_CHAT_ID', '<MISSING>')!r}")
