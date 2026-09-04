import datetime

import pytest
from pydantic import ValidationError

from alpha.backtest.models import (
    BacktestConfig,
    BacktestResult,
    BacktestStatistics,
    EquityPoint,
    ExitReason,
    TradeRecord,
)


class TestBacktestConfig:
    def test_default_config(self):
        config = BacktestConfig(
            start_date=datetime.date(2024, 1, 1),
            end_date=datetime.date(2024, 12, 31),
        )
        assert config.initial_capital == 1_000_000.0
        assert config.symbols == ["NIFTY"]
        assert config.timeframe == "1d"
        assert config.commission_pct == 0.0

    def test_custom_config(self):
        config = BacktestConfig(
            start_date=datetime.date(2024, 1, 1),
            end_date=datetime.date(2024, 12, 31),
            initial_capital=500_000.0,
            symbols=["NIFTY", "BANKNIFTY"],
            timeframe="1h",
            commission_pct=0.001,
        )
        assert config.initial_capital == 500_000.0
        assert len(config.symbols) == 2
        assert config.commission_pct == 0.001

    def test_invalid_initial_capital(self):
        with pytest.raises(ValidationError):
            BacktestConfig(
                start_date=datetime.date(2024, 1, 1),
                end_date=datetime.date(2024, 12, 31),
                initial_capital=500.0,
            )

    def test_invalid_commission_negative(self):
        with pytest.raises(ValidationError):
            BacktestConfig(
                start_date=datetime.date(2024, 1, 1),
                end_date=datetime.date(2024, 12, 31),
                commission_pct=-0.1,
            )


class TestEquityPoint:
    def test_create_equity_point(self):
        pt = EquityPoint(
            timestamp=datetime.datetime(2024, 1, 1, 10, 0),
            equity=1_050_000.0,
            cash=500_000.0,
            exposure=550_000.0,
            unrealized_pnl=50_000.0,
            drawdown=10_000.0,
            drawdown_pct=0.95,
        )
        assert pt.equity == 1_050_000.0
        assert pt.drawdown_pct == 0.95


class TestTradeRecord:
    def test_create_winning_trade(self):
        t = TradeRecord(
            entry_time=datetime.datetime(2024, 1, 1, 10, 0),
            exit_time=datetime.datetime(2024, 1, 5, 15, 0),
            instrument="NIFTY",
            side="LONG",
            entry_price=19500.0,
            exit_price=20000.0,
            quantity=75,
            pnl=37500.0,
            pnl_pct=2.56,
            mae=100.0,
            mfe=500.0,
            holding_bars=4,
            exit_reason="signal",
        )
        assert t.pnl == 37500.0
        assert t.holding_bars == 4
        assert t.exit_reason == "signal"

    def test_create_losing_trade(self):
        t = TradeRecord(
            entry_time=datetime.datetime(2024, 1, 10, 10, 0),
            exit_time=datetime.datetime(2024, 1, 12, 15, 0),
            instrument="BANKNIFTY",
            side="SHORT",
            entry_price=45000.0,
            exit_price=45500.0,
            quantity=20,
            pnl=-10000.0,
            pnl_pct=-1.11,
            mae=500.0,
            mfe=100.0,
            holding_bars=2,
            exit_reason="stop_loss",
        )
        assert t.pnl < 0
        assert t.exit_reason == "stop_loss"

    def test_default_side_value(self):
        t = TradeRecord(
            entry_time=datetime.datetime(2024, 1, 1, 10, 0),
            exit_time=datetime.datetime(2024, 1, 5, 15, 0),
            instrument="NIFTY",
            side="LONG",
            entry_price=19500.0,
            exit_price=20000.0,
            quantity=75,
            pnl=0.0,
            pnl_pct=0.0,
            mae=0.0,
            mfe=0.0,
            holding_bars=0,
            exit_reason="signal",
        )
        assert t.side == "LONG"


class TestExitReason:
    def test_all_values(self):
        reasons = [e.value for e in ExitReason]
        assert "signal" in reasons
        assert "stop_loss" in reasons
        assert "take_profit" in reasons
        assert "end_of_data" in reasons
        assert "unknown" in reasons


class TestBacktestStatistics:
    def test_create_default_stats(self):
        stats = BacktestStatistics(
            total_return=0.15,
            total_return_pct=15.0,
            cagr=0.10,
            annualized_volatility=0.20,
            sharpe_ratio=1.5,
            sortino_ratio=2.0,
            calmar_ratio=0.5,
            max_drawdown=100000.0,
            max_drawdown_pct=10.0,
            total_trades=50,
            winners=30,
            losers=20,
            win_rate=0.6,
            profit_factor=2.5,
            expectancy=1500.0,
            avg_win=5000.0,
            avg_loss=-2000.0,
            largest_win=20000.0,
            largest_loss=-10000.0,
            consecutive_wins=8,
            consecutive_losses=4,
            avg_holding_bars=5.5,
            exposure_pct=75.0,
            avg_mae=250.0,
            avg_mfe=750.0,
            final_capital=1_150_000.0,
            total_commission=5000.0,
        )
        assert stats.sharpe_ratio == 1.5
        assert stats.win_rate == 0.6
        assert stats.total_trades == 50

    def test_zero_trades(self):
        stats = BacktestStatistics(
            total_return=0.0,
            total_return_pct=0.0,
            cagr=0.0,
            annualized_volatility=0.0,
            sharpe_ratio=0.0,
            sortino_ratio=0.0,
            calmar_ratio=0.0,
            max_drawdown=0.0,
            max_drawdown_pct=0.0,
            total_trades=0,
            winners=0,
            losers=0,
            win_rate=0.0,
            profit_factor=0.0,
            expectancy=0.0,
            avg_win=0.0,
            avg_loss=0.0,
            largest_win=0.0,
            largest_loss=0.0,
            consecutive_wins=0,
            consecutive_losses=0,
            avg_holding_bars=0.0,
            exposure_pct=0.0,
            avg_mae=0.0,
            avg_mfe=0.0,
            final_capital=1_000_000.0,
            total_commission=0.0,
        )
        assert stats.total_trades == 0
        assert stats.win_rate == 0.0


class TestBacktestResult:
    def test_create_result(self):
        config = BacktestConfig(
            start_date=datetime.date(2024, 1, 1),
            end_date=datetime.date(2024, 12, 31),
        )
        stats = BacktestStatistics(
            total_return=0.1, total_return_pct=10.0, cagr=0.1,
            annualized_volatility=0.15, sharpe_ratio=0.67, sortino_ratio=1.0,
            calmar_ratio=0.5, max_drawdown=50000.0, max_drawdown_pct=5.0,
            total_trades=10, winners=6, losers=4, win_rate=0.6,
            profit_factor=1.5, expectancy=5000.0, avg_win=10000.0,
            avg_loss=-2500.0, largest_win=15000.0, largest_loss=-8000.0,
            consecutive_wins=4, consecutive_losses=2, avg_holding_bars=3.0,
            exposure_pct=50.0, avg_mae=100.0, avg_mfe=300.0,
            final_capital=1_100_000.0, total_commission=1000.0,
        )
        result = BacktestResult(
            config=config,
            statistics=stats,
            total_bars=252,
            run_id="test-run",
        )
        assert result.total_bars == 252
        assert result.run_id == "test-run"
        assert len(result.trades) == 0
        assert len(result.equity_curve) == 0
