import datetime

import pytest

from alpha.backtest.metrics import _compute_max_drawdown, _compute_returns, calculate_statistics
from alpha.backtest.models import EquityPoint, TradeRecord


def _equity(value: float, ts=None) -> EquityPoint:
    ts = ts or datetime.datetime(2024, 1, 1)
    return EquityPoint(
        timestamp=ts,
        equity=value,
        cash=value,
        exposure=0.0,
        unrealized_pnl=0.0,
        drawdown=0.0,
        drawdown_pct=0.0,
    )


def _trade(
    pnl: float,
    holding_bars: int = 1,
    mae: float = 0.0,
    mfe: float = 0.0,
    entry: float = 100.0,
    exit_: float = 100.0,
) -> TradeRecord:
    return TradeRecord(
        entry_time=datetime.datetime(2024, 1, 1),
        exit_time=datetime.datetime(2024, 1, 2),
        instrument="NIFTY",
        side="LONG",
        entry_price=entry,
        exit_price=exit_,
        quantity=75,
        pnl=pnl,
        pnl_pct=pnl / (entry * 75) * 100 if entry > 0 else 0.0,
        mae=mae,
        mfe=mfe,
        holding_bars=holding_bars,
        exit_reason="signal",
    )


class TestComputeReturns:
    def test_empty_curve(self):
        assert _compute_returns([]) == []

    def test_single_point(self):
        assert _compute_returns([_equity(100.0)]) == []

    def test_two_points(self):
        curve = [_equity(100.0), _equity(110.0)]
        returns = _compute_returns(curve)
        assert len(returns) == 1
        assert returns[0] == pytest.approx(0.10)

    def test_multiple_returns(self):
        curve = [_equity(100.0), _equity(110.0), _equity(99.0)]
        returns = _compute_returns(curve)
        assert len(returns) == 2
        assert returns[0] == pytest.approx(0.10)
        assert returns[1] == pytest.approx(-0.10)


class TestMaxDrawdown:
    def test_strictly_increasing(self):
        curve = [_equity(100.0), _equity(110.0), _equity(120.0)]
        dd, dd_pct = _compute_max_drawdown(curve)
        assert dd == pytest.approx(0.0)
        assert dd_pct == pytest.approx(0.0)

    def test_single_drawdown(self):
        curve = [_equity(100.0), _equity(120.0), _equity(90.0), _equity(110.0)]
        dd, dd_pct = _compute_max_drawdown(curve)
        assert dd == pytest.approx(30.0)
        assert dd_pct == pytest.approx(25.0)

    def test_multiple_drawdowns_takes_max(self):
        curve = [_equity(100.0), _equity(150.0), _equity(140.0), _equity(130.0), _equity(160.0), _equity(140.0)]
        dd, dd_pct = _compute_max_drawdown(curve)
        assert dd == pytest.approx(20.0)
        assert dd_pct == pytest.approx(13.3333, rel=1e-3)

    def test_new_peak_resets_drawdown(self):
        curve = [_equity(100.0), _equity(80.0), _equity(120.0), _equity(110.0)]
        dd, dd_pct = _compute_max_drawdown(curve)
        assert dd == pytest.approx(20.0)
        assert dd_pct == pytest.approx(20.0)

    def test_drawdown_at_end(self):
        curve = [_equity(100.0), _equity(120.0), _equity(110.0), _equity(105.0)]
        dd, dd_pct = _compute_max_drawdown(curve)
        assert dd == pytest.approx(15.0)
        assert dd_pct == pytest.approx(12.5)


class TestCalculateStatistics:
    def test_no_data(self):
        stats = calculate_statistics([], [], 1_000_000.0, 0)
        assert stats.total_return == 0.0
        assert stats.total_trades == 0

    def test_no_trades_flat_equity(self):
        curve = [_equity(1_000_000.0), _equity(1_000_000.0)]
        stats = calculate_statistics(curve, [], 1_000_000.0, total_bars=2)
        assert stats.total_return == pytest.approx(0.0)
        assert stats.total_trades == 0
        assert stats.sharpe_ratio == pytest.approx(0.0)

    def test_simple_profitable_backtest(self):
        curve = [_equity(1_000_000.0), _equity(1_050_000.0), _equity(1_100_000.0)]
        trades = [_trade(pnl=50000.0, holding_bars=1), _trade(pnl=50000.0, holding_bars=1)]
        stats = calculate_statistics(curve, trades, 1_000_000.0, total_bars=2, bars_per_year=252)
        assert stats.total_return == pytest.approx(0.10)
        assert stats.total_return_pct == pytest.approx(10.0)
        assert stats.total_trades == 2
        assert stats.winners == 2
        assert stats.losers == 0
        assert stats.win_rate == pytest.approx(1.0)
        assert stats.largest_win == 50000.0
        assert stats.avg_win == 50000.0

    def test_mixed_trades(self):
        curve = [_equity(1_000_000.0), _equity(1_020_000.0)]
        trades = [
            _trade(pnl=30000.0), _trade(pnl=-10000.0),
            _trade(pnl=20000.0), _trade(pnl=-5000.0),
        ]
        stats = calculate_statistics(curve, trades, 1_000_000.0, total_bars=1)
        assert stats.total_trades == 4
        assert stats.winners == 2
        assert stats.losers == 2
        assert stats.win_rate == pytest.approx(0.5)
        assert stats.profit_factor == pytest.approx(3.3333, abs=1e-3)
        assert stats.expectancy == pytest.approx((30000 - 10000 + 20000 - 5000) / 4)

    def test_consecutive_wins(self):
        trades = [_trade(pnl=1000.0) for _ in range(3)] + [_trade(pnl=-500.0)] + [_trade(pnl=1000.0) for _ in range(2)]
        curve = [_equity(1_000_000.0)]
        stats = calculate_statistics(curve, trades, 1_000_000.0, total_bars=1)
        assert stats.consecutive_wins == 3
        assert stats.consecutive_losses == 1

    def test_consecutive_losses(self):
        trades = [_trade(pnl=-500.0) for _ in range(4)] + [_trade(pnl=1000.0)]
        curve = [_equity(1_000_000.0)]
        stats = calculate_statistics(curve, trades, 1_000_000.0, total_bars=1)
        assert stats.consecutive_losses == 4

    def test_cagr_positive(self):
        bar_count = 252
        curve = [_equity(1_000_000.0 + i * 1_000_000.0 / bar_count) for i in range(bar_count + 1)]
        stats = calculate_statistics(curve, [], 1_000_000.0, total_bars=bar_count, bars_per_year=252)
        assert stats.cagr == pytest.approx(1.0, rel=1e-2)

    def test_avg_holding_bars(self):
        trades = [_trade(pnl=1000.0, holding_bars=3), _trade(pnl=500.0, holding_bars=7)]
        curve = [_equity(1_000_000.0)]
        stats = calculate_statistics(curve, trades, 1_000_000.0, total_bars=1)
        assert stats.avg_holding_bars == pytest.approx(5.0)

    def test_mae_mfe(self):
        trades = [_trade(pnl=1000.0, mae=50.0, mfe=200.0), _trade(pnl=500.0, mae=30.0, mfe=150.0)]
        curve = [_equity(1_000_000.0)]
        stats = calculate_statistics(curve, trades, 1_000_000.0, total_bars=1)
        assert stats.avg_mae == pytest.approx(40.0)
        assert stats.avg_mfe == pytest.approx(175.0)

    def test_exposure_pct(self):
        trades = [_trade(pnl=1000.0, holding_bars=5), _trade(pnl=500.0, holding_bars=3)]
        stats = calculate_statistics([_equity(1_000_000)] * 20, trades, 1_000_000.0, total_bars=20)
        assert stats.exposure_pct == pytest.approx(40.0)

    def test_largest_win_and_loss(self):
        trades = [_trade(pnl=10000.0), _trade(pnl=-8000.0), _trade(pnl=5000.0), _trade(pnl=-12000.0)]
        curve = [_equity(1_000_000.0)]
        stats = calculate_statistics(curve, trades, 1_000_000.0, total_bars=1)
        assert stats.largest_win == 10000.0
        assert stats.largest_loss == -12000.0

    def test_sortino_without_negative_returns(self):
        curve = [_equity(1_000_000.0), _equity(1_100_000.0), _equity(1_210_000.0)]
        stats = calculate_statistics(curve, [], 1_000_000.0, total_bars=2, bars_per_year=252, risk_free_rate=0.05)
        assert stats.sortino_ratio >= 0.0

    def test_total_commission(self):
        trades = [
            _trade(pnl=1000.0),
            _trade(pnl=-500.0),
        ]
        trades[0].commission = 50.0
        trades[1].commission = 25.0
        curve = [_equity(1_000_000.0)]
        stats = calculate_statistics(curve, trades, 1_000_000.0, total_bars=1)
        assert stats.total_commission == 75.0
