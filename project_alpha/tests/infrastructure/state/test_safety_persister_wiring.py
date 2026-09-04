"""Tests for wiring SafetyStatePersister into the runtime lifecycle.

Covers the PHASE-1 acceptance criteria:

A. Wiring — bootstrap builds the persister and registers on_change callbacks.
B. State change — risk/portfolio mutations trigger persistence.
C. Restart — persisted state survives a new runtime and is restored.
D. Failure — persistence failure is surfaced; corrupt state stays fail-closed.
E. Duplicate writes — unchanged state does not thrash the disk.
F. Regression — run via the full suite (pytest).
"""

from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import MagicMock

import pytest

from alpha.cli.bootstrap import (
    SafetyStatePersister,
    StateStore,
    initialize_application,
    reset_shared_context,
)
from alpha.infrastructure.state.errors import StateCorruptionError
from alpha.infrastructure.state.persister import SafetyStatePersister as _Persister
from alpha.portfolio.models import Trade, TradeSide


@pytest.fixture(autouse=True)
def _reset_shared_context():
    reset_shared_context()
    yield
    reset_shared_context()


def _config_with_state_dir(tmp_path: Path):
    from alpha.infrastructure.config.models import AlphaConfig

    config = AlphaConfig()
    config.state.state_dir = str(tmp_path)
    return config


# ---------------------------------------------------------------------------
# A. Wiring
# ---------------------------------------------------------------------------

class TestWiring:
    def test_bootstrap_creates_safety_persister(self, tmp_path) -> None:
        config = _config_with_state_dir(tmp_path)
        ctx = initialize_application(config)
        assert ctx.safety_persister is not None
        assert isinstance(ctx.safety_persister, SafetyStatePersister)

    def test_portfolio_callback_registered(self, tmp_path) -> None:
        config = _config_with_state_dir(tmp_path)
        ctx = initialize_application(config)
        assert ctx.portfolio_service is not None
        assert callable(ctx.portfolio_service._on_change)

    def test_risk_callback_registered(self, tmp_path) -> None:
        config = _config_with_state_dir(tmp_path)
        ctx = initialize_application(config)
        assert ctx.risk_engine is not None
        assert callable(ctx.risk_engine._on_change)

    def test_callback_persists(self, tmp_path) -> None:
        config = _config_with_state_dir(tmp_path)
        ctx = initialize_application(config)
        # Firing the registered callback must write the snapshot.
        ctx.portfolio_service._on_change()
        assert StateStore(str(tmp_path)).exists()


# ---------------------------------------------------------------------------
# B. State change triggers persistence
# ---------------------------------------------------------------------------

class TestStateChange:
    def test_risk_change_persists_kill_switch(self, tmp_path) -> None:
        config = _config_with_state_dir(tmp_path)
        ctx = initialize_application(config)
        ctx.risk_engine._kill_switch_rule.activate("audit-test")
        ctx.risk_engine._on_change()

        store = StateStore(str(tmp_path))
        assert store.exists()
        snap = store.load()
        assert snap.risk.kill_switch_active is True
        assert snap.risk.kill_switch_reason == "manual: audit-test"

    def test_portfolio_trade_persists(self, tmp_path) -> None:
        config = _config_with_state_dir(tmp_path)
        ctx = initialize_application(config)
        trade = Trade(
            instrument="NIFTY",
            side=TradeSide.BUY,
            quantity=10,
            price=100.0,
            strategy_id="s1",
        )
        ctx.portfolio_service.process_trade(trade)
        store = StateStore(str(tmp_path))
        assert store.exists()
        snap = store.load()
        assert any(p.instrument == "NIFTY" for p in snap.portfolio.positions.values())


# ---------------------------------------------------------------------------
# C. Restart recovery
# ---------------------------------------------------------------------------

class TestRestart:
    def test_persisted_state_restored_on_new_runtime(self, tmp_path) -> None:
        config = _config_with_state_dir(tmp_path)
        ctx1 = initialize_application(config)
        ctx1.risk_engine._kill_switch_rule.activate("restart-test")
        ctx1.risk_engine._on_change()
        assert StateStore(str(tmp_path)).exists()

        # Simulate process restart: new bootstrap against the same state dir.
        reset_shared_context()
        ctx2 = initialize_application(_config_with_state_dir(tmp_path))
        assert ctx2.risk_engine._kill_switch_rule.is_active is True

    def test_fresh_start_without_snapshot_is_tolerated(self, tmp_path) -> None:
        config = _config_with_state_dir(tmp_path)
        ctx = initialize_application(config)  # no prior snapshot file
        assert ctx.safety_persister is not None


# ---------------------------------------------------------------------------
# D. Failure handling
# ---------------------------------------------------------------------------

class TestFailure:
    def test_corrupt_state_is_fail_closed(self, tmp_path) -> None:
        config = _config_with_state_dir(tmp_path)
        (tmp_path / "safety_state.json").write_text(
            "{ this is not valid json", encoding="utf-8"
        )
        with pytest.raises(StateCorruptionError):
            initialize_application(config)

    async def test_persistence_failure_returns_false(self, tmp_path) -> None:
        store = StateStore(str(tmp_path))
        persister = _Persister(store, portfolio_service=None, risk_engine=None)
        # Force the atomic save to fail; persist() must surface (return False)
        # rather than raise into the caller.
        persister._state_store.save = MagicMock(side_effect=OSError("disk full"))
        ok = await persister.persist()
        assert ok is False


# ---------------------------------------------------------------------------
# E. Duplicate-write dedupe
# ---------------------------------------------------------------------------

class TestDuplicateWrites:
    async def test_unchanged_state_writes_once(self, tmp_path) -> None:
        store = StateStore(str(tmp_path))
        persister = _Persister(store, portfolio_service=None, risk_engine=None)
        save = MagicMock(wraps=store.save)
        persister._state_store.save = save

        assert await persister.persist() is True
        assert await persister.persist() is True  # unchanged -> deduped
        # Exactly one physical write.
        assert save.call_count == 1

    async def test_changed_state_writes_again(self, tmp_path) -> None:
        store = StateStore(str(tmp_path))
        persister = _Persister(store, portfolio_service=None, risk_engine=None)
        save = MagicMock(wraps=store.save)
        persister._state_store.save = save

        assert await persister.persist() is True
        # Rebuild snapshot with a different signature by toggling broker positions.
        persister._broker = MagicMock()
        persister._broker.export_positions.return_value = [
            MagicMock(instrument="NIFTY", side=TradeSide.BUY, quantity=5, avg_entry_price=99.0)
        ]
        assert await persister.persist() is True
        assert save.call_count == 2


# ---------------------------------------------------------------------------
# Helpers sanity
# ---------------------------------------------------------------------------

async def test_snapshot_roundtrip(tmp_path) -> None:
    """Sanity: a written snapshot reloads without corruption."""
    store = StateStore(str(tmp_path))
    persister = _Persister(store, portfolio_service=None, risk_engine=None)
    assert await persister.persist() is True
    loaded = store.load()
    assert loaded.version == 1
    assert json.loads(loaded.model_dump_json())
