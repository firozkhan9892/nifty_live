"""Tests for StateStore — P0-6 persistent safety state (atomic write + fail-closed load)."""

import json
import tempfile
from pathlib import Path

import pytest

from alpha.infrastructure.state.errors import StateCorruptionError
from alpha.infrastructure.state.snapshot import (
    BrokerPositionState,
    ReconcileState,
    RiskState,
    SafetyStateSnapshot,
)
from alpha.infrastructure.state.store import StateStore, atomic_write_text
from alpha.portfolio.models import Portfolio, TradeSide


def _minimal_portfolio():
    return Portfolio()


class _TmpDir:
    """Lightweight tmpdir fixture for StateStore (tmp_path fixture works too)."""

    def __init__(self):
        self.path = Path(tempfile.mkdtemp())

    def __enter__(self):
        return self.path

    def __exit__(self, *exc):
        for f in self.path.rglob("*"):
            f.unlink(missing_ok=True)
        self.path.rmdir()


def test_state_store_save_and_load_roundtrip(tmp_path):
    store = StateStore(tmp_path)
    snap = SafetyStateSnapshot(
        version=1,
        portfolio=_minimal_portfolio(),
        risk=RiskState(kill_switch_active=True, kill_switch_reason="test"),
    )
    store.save(snap)
    loaded = store.load()
    assert loaded.version == 1
    assert loaded.risk.kill_switch_active is True
    assert loaded.risk.kill_switch_reason == "test"
    assert loaded.broker_positions == []
    assert loaded.reconciliation.last_status == ""


def test_state_store_atomic_write_prevents_partial_file(tmp_path):
    store = StateStore(tmp_path)
    snap = SafetyStateSnapshot(
        portfolio=_minimal_portfolio()
    )
    store.save(snap)
    # No temp files should remain
    temp_files = list(tmp_path.glob("*.tmp"))
    assert temp_files == []


def test_state_store_load_missing_raises(tmp_path):
    store = StateStore(tmp_path)
    with pytest.raises(StateCorruptionError, match="Safety state snapshot not found"):
        store.load()


def test_state_store_load_invalid_json_raises(tmp_path):
    store = StateStore(tmp_path)
    (tmp_path / "safety_state.json").write_text("{not json", encoding="utf-8")
    with pytest.raises(StateCorruptionError, match="not valid JSON"):
        store.load()


def test_state_store_load_non_object_raises(tmp_path):
    store = StateStore(tmp_path)
    (tmp_path / "safety_state.json").write_text("[1, 2, 3]", encoding="utf-8")
    with pytest.raises(StateCorruptionError, match="top-level value must be an object"):
        store.load()


def test_state_store_load_wrong_version_raises(tmp_path):
    store = StateStore(tmp_path)
    (tmp_path / "safety_state.json").write_text(
        json.dumps({"version": 2}), encoding="utf-8"
    )
    with pytest.raises(StateCorruptionError, match="unsupported snapshot version"):
        store.load()


def test_state_store_load_missing_required_section_raises(tmp_path):
    store = StateStore(tmp_path)
    (tmp_path / "safety_state.json").write_text(
        json.dumps({"version": 1, "portfolio": {}}), encoding="utf-8"
    )
    with pytest.raises(StateCorruptionError, match="missing required section 'risk'"):
        store.load()


def test_state_store_load_invalid_payload_raises(tmp_path):
    store = StateStore(tmp_path)
    (tmp_path / "safety_state.json").write_text(
        json.dumps({"version": 1, "portfolio": "bad", "risk": {}}), encoding="utf-8"
    )
    with pytest.raises(StateCorruptionError, match="invalid snapshot payload"):
        store.load()


def test_atomic_write_text_cleans_temp_on_failure(tmp_path):
    """atomic_write_text must clean temp file on any exception."""
    dest = tmp_path / "out.txt"
    # Mock os.replace to fail; temp file should be cleaned up
    import os
    original_replace = os.replace

    def fail_replace(src, dst):
        raise OSError("simulated disk full")

    try:
        os.replace = fail_replace
        with pytest.raises(OSError, match="simulated disk full"):
            atomic_write_text(dest, "content")
    finally:
        os.replace = original_replace
    temp_files = list(tmp_path.glob("*.tmp"))
    assert temp_files == []


def test_state_store_load_with_broker_positions_and_reconcile(tmp_path):
    store = StateStore(tmp_path)
    snap = SafetyStateSnapshot(
        portfolio=_minimal_portfolio(),
        risk=RiskState(),
        broker_positions=[
            BrokerPositionState(
                instrument="NIFTY", side=TradeSide.BUY, quantity=10, avg_entry_price=19500.0
            )
        ],
        reconciliation=ReconcileState(
            last_status="ok",
            resolution_status="ok",
            instruments_checked=["NIFTY"],
        ),
    )
    store.save(snap)
    loaded = store.load()
    assert len(loaded.broker_positions) == 1
    assert loaded.broker_positions[0].instrument == "NIFTY"
    assert loaded.reconciliation.resolution_status == "ok"