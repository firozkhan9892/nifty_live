import datetime

import pytest
from pydantic import ValidationError

from alpha.portfolio.exceptions import PositionError
from alpha.portfolio.models import (
    Portfolio,
    PortfolioSnapshot,
    Position,
    PositionStatus,
    Trade,
    TradeSide,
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


def _position(side: TradeSide = TradeSide.BUY, instrument: str = "NIFTY") -> Position:
    return Position(instrument=instrument, side=side)


class TestTrade:
    def test_trade_requires_positive_quantity(self):
        with pytest.raises(ValidationError):
            Trade(instrument="NIFTY", side=TradeSide.BUY, quantity=0, price=100.0)

    def test_trade_requires_non_negative_price(self):
        with pytest.raises(ValidationError):
            Trade(instrument="NIFTY", side=TradeSide.BUY, quantity=10, price=-1.0)

    def test_turnover(self):
        t = _trade(quantity=50, price=200.0)
        assert t.turnover == 10000.0

    def test_trade_id_generated(self):
        t = _trade()
        assert len(t.trade_id) == 32


class TestPositionLifecycle:
    def test_open_long_with_buy(self):
        pos = _position(TradeSide.BUY)
        pos.add_trade(_trade(TradeSide.BUY, quantity=25, price=100.0))
        assert pos.quantity == 25
        assert pos.avg_entry_price == 100.0
        assert pos.status == PositionStatus.OPEN
        assert pos.realized_pnl == 0.0

    def test_add_to_long_position(self):
        pos = _position(TradeSide.BUY)
        pos.add_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        pos.add_trade(_trade(TradeSide.BUY, quantity=10, price=110.0))
        assert pos.quantity == 20
        assert pos.avg_entry_price == 105.0
        assert pos.realized_pnl == 0.0

    def test_partial_exit_long(self):
        pos = _position(TradeSide.BUY)
        pos.add_trade(_trade(TradeSide.BUY, quantity=20, price=100.0))
        pos.add_trade(_trade(TradeSide.SELL, quantity=10, price=110.0))
        assert pos.quantity == 10
        assert pos.avg_entry_price == 100.0
        assert pos.realized_pnl == 100.0  # (110 - 100) * 10

    def test_full_close_long(self):
        pos = _position(TradeSide.BUY)
        pos.add_trade(_trade(TradeSide.BUY, quantity=20, price=100.0))
        pos.add_trade(_trade(TradeSide.SELL, quantity=20, price=105.0))
        assert pos.quantity == 0
        assert pos.status == PositionStatus.CLOSED
        assert pos.realized_pnl == 100.0
        assert pos.closed_at is not None

    def test_open_short_with_sell(self):
        pos = _position(TradeSide.SELL)
        pos.add_trade(_trade(TradeSide.SELL, quantity=15, price=200.0))
        assert pos.quantity == 15
        assert pos.avg_entry_price == 200.0
        assert pos.status == PositionStatus.OPEN

    def test_partial_exit_short(self):
        pos = _position(TradeSide.SELL)
        pos.add_trade(_trade(TradeSide.SELL, quantity=20, price=200.0))
        pos.add_trade(_trade(TradeSide.BUY, quantity=10, price=190.0))
        assert pos.quantity == 10
        assert pos.avg_entry_price == 200.0
        assert pos.realized_pnl == 100.0  # (200 - 190) * 10

    def test_full_close_short(self):
        pos = _position(TradeSide.SELL)
        pos.add_trade(_trade(TradeSide.SELL, quantity=20, price=200.0))
        pos.add_trade(_trade(TradeSide.BUY, quantity=20, price=190.0))
        assert pos.quantity == 0
        assert pos.status == PositionStatus.CLOSED
        assert pos.realized_pnl == 200.0

    def test_cannot_sell_more_than_long(self):
        pos = _position(TradeSide.BUY)
        pos.add_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        with pytest.raises(PositionError, match="Cannot sell"):
            pos.add_trade(_trade(TradeSide.SELL, quantity=20, price=110.0))

    def test_cannot_buy_more_than_short(self):
        pos = _position(TradeSide.SELL)
        pos.add_trade(_trade(TradeSide.SELL, quantity=10, price=200.0))
        with pytest.raises(PositionError, match="Cannot buy back"):
            pos.add_trade(_trade(TradeSide.BUY, quantity=20, price=190.0))

    def test_cannot_add_to_closed_position(self):
        pos = _position(TradeSide.BUY)
        pos.add_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        pos.add_trade(_trade(TradeSide.SELL, quantity=10, price=110.0))
        assert pos.status == PositionStatus.CLOSED
        with pytest.raises(PositionError, match="closed"):
            pos.add_trade(_trade(TradeSide.BUY, quantity=5, price=105.0))


class TestPositionPnL:
    def test_unrealized_pnl_long(self):
        pos = _position(TradeSide.BUY)
        pos.add_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        pos.mark_to_market(110.0)
        assert pos.unrealized_pnl == 100.0  # (110 - 100) * 10

    def test_unrealized_pnl_short(self):
        pos = _position(TradeSide.SELL)
        pos.add_trade(_trade(TradeSide.SELL, quantity=10, price=200.0))
        pos.mark_to_market(190.0)
        assert pos.unrealized_pnl == 100.0  # (200 - 190) * 10

    def test_total_pnl(self):
        pos = _position(TradeSide.BUY)
        pos.add_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        pos.add_trade(_trade(TradeSide.SELL, quantity=5, price=110.0))
        pos.mark_to_market(105.0)
        assert pos.realized_pnl == 50.0
        assert pos.unrealized_pnl == 25.0  # (105 - 100) * 5
        assert pos.total_pnl == 75.0

    def test_market_value(self):
        pos = _position(TradeSide.BUY)
        pos.add_trade(_trade(TradeSide.BUY, quantity=20, price=100.0))
        pos.mark_to_market(110.0)
        assert pos.market_value == 2200.0

    def test_cost_basis(self):
        pos = _position(TradeSide.BUY)
        pos.add_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        assert pos.cost_basis == 1000.0

    def test_return_pct(self):
        pos = _position(TradeSide.BUY)
        pos.add_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        pos.mark_to_market(110.0)
        assert pos.return_pct == 10.0

    def test_mark_to_market_negative_price_raises(self):
        pos = _position(TradeSide.BUY)
        with pytest.raises(PositionError, match="Invalid MTM price"):
            pos.mark_to_market(-1.0)


class TestPortfolio:
    def test_empty_portfolio(self):
        p = Portfolio()
        assert p.cash == 1_000_000.0
        assert p.total_exposure == 0.0
        assert p.active_positions == []
        assert p.total_realized_pnl == 0.0
        assert p.total_unrealized_pnl == 0.0

    def test_add_and_track_position(self):
        portfolio = Portfolio()
        pos = _position(TradeSide.BUY)
        pos.add_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        portfolio.add_position(pos)
        assert pos.position_id in portfolio.positions
        assert len(portfolio.active_positions) == 1

    def test_get_instrument_position(self):
        portfolio = Portfolio()
        pos = _position(TradeSide.BUY, instrument="NIFTY")
        pos.add_trade(_trade(TradeSide.BUY, quantity=10, price=100.0, instrument="NIFTY"))
        portfolio.add_position(pos)
        found = portfolio.get_instrument_position("NIFTY")
        assert found is not None
        assert found.position_id == pos.position_id
        assert portfolio.get_instrument_position("BANKNIFTY") is None

    def test_strategy_positions(self):
        portfolio = Portfolio()
        pos = _position(TradeSide.BUY, instrument="NIFTY")
        pos.add_trade(_trade(TradeSide.BUY, quantity=10, price=100.0, instrument="NIFTY", strategy_id="trend_v1"))
        pos.strategy_id = "trend_v1"
        portfolio.add_position(pos)
        strat_positions = portfolio.get_strategy_positions("trend_v1")
        assert len(strat_positions) == 1
        assert portfolio.get_strategy_positions("other") == []

    def test_total_exposure(self):
        portfolio = Portfolio()
        pos = _position(TradeSide.BUY, instrument="NIFTY")
        pos.add_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        pos.mark_to_market(110.0)
        portfolio.add_position(pos)
        assert portfolio.total_exposure == 1100.0

    def test_total_pnl(self):
        portfolio = Portfolio()
        pos = _position(TradeSide.BUY)
        pos.add_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        pos.add_trade(_trade(TradeSide.SELL, quantity=5, price=110.0))
        pos.mark_to_market(105.0)
        portfolio.add_position(pos)
        assert portfolio.total_realized_pnl == 50.0
        assert portfolio.total_unrealized_pnl == 25.0
        assert portfolio.total_pnl == 75.0

    def test_closed_positions(self):
        portfolio = Portfolio()
        pos1 = _position(TradeSide.BUY, instrument="NIFTY")
        pos1.add_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        pos1.add_trade(_trade(TradeSide.SELL, quantity=10, price=110.0))
        portfolio.add_position(pos1)
        assert len(portfolio.active_positions) == 0
        assert len(portfolio.closed_positions) == 1

    def test_exposure_pct(self):
        portfolio = Portfolio(initial_capital=1_000_000.0)
        pos = _position(TradeSide.BUY, instrument="NIFTY")
        pos.add_trade(_trade(TradeSide.BUY, quantity=100, price=5000.0))
        pos.mark_to_market(5000.0)
        portfolio.add_position(pos)
        assert portfolio.exposure_pct == 50.0

    def test_pnl_breakdown(self):
        portfolio = Portfolio(initial_capital=1_000_000.0)
        pos = _position(TradeSide.BUY, instrument="NIFTY")
        trade1 = _trade(TradeSide.BUY, quantity=10, price=100.0)
        trade1.commission = 10.0
        pos.add_trade(trade1)
        pos.add_trade(_trade(TradeSide.SELL, quantity=5, price=110.0))
        pos.mark_to_market(105.0)
        portfolio.add_position(pos)
        bd = portfolio.pnl_breakdown
        assert bd.realized_pnl == 50.0
        assert bd.unrealized_pnl == 25.0
        assert bd.total_pnl == 75.0
        assert bd.total_commission == 10.0
        assert bd.gross_pnl == 85.0

    def test_cash_balance(self):
        portfolio = Portfolio(initial_capital=10000.0, cash=10000.0)
        # Buying reduces cash
        assert portfolio.cash == 10000.0


class TestPortfolioSnapshot:
    def test_from_portfolio(self):
        portfolio = Portfolio(initial_capital=1_000_000.0)
        pos = _position(TradeSide.BUY, instrument="NIFTY")
        pos.add_trade(_trade(TradeSide.BUY, quantity=10, price=100.0))
        pos.mark_to_market(110.0)
        portfolio.add_position(pos)
        snapshot = PortfolioSnapshot.from_portfolio(portfolio)
        assert snapshot.total_exposure == 1100.0
        assert snapshot.total_unrealized_pnl == 100.0
        assert snapshot.open_position_count == 1
        assert snapshot.return_pct == 0.01  # 100 / 1,000,000 * 100

    def test_snapshot_fields(self):
        snapshot = PortfolioSnapshot(
            total_value=1_100_000.0,
            cash=900_000.0,
            total_exposure=200_000.0,
            exposure_pct=20.0,
            total_realized_pnl=50_000.0,
            total_unrealized_pnl=25_000.0,
            total_pnl=75_000.0,
            return_pct=7.5,
            open_position_count=3,
        )
        assert snapshot.total_pnl == 75000.0
        assert snapshot.open_position_count == 3
