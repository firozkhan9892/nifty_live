import datetime
import json
import os
import tempfile

import pytest

from alpha.backtest.models import (
    BacktestConfig,
    BacktestResult,
    BacktestStatistics,
    EquityPoint,
    TradeRecord,
)
from alpha.backtest.reporting import (
    export_equity_curve,
    generate_csv_trade_log,
    generate_json_report,
)


@pytest.fixture
def sample_result():
    config = BacktestConfig(
        start_date=datetime.date(2024, 1, 1),
        end_date=datetime.date(2024, 12, 31),
    )
    stats = BacktestStatistics(
        total_return=0.10, total_return_pct=10.0, cagr=0.10,
        annualized_volatility=0.15, sharpe_ratio=0.67, sortino_ratio=1.0,
        calmar_ratio=0.5, max_drawdown=50000.0, max_drawdown_pct=5.0,
        total_trades=2, winners=1, losers=1, win_rate=0.5,
        profit_factor=2.0, expectancy=5000.0, avg_win=20000.0,
        avg_loss=-10000.0, largest_win=20000.0, largest_loss=-10000.0,
        consecutive_wins=1, consecutive_losses=1, avg_holding_bars=3.0,
        exposure_pct=50.0, avg_mae=100.0, avg_mfe=300.0,
        final_capital=1_100_000.0, total_commission=500.0,
    )
    trades = [
        TradeRecord(
            entry_time=datetime.datetime(2024, 1, 10, 10, 0),
            exit_time=datetime.datetime(2024, 1, 15, 15, 0),
            instrument="NIFTY", side="LONG", entry_price=19500.0,
            exit_price=20000.0, quantity=75, pnl=37500.0, pnl_pct=2.56,
            mae=100.0, mfe=500.0, holding_bars=4, exit_reason="signal",
        ),
        TradeRecord(
            entry_time=datetime.datetime(2024, 2, 1, 10, 0),
            exit_time=datetime.datetime(2024, 2, 5, 15, 0),
            instrument="NIFTY", side="LONG", entry_price=20000.0,
            exit_price=19500.0, quantity=75, pnl=-37500.0, pnl_pct=-1.88,
            mae=500.0, mfe=100.0, holding_bars=3, exit_reason="stop_loss",
        ),
    ]
    equity_curve = [
        EquityPoint(
            timestamp=datetime.datetime(2024, 1, 1, 10, 0),
            equity=1_000_000.0, cash=1_000_000.0, exposure=0.0,
            unrealized_pnl=0.0, drawdown=0.0, drawdown_pct=0.0,
        ),
        EquityPoint(
            timestamp=datetime.datetime(2024, 12, 31, 15, 0),
            equity=1_100_000.0, cash=1_100_000.0, exposure=0.0,
            unrealized_pnl=0.0, drawdown=0.0, drawdown_pct=0.0,
        ),
    ]
    return BacktestResult(
        config=config,
        statistics=stats,
        trades=trades,
        equity_curve=equity_curve,
        total_bars=252,
        run_id="test-run-001",
        metadata={"test": "metadata"},
    )


class TestGenerateJsonReport:
    def test_returns_dict(self, sample_result):
        report = generate_json_report(sample_result)
        assert isinstance(report, dict)
        assert report["run_id"] == "test-run-001"
        assert report["statistics"]["total_trades"] == 2
        assert report["summary"]["final_capital"] == 1_100_000.0

    def test_writes_file(self, sample_result):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".json", delete=False) as f:
            path = f.name
        try:
            result = generate_json_report(sample_result, output_path=path)
            assert os.path.exists(path)
            with open(path) as f:
                loaded = json.load(f)
            assert loaded["run_id"] == "test-run-001"
            assert len(loaded["trades"]) == 2
            assert len(loaded["equity_curve"]) == 2
        finally:
            if os.path.exists(path):
                os.remove(path)

    def test_trade_fields_preserved(self, sample_result):
        report = generate_json_report(sample_result)
        trade = report["trades"][0]
        assert trade["instrument"] == "NIFTY"
        assert trade["side"] == "LONG"
        assert trade["pnl"] == 37500.0
        assert trade["exit_reason"] == "signal"

    def test_equity_curve_fields(self, sample_result):
        report = generate_json_report(sample_result)
        pt = report["equity_curve"][0]
        assert pt["equity"] == 1_000_000.0
        assert pt["drawdown_pct"] == 0.0


class TestGenerateCsvTradeLog:
    def test_creates_csv(self, sample_result):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            path = f.name
        try:
            generate_csv_trade_log(sample_result, path)
            assert os.path.exists(path)
            with open(path) as f:
                lines = f.readlines()
            assert len(lines) == 3  # header + 2 trades
            assert "entry_time" in lines[0]
            assert "NIFTY" in lines[1]
        finally:
            if os.path.exists(path):
                os.remove(path)


class TestExportEquityCurve:
    def test_creates_csv(self, sample_result):
        with tempfile.NamedTemporaryFile(mode="w", suffix=".csv", delete=False) as f:
            path = f.name
        try:
            export_equity_curve(sample_result, path)
            assert os.path.exists(path)
            with open(path) as f:
                lines = f.readlines()
            assert len(lines) == 3  # header + 2 points
            assert "equity" in lines[0]
            assert str(1_000_000) in lines[1]
        finally:
            if os.path.exists(path):
                os.remove(path)
