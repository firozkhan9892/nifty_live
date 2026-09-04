"""Persistent JSONL trade storage.

Trades are stored as one JSON line per record in date-partitioned files:
    data/analytics/trades/YYYY-MM-DD.trades.jsonl

Supports filtering by date range, strategy, and symbol.
"""

from __future__ import annotations

import json
import logging
import os
import threading
from pathlib import Path
from typing import Any

from alpha.analytics.models import TradeRecord

logger = logging.getLogger(__name__)

_DEFAULT_TRADE_DIR = "data/analytics/trades"


class TradeStorage:
    """JSONL-based trade record storage."""

    def __init__(self, trade_dir: str = _DEFAULT_TRADE_DIR) -> None:
        self._dir = Path(trade_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def record(self, record: TradeRecord) -> None:
        """Append a trade record to the appropriate date file."""
        self.save_trade(record)

    def save_trade(self, record: TradeRecord) -> None:
        """Append a trade record to the appropriate date file."""
        ts = record.entry_time
        if ts is None:
            from alpha.common.utils import utc_now
            ts = utc_now()
        date_str = ts.strftime("%Y-%m-%d")
        path = self._dir / f"{date_str}.trades.jsonl"

        data = record.model_dump(mode="json")
        line = json.dumps(data, default=str, ensure_ascii=False)

        with self._lock:
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
                f.flush()

    def update_record(self, trade_id: str, updates: dict[str, Any]) -> bool:
        """Update an existing record in-place by trade_id.

        Returns True if the record was found and updated.
        """
        with self._lock:
            for path in sorted(self._dir.glob("*.trades.jsonl"), reverse=True):
                lines = path.read_text(encoding="utf-8").splitlines()
                updated = False
                new_lines = []
                for line in lines:
                    if not line.strip():
                        continue
                    data = json.loads(line)
                    if data.get("trade_id") == trade_id:
                        data.update(updates)
                        updated = True
                    new_lines.append(json.dumps(data, default=str, ensure_ascii=False))
                if updated:
                    path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
                    return True
        return False

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def load_all(self) -> list[TradeRecord]:
        """Load all trade records from all date files."""
        return self.list_trades()

    def list_trades(
        self,
        start: "datetime.datetime | None" = None,
        end: "datetime.datetime | None" = None,
        strategy: str | None = None,
        symbol: str | None = None,
    ) -> list[TradeRecord]:
        """List trades with optional date, strategy, and symbol filters."""
        import datetime as _dt

        records: list[TradeRecord] = []
        from_date = start.strftime("%Y-%m-%d") if start else None
        to_date = end.strftime("%Y-%m-%d") if end else None

        for path in sorted(self._dir.glob("*.trades.jsonl")):
            date_part = path.stem.replace(".trades", "")
            if from_date and date_part < from_date:
                continue
            if to_date and date_part > to_date:
                continue
            records.extend(self._load_file(path))

        if strategy:
            records = [r for r in records if r.strategy == strategy]
        if symbol:
            records = [r for r in records if r.symbol == symbol]
        return records

    def load_date(self, date_str: str) -> list[TradeRecord]:
        """Load trades for a specific date (YYYY-MM-DD)."""
        path = self._dir / f"{date_str}.trades.jsonl"
        if not path.exists():
            return []
        return self._load_file(path)

    def load_range(
        self,
        from_date: str | None = None,
        to_date: str | None = None,
    ) -> list[TradeRecord]:
        """Load trades within a date range (inclusive).

        Args:
            from_date: Start date as YYYY-MM-DD (None = earliest).
            to_date: End date as YYYY-MM-DD (None = latest).
        """
        records: list[TradeRecord] = []
        for path in sorted(self._dir.glob("*.trades.jsonl")):
            date_part = path.stem.replace(".trades", "")
            if from_date and date_part < from_date:
                continue
            if to_date and date_part > to_date:
                continue
            records.extend(self._load_file(path))
        return records

    def filter_records(
        self,
        records: list[TradeRecord] | None = None,
        strategy: str | None = None,
        symbol: str | None = None,
    ) -> list[TradeRecord]:
        """Filter records by strategy and/or symbol."""
        if records is None:
            records = self.load_all()
        result = records
        if strategy:
            result = [r for r in result if r.strategy == strategy]
        if symbol:
            result = [r for r in result if r.symbol == symbol]
        return result

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _load_file(self, path: Path) -> list[TradeRecord]:
        records: list[TradeRecord] = []
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                data = json.loads(line)
                records.append(TradeRecord.model_validate(data))
        except Exception as e:
            logger.warning("Failed to load trade file %s: %s", path, e)
        return records

    def count(self) -> int:
        """Count total stored trade records."""
        total = 0
        for path in self._dir.glob("*.trades.jsonl"):
            try:
                total += sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
            except Exception:
                pass
        return total
