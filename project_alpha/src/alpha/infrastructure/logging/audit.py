"""Immutable append-only audit logger for business-critical events.

Audit logs record only business-critical events:
    - Signal generated
    - Risk decision
    - Order submitted / filled / rejected
    - Position opened / closed
    - Kill switch activated

Invariants:
    - Audit logs are NEVER modified, deleted, or truncated by the application
    - Files are opened in append mode only
    - Each entry is a single JSON line (JSONL format)
    - Application logs and audit logs share request_id and run_id for correlation
    - Audit log entries are immutable after writing

Performance notes:
    - The file handle is kept open across writes to avoid per-call open/close overhead.
    - fsync is called on every write in production to guarantee immutability.
    - sync_every_write=False skips fsync for backtesting (faster, slightly less safe).
"""

from __future__ import annotations

import datetime
import json
import os
from pathlib import Path
from typing import Any, TextIO

from alpha.common.errors import AuditLogError
from alpha.common.utils import format_timestamp


class AuditLogger:
    """Immutable append-only JSONL audit logger.

    Writes to: logs/audit/{date}.audit.log

    Usage:
        audit = AuditLogger(run_id="20240101_RUN_abc123")
        audit.record("signal_generated", signal_id="...", strategy_id="trend_v1", ...)
        audit.record("order_submitted", order_id="ORD-001", ...)
    """

    def __init__(
        self,
        run_id: str = "",
        audit_dir: str = "logs/audit",
        sync_every_write: bool = True,
    ) -> None:
        self._audit_dir = Path(audit_dir)
        self._run_id = run_id
        self._sync_every_write = sync_every_write
        self._file_handle: TextIO | None = None

        # Ensure audit directory exists
        try:
            self._audit_dir.mkdir(parents=True, exist_ok=True)
        except OSError as e:
            raise AuditLogError(f"Cannot create audit directory '{audit_dir}': {e}") from e

        # Open the initial log file
        self._file_path = self._resolve_file_path()
        self._open_file()

    def _open_file(self) -> None:
        """Open (or reopen) the audit log file for appending."""
        try:
            self._file_handle = open(self._file_path, "a", encoding="utf-8")
        except OSError as e:
            raise AuditLogError(f"Cannot open audit log '{self._file_path}': {e}") from e

    def _close_file(self) -> None:
        """Close the current audit log file handle, if open."""
        if self._file_handle is not None:
            try:
                self._file_handle.close()
            except OSError:
                pass
            self._file_handle = None

    def _resolve_file_path(self) -> Path:
        """Return the audit log file path for today's date."""
        date_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")
        return self._audit_dir / f"{date_str}.audit.log"

    def _ensure_file_open(self) -> None:
        """Reopen the file if the date has rolled over (new day = new file)."""
        current_path = self._resolve_file_path()
        if current_path != self._file_path:
            self._close_file()
            self._file_path = current_path
            self._open_file()
        elif self._file_handle is None:
            self._open_file()

    def record(
        self,
        event_type: str,
        request_id: str = "",
        **fields: Any,
    ) -> None:
        """Append a single audit log entry.

        Args:
            event_type: Machine-readable event name (e.g. 'signal_generated').
            request_id: Correlation identifier linking to application logs.
            **fields: Arbitrary key-value pairs describing the event.

        Raises:
            AuditLogError: If the write fails.
        """
        entry = {
            "timestamp": format_timestamp(),
            "event_type": event_type,
            "run_id": self._run_id,
            "request_id": request_id,
            **fields,
        }

        line = json.dumps(entry, default=str, ensure_ascii=False) + "\n"

        self._ensure_file_open()
        assert self._file_handle is not None
        try:
            self._file_handle.write(line)
            self._file_handle.flush()
            if self._sync_every_write:
                os.fsync(self._file_handle.fileno())
        except OSError as e:
            raise AuditLogError(f"Failed to write audit log entry: {e}") from e

    def close(self) -> None:
        """Close the audit log file. Call on shutdown for clean teardown."""
        self._close_file()

    @property
    def current_log_path(self) -> Path:
        """Return the path to the current audit log file."""
        return self._file_path

    def read_entries(self, date_str: str | None = None) -> list[dict[str, Any]]:
        """Read all audit log entries for a given date.

        Args:
            date_str: Date in 'YYYY-MM-DD' format. Defaults to today.

        Returns:
            List of parsed JSON entries.

        Raises:
            AuditLogError: If the file cannot be read.
        """
        if date_str is None:
            date_str = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d")

        file_path = self._audit_dir / f"{date_str}.audit.log"
        if not file_path.exists():
            return []

        entries: list[dict[str, Any]] = []
        try:
            with open(file_path, encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if line:
                        entries.append(json.loads(line))
        except OSError as e:
            raise AuditLogError(f"Failed to read audit log '{file_path}': {e}") from e
        except json.JSONDecodeError as e:
            raise AuditLogError(f"Corrupt audit log entry in '{file_path}': {e}") from e

        return entries
