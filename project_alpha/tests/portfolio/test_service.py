import datetime

import pytest

from alpha.common.events import PositionEvent, PositionSide
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.portfolio.models import Trade, TradeSide
from alpha.portfolio.service import PortfolioService


@pytest.fixture
def event_bus():
    return EventBus()


@pytest.fixture
def audit_logger(tmp_path):
    return AuditLogger(audit_dir=str(tmp_path / "audit"))


@pytest.fixture
def config():
    return AlphaConfig()


@pytest.fixture
def service(event_bus, audit_logger, config):
    return PortfolioService(
        event_bus=event_bus,
        audit_logger=audit_logger,
        config=config,
        run_id="test-run",
        request_id="test-req",
    )


def _trade(
    side: TradeSide = TradeSide.BUY,
    quantity: int = 10,
    price: float = 100.0,
    instrument: str = "NIFTY",
    strategy_id: str = "",
) -> Trade:
    return Trade(
        instrument=instrument,
        side=side,
        quantity=quantity,
        price=price,
        timestamp=datetime.datetime(2026, 6, 29, 5, 0, 0, tzinfo=datetime.timezone.utc),
        strategy_id=strategy_id,
    )


class TestPortfolioServiceProcessTrade:
    def test_process_buy_creates_position(self, service):
        trade = _trade(TradeSide.BUY, quantity=25, price=100.0)
        position = service.process_trade(trade)
        assert position.quantity == 25
        assert position.avg_entry_price == 100.0
        assert position.status.name == "OPEN"
        assert len(service.portfolio.active_positions) == 1

    def test_process_multiple_buys_increases_position(self, service):
        service.process_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        service.process_trade(_trade(TradeSide.BUY, quantity=10, price=110.0))
        pos = service.portfolio.get_instrument_position("NIFTY")
        assert pos is not None
        assert pos.quantity == 20
        assert pos.avg_entry_price == 105.0

    def test_process_partial_sell_reduces_position(self, service):
        service.process_trade(_trade(TradeSide.BUY, quantity=20, price=100.0))
        service.process_trade(_trade(TradeSide.SELL, quantity=10, price=110.0))
        pos = service.portfolio.get_instrument_position("NIFTY")
        assert pos is not None
        assert pos.quantity == 10
        assert pos.realized_pnl == 100.0

    def test_process_full_sell_closes_position(self, service):
        service.process_trade(_trade(TradeSide.BUY, quantity=20, price=100.0))
        result = service.process_trade(_trade(TradeSide.SELL, quantity=20, price=105.0))
        assert result.quantity == 0
        assert result.status.name == "CLOSED"
        assert result.realized_pnl == 100.0

    def test_cash_reduced_on_buy(self, service):
        service.process_trade(_trade(TradeSide.BUY, quantity=10, price=5000.0))
        assert service.portfolio.cash == 1_000_000.0 - 50000.0

    def test_cash_increased_on_sell(self, service):
        service.process_trade(_trade(TradeSide.BUY, quantity=10, price=5000.0))
        service.process_trade(_trade(TradeSide.SELL, quantity=5, price=5100.0))
        expected_cash = 1_000_000.0 - 50000.0 + 25500.0
        assert service.portfolio.cash == expected_cash


class TestPortfolioServiceEvents:
    def test_publishes_position_event_on_trade(self, service):
        published = []
        service._event_bus.subscribe(PositionEvent, lambda e: published.append(e))
        service.process_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        assert len(published) == 1
        assert published[0].instrument == "NIFTY"
        assert published[0].side == PositionSide.LONG
        assert published[0].quantity == 10
        assert published[0].run_id == "test-run"

    def test_publishes_event_on_mtm(self, service):
        service.process_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        published = []
        service._event_bus.subscribe(PositionEvent, lambda e: published.append(e))
        service.mark_to_market("NIFTY", 110.0)
        assert len(published) == 1
        assert published[0].current_price == 110.0
        assert published[0].unrealized_pnl == 100.0


class TestPortfolioServiceAudit:
    def test_audit_log_on_open(self, service):
        trade = _trade(TradeSide.BUY, quantity=10, price=100.0)
        service.process_trade(trade)
        entries = service._audit.read_entries()
        open_entries = [e for e in entries if e["event_type"] == "position_opened"]
        assert len(open_entries) == 1
        assert open_entries[0]["instrument"] == "NIFTY"

    def test_audit_log_on_modify(self, service):
        service.process_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        service.process_trade(_trade(TradeSide.BUY, quantity=10, price=105.0))
        entries = service._audit.read_entries()
        modified = [e for e in entries if e["event_type"] == "position_modified"]
        assert len(modified) >= 1

    def test_audit_log_on_close(self, service):
        service.process_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        service.process_trade(_trade(TradeSide.SELL, quantity=10, price=110.0))
        entries = service._audit.read_entries()
        closed = [e for e in entries if e["event_type"] == "position_closed"]
        assert len(closed) == 1


class TestPortfolioServiceSnapshot:
    def test_snapshot_after_trades(self, service):
        service.process_trade(_trade(TradeSide.BUY, quantity=50, price=5000.0, instrument="NIFTY"))
        snapshot = service.snapshot()
        assert snapshot.open_position_count == 1
        assert snapshot.cash == 1_000_000.0 - 250000.0
        assert snapshot.total_exposure == 0.0  # no MTM yet, so current_price=0

    def test_snapshot_multiple_positions(self, service):
        service.process_trade(_trade(TradeSide.BUY, quantity=50, price=5000.0, instrument="NIFTY"))
        service.process_trade(_trade(TradeSide.BUY, quantity=100, price=500.0, instrument="BANKNIFTY"))
        snapshot = service.snapshot()
        assert snapshot.open_position_count == 2


class TestPortfolioServiceMTM:
    def test_mtm_unknown_instrument_returns_none(self, service):
        result = service.mark_to_market("UNKNOWN", 100.0)
        assert result is None

    def test_mtm_updates_unrealized_pnl(self, service):
        service.process_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        service.mark_to_market("NIFTY", 110.0)
        pos = service.portfolio.get_instrument_position("NIFTY")
        assert pos is not None
        assert pos.unrealized_pnl == 100.0
        assert pos.current_price == 110.0
