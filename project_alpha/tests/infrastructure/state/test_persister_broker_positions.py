"""Regression tests for async broker-position persistence (Phase 1 fix).

Covers the correction to ``SafetyStatePersister`` so that the broker's
async ``export_positions()`` is properly awaited (no unawaited-coroutine
RuntimeWarning) and paper broker positions actually land in the persisted
snapshot / recovery state.

These tests stay within the safety-persistence scope only — they do not touch
strategy, ML, risk thresholds, order management, broker routing, live-trading
settings, the API, or the dashboard.
"""

from __future__ import annotations

import asyncio
import warnings

from alpha.execution.paper_broker import PaperBrokerAdapter
from alpha.infrastructure.state.persister import SafetyStatePersister
from alpha.infrastructure.state.store import StateStore
from alpha.portfolio.models import TradeSide


def _paper_broker_with_position() -> PaperBrokerAdapter:
    broker = PaperBrokerAdapter(market_price=19500.0)
    # Deterministically seed one open position in the simulated broker book.
    broker._apply_fill("NIFTY", "BUY", 10, 100.0)
    return broker


async def test_async_export_positions_is_awaited_and_persisted(tmp_path) -> None:
    broker = _paper_broker_with_position()
    store = StateStore(str(tmp_path))
    persister = SafetyStatePersister(
        state_store=store, portfolio_service=None, risk_engine=None, broker=broker
    )

    ok = await persister.persist()
    assert ok is True

    snap = store.load()
    assert len(snap.broker_positions) == 1
    pos = snap.broker_positions[0]
    assert pos.instrument == "NIFTY"
    assert pos.quantity == 10
    # Persisted side is the normalised value ("BUY"/"SELL").
    assert pos.side in ("BUY", TradeSide.BUY)


async def test_no_unawaited_coroutine_runtime_warning(tmp_path) -> None:
    broker = _paper_broker_with_position()
    store = StateStore(str(tmp_path))
    persister = SafetyStatePersister(
        state_store=store, portfolio_service=None, risk_engine=None, broker=broker
    )

    with warnings.catch_warnings(record=True) as caught:
        warnings.simplefilter("always", RuntimeWarning)
        ok = await persister.persist()

    assert ok is True
    # The previous bug left an unawaited coroutine (broker positions empty).
    # Assert no RuntimeWarning mentioning a coroutine was emitted.
    coroutine_warnings = [
        w
        for w in caught
        if "coroutine" in str(w.message).lower()
        or "never awaited" in str(w.message).lower()
    ]
    assert coroutine_warnings == []
    # And the positions are actually present.
    assert len(store.load().broker_positions) == 1


async def test_restart_recovery_sees_broker_positions(tmp_path) -> None:
    broker = _paper_broker_with_position()
    store = StateStore(str(tmp_path))
    persister = SafetyStatePersister(
        state_store=store, portfolio_service=None, risk_engine=None, broker=broker
    )
    assert await persister.persist() is True

    # Simulate a fresh runtime reading the same snapshot (the recovery path).
    recovered = StateStore(str(tmp_path)).load()
    assert len(recovered.broker_positions) == 1
    assert recovered.broker_positions[0].instrument == "NIFTY"
    assert recovered.broker_positions[0].quantity == 10


class _SyncMockBroker:
    """A broker whose ``export_positions`` is SYNCHRONOUS (e.g. a mock)."""

    def export_positions(self) -> list:
        return [
            type(
                "P",
                (),
                {
                    "instrument": "NIFTY",
                    "side": TradeSide.BUY,
                    "quantity": 7,
                    "avg_entry_price": 101.0,
                },
            )()
        ]


async def test_sync_broker_export_still_works(tmp_path) -> None:
    store = StateStore(str(tmp_path))
    persister = SafetyStatePersister(
        state_store=store,
        portfolio_service=None,
        risk_engine=None,
        broker=_SyncMockBroker(),
    )
    assert await persister.persist() is True
    snap = store.load()
    assert len(snap.broker_positions) == 1
    assert snap.broker_positions[0].instrument == "NIFTY"
    assert snap.broker_positions[0].quantity == 7


class _FailingAsyncBroker:
    async def export_positions(self) -> list:
        raise RuntimeError("broker unavailable")


async def test_async_export_error_is_non_fatal(tmp_path) -> None:
    store = StateStore(str(tmp_path))
    persister = SafetyStatePersister(
        state_store=store,
        portfolio_service=None,
        risk_engine=None,
        broker=_FailingAsyncBroker(),
    )
    # Best-effort: the snapshot must still be written (broker positions empty).
    assert await persister.persist() is True
    assert store.load().broker_positions == []


async def test_no_broker_yields_empty_positions(tmp_path) -> None:
    store = StateStore(str(tmp_path))
    persister = SafetyStatePersister(
        state_store=store, portfolio_service=None, risk_engine=None, broker=None
    )
    assert await persister.persist() is True
    assert store.load().broker_positions == []


async def test_sync_on_change_callback_flushes_within_event_loop(tmp_path) -> None:
    """The synchronous ``on_change`` scheduling used by bootstrap must flush.

    Mirrors ``bootstrap._safety_change``: when an event loop is running the
    persist is scheduled as a task (fire-and-forget, non-blocking) and must
    still complete and write the snapshot.
    """

    class _RecordingBroker:
        def __init__(self) -> None:
            self.calls = 0

        async def export_positions(self) -> list:
            self.calls += 1
            return [
                type(
                    "P",
                    (),
                    {
                        "instrument": "NIFTY",
                        "side": TradeSide.BUY,
                        "quantity": 3,
                        "avg_entry_price": 102.0,
                    },
                )()
            ]

    broker = _RecordingBroker()
    store = StateStore(str(tmp_path))
    persister = SafetyStatePersister(
        state_store=store, portfolio_service=None, risk_engine=None, broker=broker
    )

    def _safety_change() -> None:
        # Same logic as bootstrap._safety_change for the in-loop branch.
        loop = asyncio.get_running_loop()
        loop.create_task(persister.persist())

    # Invoke the sync callback from inside a running loop; the scheduled task
    # must run to completion before we assert.
    _safety_change()
    for _ in range(5):
        await asyncio.sleep(0)

    assert broker.calls == 1
    assert len(store.load().broker_positions) == 1
