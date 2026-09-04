"""Tests for the evidence JSONL storage."""

import datetime
from pathlib import Path

import pytest

from alpha.evidence.models import MarketRegime, SignalOutcome, SignalRecord
from alpha.evidence.storage import EvidenceStore


def _record(signal_id: str, symbol: str = "NIFTY", **kw) -> SignalRecord:
    defaults = {"signal_id": signal_id, "symbol": symbol}
    defaults.update(kw)
    return SignalRecord(**defaults)


class TestEvidenceStore:
    def test_save_and_get(self, tmp_path: Path) -> None:
        store = EvidenceStore(str(tmp_path / "evidence"))
        store.save(_record("SIG-1"))
        rec = store.get("SIG-1")
        assert rec is not None
        assert rec.signal_id == "SIG-1"
        assert rec.symbol == "NIFTY"

    def test_get_missing_returns_none(self, tmp_path: Path) -> None:
        store = EvidenceStore(str(tmp_path / "evidence"))
        assert store.get("NOPE") is None

    def test_update_roundtrip(self, tmp_path: Path) -> None:
        store = EvidenceStore(str(tmp_path / "evidence"))
        store.save(_record("SIG-1", outcome=SignalOutcome.OPEN))
        updated = store.update("SIG-1", {"outcome": "win", "realized_pnl": 500.0})
        assert updated is True
        rec = store.get("SIG-1")
        assert rec is not None
        assert rec.outcome == SignalOutcome.WIN
        assert rec.realized_pnl == 500.0

    def test_update_missing_returns_false(self, tmp_path: Path) -> None:
        store = EvidenceStore(str(tmp_path / "evidence"))
        assert store.update("NOPE", {"outcome": "win"}) is False

    def test_list_records_filters(self, tmp_path: Path) -> None:
        store = EvidenceStore(str(tmp_path / "evidence"))
        base = datetime.datetime(2026, 7, 1, 9, 15, tzinfo=datetime.timezone.utc)
        store.save(_record("SIG-1", timestamp=base, strategy_id="ema", rejection_reason="confidence_below_threshold"))
        store.save(_record("SIG-2", timestamp=base, strategy_id="rsi", market_regime=MarketRegime.RANGING))
        store.save(_record(
            "SIG-3",
            timestamp=base + datetime.timedelta(hours=2),
            strategy_id="ema",
            direction="SELL",
        ))

        assert len(store.list_records()) == 3
        assert len(store.list_records(strategy="ema")) == 2
        assert len(store.list_records(symbol="NIFTY")) == 3
        assert len(store.list_records(symbol="BANKNIFTY")) == 0
        assert len(store.list_records(regime="ranging")) == 1
        assert len(store.list_records(outcome="open")) == 3
        assert len(store.list_records(direction="SELL")) == 1
        assert len(store.list_records(rejected=True)) == 1
        assert len(store.list_records(
            start=base + datetime.timedelta(minutes=1),
        )) == 1
        assert len(store.list_records(
            end=base + datetime.timedelta(minutes=1),
        )) == 2

    def test_open_records_only(self, tmp_path: Path) -> None:
        store = EvidenceStore(str(tmp_path / "evidence"))
        store.save(_record("SIG-1", outcome=SignalOutcome.OPEN))
        store.save(_record("SIG-2", outcome=SignalOutcome.WIN))
        open_recs = store.open_records()
        assert [r.signal_id for r in open_recs] == ["SIG-1"]

    def test_count(self, tmp_path: Path) -> None:
        store = EvidenceStore(str(tmp_path / "evidence"))
        assert store.count() == 0
        store.save(_record("SIG-1"))
        store.save(_record("SIG-2"))
        assert store.count() == 2

    def test_persists_across_instances(self, tmp_path: Path) -> None:
        path = str(tmp_path / "evidence")
        store1 = EvidenceStore(path)
        store1.save(_record("SIG-1", realized_pnl=123.0))
        store2 = EvidenceStore(path)
        rec = store2.get("SIG-1")
        assert rec is not None
        assert rec.realized_pnl == 123.0

    def test_load_date(self, tmp_path: Path) -> None:
        store = EvidenceStore(str(tmp_path / "evidence"))
        base = datetime.datetime(2026, 7, 1, 9, 15, tzinfo=datetime.timezone.utc)
        store.save(_record("SIG-1", timestamp=base))
        store.save(_record("SIG-2", timestamp=base + datetime.timedelta(days=1)))
        assert len(store.load_date("2026-07-01")) == 1


class TestMarketDataEvidenceStore:
    def _entry(self, instrument: str = "NIFTY", **kw) -> dict:
        entry = {
            "kind": "market_data",
            "timestamp": "2026-07-01T09:15:00",
            "instrument": instrument,
            "timeframe": "5m",
        }
        entry.update(kw)
        return entry

    def test_append_and_list_roundtrip(self, tmp_path: Path) -> None:
        store = EvidenceStore(str(tmp_path / "evidence"))
        store.append_market_data(self._entry())
        store.append_market_data(self._entry("BANKNIFTY", timeframe="15m"))
        entries = store.list_market_data()
        assert len(entries) == 2
        assert {e["instrument"] for e in entries} == {"NIFTY", "BANKNIFTY"}

    def test_list_filters_by_symbol_and_timeframe(self, tmp_path: Path) -> None:
        store = EvidenceStore(str(tmp_path / "evidence"))
        store.append_market_data(self._entry("NIFTY", timeframe="5m"))
        store.append_market_data(self._entry("NIFTY", timeframe="15m"))
        store.append_market_data(self._entry("BANKNIFTY", timeframe="5m"))
        assert len(store.list_market_data(symbol="NIFTY")) == 2
        assert len(store.list_market_data(timeframe="5m")) == 2
        assert len(store.list_market_data(symbol="NIFTY", timeframe="15m")) == 1
        assert len(store.list_market_data(symbol="BANKNIFTY", timeframe="5m")) == 1

    def test_market_data_never_pollutes_signal_records(self, tmp_path: Path) -> None:
        store = EvidenceStore(str(tmp_path / "evidence"))
        store.save(_record("SIG-1"))
        store.append_market_data(self._entry())
        # Signal queries must only ever return SignalRecords.
        assert len(store.list_records()) == 1
        assert store.count() == 1
        assert len(store.list_market_data()) == 1

    def test_list_market_data_date_filter(self, tmp_path: Path) -> None:
        store = EvidenceStore(str(tmp_path / "evidence"))
        store.append_market_data(self._entry(timestamp="2026-07-01T09:15:00"))
        store.append_market_data(self._entry(timestamp="2026-07-02T09:15:00"))
        start = datetime.datetime(2026, 7, 2, tzinfo=datetime.timezone.utc)
        assert len(store.list_market_data(start=start)) == 1
