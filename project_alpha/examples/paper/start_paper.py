"""Sample paper trading startup script.

Run:
    uv run python examples/paper/start_paper.py
"""

from __future__ import annotations

import logging

from alpha.cli.bootstrap import initialize_application
from alpha.infrastructure.config.loader import load_config

logging.basicConfig(level=logging.INFO)


def main() -> None:
    """Start paper trading with default configuration."""
    print("Loading configuration...")
    config = load_config(mode="paper")

    print("Initializing application components...")
    ctx = initialize_application(config)

    print(f"Event bus subscribers: {ctx.event_bus.subscriber_count()}")
    print(f"Telegram: {'enabled' if ctx.notifier.enabled else 'disabled'}")
    print("Paper trading system ready.")
    print("Use the EventBus to publish SignalEvent for paper trading.")


if __name__ == "__main__":
    main()
