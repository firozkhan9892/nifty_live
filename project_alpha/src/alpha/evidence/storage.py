"""Persistent JSONL evidence journal storage.

Signals are stored as one JSON line per ``SignalRecord`` in
date-partitioned files:
    data/analytics/evidence/YYYY-MM-DD.evidence.jsonl

This mirrors the existing analytics ``TradeStorage`` pattern (thread-safe
append, update-by-id, date-range query) so the journal shares one
persistence architecture with the rest of the platform.
"""

from __future__ import annotations

import datetime
import json
import logging
import threading
from pathlib import Path
from typing import Any

from alpha.common.utils import utc_now
from alpha.evidence.models import SignalOutcome, SignalRecord
from alpha.infrastructure.logging.app_logger import get_logger

logger = get_logger(__name__)

_DEFAULT_JOURNAL_DIR = "data/analytics/evidence"


class EvidenceStore:
    """JSONL-based signal lifecycle journal storage."""

    def __init__(self, journal_dir: str = _DEFAULT_JOURNAL_DIR) -> None:
        self._dir = Path(journal_dir)
        self._dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    # ------------------------------------------------------------------
    # Write
    # ------------------------------------------------------------------

    def save(self, record: SignalRecord) -> None:
        """Append a signal record to the appropriate date file."""
        date_str = record.timestamp.strftime("%Y-%m-%d")
        path = self._dir / f"{date_str}.evidence.jsonl"

        data = record.model_dump(mode="json")
        line = json.dumps(data, default=str, ensure_ascii=False)

        with self._lock:
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
                f.flush()

    def append_market_data(self, entry: dict[str, Any]) -> None:
        """Append a market-data evidence entry to the journal directory.

        Uses a distinct ``.market_data.jsonl`` suffix so these entries never
        collide with ``SignalRecord`` parsing in ``list_records``.
        """
        date_str = str(entry.get("timestamp", utc_now().isoformat()))[:10]
        path = self._dir / f"{date_str}.market_data.jsonl"
        line = json.dumps(entry, default=str, ensure_ascii=False)
        with self._lock:
            with open(path, "a", encoding="utf-8") as f:
                f.write(line + "\n")
                f.flush()

    def list_market_data(
        self,
        start: datetime.datetime | None = None,
        end: datetime.datetime | None = None,
        symbol: str | None = None,
        timeframe: str | None = None,
    ) -> list[dict[str, Any]]:
        """Return market-data evidence entries with optional filters."""
        from_date = start.strftime("%Y-%m-%d") if start else None
        to_date = end.strftime("%Y-%m-%d") if end else None
        entries: list[dict[str, Any]] = []
        for path in sorted(self._dir.glob("*.market_data.jsonl")):
            date_part = path.stem.replace(".market_data", "")
            if from_date and date_part < from_date:
                continue
            if to_date and date_part > to_date:
                continue
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except OSError:
                continue
            for line in lines:
                if not line.strip():
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue
                entries.append(data)
        if symbol:
            entries = [e for e in entries if e.get("instrument") == symbol]
        if timeframe:
            entries = [e for e in entries if e.get("timeframe") == timeframe]
        return entries

    def update(self, signal_id: str, updates: dict[str, Any]) -> bool:
        """Update an existing record in-place by signal_id.

        Returns True if the record was found and updated.
        """
        with self._lock:
            for path in sorted(self._dir.glob("*.evidence.jsonl"), reverse=True):
                try:
                    lines = path.read_text(encoding="utf-8").splitlines()
                except OSError:
                    continue
                updated = False
                new_lines = []
                for line in lines:
                    if not line.strip():
                        continue
                    try:
                        data = json.loads(line)
                    except json.JSONDecodeError:
                        new_lines.append(line)
                        continue
                    if data.get("signal_id") == signal_id:
                        data.update(updates)
                        updated = True
                    new_lines.append(json.dumps(data, default=str, ensure_ascii=False))
                if updated:
                    try:
                        path.write_text("\n".join(new_lines) + "\n", encoding="utf-8")
                    except OSError:
                        return False
                    return True
        return False

    # ------------------------------------------------------------------
    # Read
    # ------------------------------------------------------------------

    def get(self, signal_id: str) -> SignalRecord | None:
        """Return the record for a signal_id, or None."""
        for record in self.list_records():
            if record.signal_id == signal_id:
                return record
        return None

    def list_records(
        self,
        start: datetime.datetime | None = None,
        end: datetime.datetime | None = None,
        strategy: str | None = None,
        symbol: str | None = None,
        regime: str | None = None,
        outcome: str | None = None,
        direction: str | None = None,
        timeframe: str | None = None,
        rejected: bool | None = None,
        has_exit: bool | None = None,
    ) -> list[SignalRecord]:
        """List records with optional date, strategy, symbol, and stage filters."""
        from_date = start.strftime("%Y-%m-%d") if start else None
        to_date = end.strftime("%Y-%m-%d") if end else None

        records: list[SignalRecord] = []
        for path in sorted(self._dir.glob("*.evidence.jsonl")):
            date_part = path.stem.replace(".evidence", "")
            if from_date and date_part < from_date:
                continue
            if to_date and date_part > to_date:
                continue
            records.extend(self._load_file(path))

        if start:
            records = [r for r in records if r.timestamp is not None and r.timestamp >= start]
        if end:
            records = [r for r in records if r.timestamp is not None and r.timestamp <= end]
        if strategy:
            records = [r for r in records if r.strategy_id == strategy]
        if symbol:
            records = [r for r in records if r.symbol == symbol]
        if regime:
            records = [r for r in records if r.market_regime.value == regime]
        if outcome:
            records = [r for r in records if r.outcome.value == outcome]
        if direction:
            records = [r for r in records if r.direction.upper() == direction.upper()]
        if timeframe:
            records = [r for r in records if r.timeframe == timeframe]
        if rejected is not None:
            if rejected:
                records = [r for r in records if r.rejection_category.value != "unknown" or r.rejection_reason]
            else:
                records = [r for r in records if not (r.rejection_category.value != "unknown" or r.rejection_reason)]
        if has_exit is not None:
            records = [r for r in records if (r.exit_time is not None) == has_exit]
        return records

    def open_records(self) -> list[SignalRecord]:
        """Return records whose lifecycle is still open (no final outcome)."""
        return [
            r for r in self.list_records()
            if r.outcome == SignalOutcome.OPEN and not self._has_final(r)
        ]

    def load_date(self, date_str: str) -> list[SignalRecord]:
        """Load records for a specific date (YYYY-MM-DD)."""
        path = self._dir / f"{date_str}.evidence.jsonl"
        if not path.exists():
            return []
        return self._load_file(path)

    def count(self) -> int:
        """Count total stored signal records."""
        total = 0
        for path in self._dir.glob("*.evidence.jsonl"):
            try:
                total += sum(1 for line in path.read_text(encoding="utf-8").splitlines() if line.strip())
            except OSError:
                pass
        return total

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _has_final(record: SignalRecord) -> bool:
        return any(ev.stage.value == "final_outcome" for ev in record.lifecycle)

    def _load_file(self, path: Path) -> list[SignalRecord]:
        records: list[SignalRecord] = []
        try:
            for line in path.read_text(encoding="utf-8").splitlines():
                if not line.strip():
                    continue
                try:
                    data = json.loads(line)
                    records.append(SignalRecord.model_validate(data))
                except Exception as e:  # noqa: BLE001
                    logger.warning("Failed to load evidence line", path=str(path), error=str(e))
        except OSError:
            pass
        return records
