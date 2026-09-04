from __future__ import annotations

import datetime
from dataclasses import dataclass


@dataclass
class RuntimeState:
    """Tracks runtime status and statistics across cycles."""

    current_cycle: int = 0
    start_time: datetime.datetime | None = None
    market_status: str = "stopped"
    signals_generated: int = 0
    signals_rejected: int = 0
    signals_risk_rejected: int = 0
    market_data_blocks: int = 0
    orders_placed: int = 0
    positions_opened: int = 0
    positions_closed: int = 0
    mtm_updates: int = 0
    errors: int = 0
    telegram_messages_sent: int = 0
    is_running: bool = False

    def reset(self) -> None:
        self.current_cycle = 0
        self.start_time = None
        self.market_status = "stopped"
        self.signals_generated = 0
        self.signals_rejected = 0
        self.signals_risk_rejected = 0
        self.market_data_blocks = 0
        self.orders_placed = 0
        self.positions_opened = 0
        self.positions_closed = 0
        self.mtm_updates = 0
        self.errors = 0
        self.telegram_messages_sent = 0
        self.is_running = False

    def to_dict(self) -> dict:
        return {
            "current_cycle": self.current_cycle,
            "start_time": self.start_time.isoformat() if self.start_time else None,
            "market_status": self.market_status,
            "signals_generated": self.signals_generated,
            "signals_rejected": self.signals_rejected,
            "signals_risk_rejected": self.signals_risk_rejected,
            "market_data_blocks": self.market_data_blocks,
            "orders_placed": self.orders_placed,
            "positions_opened": self.positions_opened,
            "positions_closed": self.positions_closed,
            "mtm_updates": self.mtm_updates,
            "errors": self.errors,
            "telegram_messages_sent": self.telegram_messages_sent,
            "is_running": self.is_running,
        }
