"""Tests for the immutable audit logger."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from alpha.common.errors import AuditLogError
from alpha.infrastructure.logging.audit import AuditLogger


class TestAuditLogger:
    """AuditLogger creation and invariants."""

    def test_creates_audit_directory(self, tmp_audit_dir: Path) -> None:
        logger = AuditLogger(run_id="test_run", audit_dir=str(tmp_audit_dir))
        assert logger.current_log_path.exists()

    def test_file_is_jsonl(self, tmp_audit_dir: Path) -> None:
        logger = AuditLogger(run_id="test_run", audit_dir=str(tmp_audit_dir))
        logger.record("test_event", request_id="REQ_001", key="value")
        content = logger.current_log_path.read_text(encoding="utf-8")
        assert content.endswith("\n")  # JSONL ends with newline
        entry = json.loads(content.strip())
        assert entry["event_type"] == "test_event"
        assert entry["key"] == "value"

    def test_multiple_entries_are_appended(self, tmp_audit_dir: Path) -> None:
        logger = AuditLogger(run_id="test_run", audit_dir=str(tmp_audit_dir))
        logger.record("event_a", request_id="REQ_001")
        logger.record("event_b", request_id="REQ_002")

        entries = logger.read_entries()
        assert len(entries) == 2
        assert entries[0]["event_type"] == "event_a"
        assert entries[1]["event_type"] == "event_b"

    def test_entries_have_timestamp_and_run_id(self, tmp_audit_dir: Path) -> None:
        logger = AuditLogger(run_id="RUN_001", audit_dir=str(tmp_audit_dir))
        logger.record("test_event", request_id="REQ_001")

        entries = logger.read_entries()
        assert entries[0]["timestamp"] is not None
        assert entries[0]["run_id"] == "RUN_001"
        assert entries[0]["request_id"] == "REQ_001"

    def test_shared_request_id_for_correlation(self, tmp_audit_dir: Path) -> None:
        """Multiple events with the same request_id should be correlated."""
        logger = AuditLogger(run_id="RUN_001", audit_dir=str(tmp_audit_dir))
        request_id = "REQ_CORR_001"
        logger.record("signal_generated", request_id=request_id, strategy="trend_v1")
        logger.record("risk_decision", request_id=request_id, decision="APPROVED")

        entries = logger.read_entries()
        for entry in entries:
            assert entry["request_id"] == request_id

    def test_read_entries_for_date(self, tmp_audit_dir: Path) -> None:
        logger = AuditLogger(run_id="test", audit_dir=str(tmp_audit_dir))
        logger.record("event", request_id="REQ_001")
        entries = logger.read_entries()
        assert len(entries) > 0

    def test_read_entries_for_nonexistent_date(self, tmp_audit_dir: Path) -> None:
        logger = AuditLogger(run_id="test", audit_dir=str(tmp_audit_dir))
        entries = logger.read_entries(date_str="2099-01-01")
        assert entries == []

    def test_record_without_request_id(self, tmp_audit_dir: Path) -> None:
        """request_id should default to empty string."""
        logger = AuditLogger(run_id="test", audit_dir=str(tmp_audit_dir))
        logger.record("test_event")
        entries = logger.read_entries()
        assert entries[0]["request_id"] == ""

    def test_invalid_directory_raises_error(self, tmp_path: Path) -> None:
        """Creating an audit logger when the path is a file (not a dir) should raise."""
        # Create a file where the audit dir would be
        file_path = tmp_path / "audit"
        file_path.write_text("not a directory", encoding="utf-8")
        with pytest.raises(AuditLogError):
            AuditLogger(audit_dir=str(file_path))
