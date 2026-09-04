"""Tests for shared utility functions."""

import datetime
import re

from alpha.common.utils import (
    format_timestamp,
    generate_request_id,
    generate_run_id,
    generate_uuid,
    utc_now,
)


def test_generate_uuid_returns_string() -> None:
    """UUID should be a 32-character hex string."""
    uuid_val = generate_uuid()
    assert isinstance(uuid_val, str)
    assert len(uuid_val) == 32
    assert uuid_val.isalnum()


def test_generate_uuid_is_unique() -> None:
    """Consecutive UUIDs should be different."""
    uuids = {generate_uuid() for _ in range(100)}
    assert len(uuids) == 100


def test_utc_now_returns_aware_datetime() -> None:
    """utc_now should return a timezone-aware datetime in UTC."""
    dt = utc_now()
    assert isinstance(dt, datetime.datetime)
    assert dt.tzinfo is not None
    assert dt.tzinfo.utcoffset(dt) == datetime.timedelta(0)


def test_utc_now_is_recent() -> None:
    """utc_now should return a time within the last 5 seconds."""
    dt = utc_now()
    now = datetime.datetime.now(datetime.timezone.utc)
    assert (now - dt).total_seconds() < 5


def test_generate_run_id_format() -> None:
    """Run ID should follow YYYYMMDD_RUN_<hex> format."""
    run_id = generate_run_id()
    pattern = r"^\d{8}_RUN_[a-f0-9]{8}$"
    assert re.match(pattern, run_id), f"Run ID '{run_id}' does not match pattern"


def test_generate_request_id_format() -> None:
    """Request ID should follow REQ_<hex> format."""
    req_id = generate_request_id()
    pattern = r"^REQ_[a-f0-9]{16}$"
    assert re.match(pattern, req_id), f"Request ID '{req_id}' does not match pattern"


def test_format_timestamp_default() -> None:
    """format_timestamp with no args should return an ISO 8601 UTC string."""
    ts = format_timestamp()
    assert ts.endswith("Z")
    assert "T" in ts


def test_format_timestamp_with_dt() -> None:
    """format_timestamp should format a given datetime correctly."""
    dt = datetime.datetime(2024, 1, 15, 9, 30, 0, 123456, tzinfo=datetime.timezone.utc)
    ts = format_timestamp(dt)
    assert ts == "2024-01-15T09:30:00.123456Z"
