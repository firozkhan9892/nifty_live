import datetime

import pytest

from alpha.backtest.engine import BacktestEngine
from alpha.backtest.exceptions import HistoricalDataError, InvalidBacktestConfiguration, ReplayError
from alpha.backtest.models import BacktestConfig
from alpha.execution.paper_broker import PaperBrokerAdapter
from alpha.execution.service import ExecutionService
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.intelligence.market_data.models import Candle, TimeFrame
from alpha.intelligence.signals.base import SignalStrategy, StrategyMeta
from alpha.intelligence.signals.scoring import ReasonCode, ScoredSignal, SignalDirection
from alpha.intelligence.signals.service import SignalService
from alpha.portfolio.service import PortfolioService
from alpha.risk.engine import RiskEngine


class _LongOnlyStrategy(SignalStrategy):
    """Always generates a BUY signal with fixed confidence."""

    def __init__(self, strategy_id: str = "test_long_only"):
        self._meta_obj = StrategyMeta(
            strategy_id=strategy_id,
            name="Test Long Only",
            description="Always buys",
            required_lookback=1,
        )

    @property
    def meta(self) -> StrategyMeta:
        return self._meta_obj

    async def generate_signal(self, candles, run_id="", request_id=""):
        return ScoredSignal(
            strategy_id=self._meta_obj.strategy_id,
            instrument=candles[-1].instrument if candles else "NIFTY",
            direction=SignalDirection.BULLISH,
            confidence=80.0,
            quantity=75,
            reason="Test signal",
            reason_code=ReasonCode.STRONG_TREND,
        )


class _NoSignalStrategy(SignalStrategy):
    """Never generates signals."""

    def __init__(self, strategy_id: str = "no_signal"):
        self._meta_obj = StrategyMeta(
            strategy_id=strategy_id,
            name="No Signal",
            description="Never signals",
            required_lookback=1,
        )

    @property
    def meta(self) -> StrategyMeta:
        return self._meta_obj

    async def generate_signal(self, candles, run_id="", request_id=""):
        return None


def _make_candle(
    instrument: str,
    ts: datetime.datetime,
    close: float = 100.0,
    high: float = 101.0,
    low: float = 99.0,
    volume: int = 1000,
) -> Candle:
    return Candle(
        instrument=instrument,
        interval=TimeFrame.D1,
        open=close - 0.5,
        high=high,
        low=low,
        close=close,
        volume=volume,
        timestamp=ts,
        is_complete=True,
    )


def _make_series(
    instrument: str,
    start: datetime.datetime,
    count: int,
    start_close: float,
    step: float,
) -> list[Candle]:
    """Generate `count` daily candles with a linear trend in close price."""
    candles = []
    for i in range(count):
        close = start_close + i * step
        candles.append(
            _make_candle(
                instrument,
                start + datetime.timedelta(days=i),
                close=close,
                high=close + 1.0,
                low=close - 1.0,
            )
        )
    return candles


@pytest.fixture
def event_bus():
    return EventBus()


@pytest.fixture
def audit_logger(tmp_path):
    return AuditLogger(audit_dir=str(tmp_path / "audit"))


@pytest.fixture
def alpha_config():
    c = AlphaConfig()
    c.execution.mode = "backtest"
    c.execution.broker = "paper"
    return c


@pytest.fixture
def backtest_config():
    return BacktestConfig(
        start_date=datetime.date(2024, 1, 1),
        end_date=datetime.date(2024, 1, 5),
        initial_capital=1_000_000.0,
        symbols=["NIFTY"],
        timeframe="1d",
    )


class TestBacktestEngineConstructor:
    def test_invalid_date_order(self, event_bus, audit_logger, alpha_config):
        cfg = BacktestConfig(
            start_date=datetime.date(2024, 12, 31),
            end_date=datetime.date(2024, 1, 1),
        )
        with pytest.raises(InvalidBacktestConfiguration, match="start_date"):
            BacktestEngine(
                signal_service=None,
                risk_engine=None,
                execution_service=None,
                portfolio_service=None,
                config=cfg,
            )

    def test_empty_symbols(self, event_bus, audit_logger, alpha_config):
        cfg = BacktestConfig(
            start_date=datetime.date(2024, 1, 1),
            end_date=datetime.date(2024, 12, 31),
            symbols=[],
        )
        with pytest.raises(InvalidBacktestConfiguration, match="symbol"):
            BacktestEngine(
                signal_service=None,
                risk_engine=None,
                execution_service=None,
                portfolio_service=None,
                config=cfg,
            )


class TestBacktestEngineDataValidation:
    async def test_empty_data_raises(self, backtest_config, event_bus, audit_logger, alpha_config):
        broker = PaperBrokerAdapter(market_price=100.0)
        portfolio_svc = PortfolioService(event_bus=event_bus, audit_logger=audit_logger, config=alpha_config)
        risk_engine = RiskEngine(portfolio_service=portfolio_svc, config=alpha_config, event_bus=event_bus, audit_logger=audit_logger)
        exec_svc = ExecutionService(broker=broker, event_bus=event_bus, audit_logger=audit_logger, config=alpha_config)
        signal_svc = SignalService(
            strategies=[_LongOnlyStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
        )
        engine = BacktestEngine(
            signal_service=signal_svc,
            risk_engine=risk_engine,
            execution_service=exec_svc,
            portfolio_service=portfolio_svc,
            config=backtest_config,
            event_bus=event_bus,
            audit_logger=audit_logger,
            alpha_config=alpha_config,
        )
        with pytest.raises(HistoricalDataError, match="No candle"):
            await engine.run({})

    async def test_unsorted_candles_raises(self, backtest_config, event_bus, audit_logger, alpha_config):
        broker = PaperBrokerAdapter(market_price=100.0)
        portfolio_svc = PortfolioService(event_bus=event_bus, audit_logger=audit_logger, config=alpha_config)
        risk_engine = RiskEngine(portfolio_service=portfolio_svc, config=alpha_config, event_bus=event_bus, audit_logger=audit_logger)
        exec_svc = ExecutionService(broker=broker, event_bus=event_bus, audit_logger=audit_logger, config=alpha_config)
        signal_svc = SignalService(
            strategies=[_LongOnlyStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
        )
        engine = BacktestEngine(
            signal_service=signal_svc,
            risk_engine=risk_engine,
            execution_service=exec_svc,
            portfolio_service=portfolio_svc,
            config=backtest_config,
            event_bus=event_bus,
            audit_logger=audit_logger,
            alpha_config=alpha_config,
        )
        candles = [
            _make_candle("NIFTY", datetime.datetime(2024, 1, 2, 10, 0), close=101.0),
            _make_candle("NIFTY", datetime.datetime(2024, 1, 1, 10, 0), close=100.0),
        ]
        with pytest.raises(ReplayError, match="chronological"):
            await engine.run({"NIFTY": candles})

    async def test_negative_price_raises(self, backtest_config, event_bus, audit_logger, alpha_config):
        broker = PaperBrokerAdapter(market_price=100.0)
        portfolio_svc = PortfolioService(event_bus=event_bus, audit_logger=audit_logger, config=alpha_config)
        risk_engine = RiskEngine(portfolio_service=portfolio_svc, config=alpha_config, event_bus=event_bus, audit_logger=audit_logger)
        exec_svc = ExecutionService(broker=broker, event_bus=event_bus, audit_logger=audit_logger, config=alpha_config)
        signal_svc = SignalService(
            strategies=[_NoSignalStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
        )
        engine = BacktestEngine(
            signal_service=signal_svc,
            risk_engine=risk_engine,
            execution_service=exec_svc,
            portfolio_service=portfolio_svc,
            config=backtest_config,
            event_bus=event_bus,
            audit_logger=audit_logger,
            alpha_config=alpha_config,
        )
        candles = [
            _make_candle("NIFTY", datetime.datetime(2024, 1, 1, 10, 0), close=100.0),
            _make_candle("NIFTY", datetime.datetime(2024, 1, 2, 10, 0), close=102.0, low=105.0, high=100.0),
        ]
        with pytest.raises(HistoricalDataError, match="Low > high"):
            await engine.run({"NIFTY": candles})


class TestBacktestEngineRun:
    async def test_deterministic_replay(self, backtest_config, alpha_config):
        async def run_once():
            bus = EventBus()
            audit = AuditLogger(audit_dir="_btest_audit")
            broker = PaperBrokerAdapter(market_price=100.0)
            portfolio_svc = PortfolioService(event_bus=bus, audit_logger=audit, config=alpha_config)
            risk_engine = RiskEngine(portfolio_service=portfolio_svc, config=alpha_config, event_bus=bus, audit_logger=audit)
            exec_svc = ExecutionService(broker=broker, event_bus=bus, audit_logger=audit, config=alpha_config)
            signal_svc = SignalService(
                strategies=[_LongOnlyStrategy()],
                event_bus=bus,
                audit_logger=audit,
            )
            engine = BacktestEngine(
                signal_service=signal_svc,
                risk_engine=risk_engine,
                execution_service=exec_svc,
                portfolio_service=portfolio_svc,
                config=backtest_config,
                event_bus=bus,
                audit_logger=audit,
                alpha_config=alpha_config,
            )
            candles = [
                _make_candle("NIFTY", datetime.datetime(2024, 1, 1, 10, 0), close=100.0),
                _make_candle("NIFTY", datetime.datetime(2024, 1, 2, 10, 0), close=102.0),
                _make_candle("NIFTY", datetime.datetime(2024, 1, 3, 10, 0), close=101.0),
                _make_candle("NIFTY", datetime.datetime(2024, 1, 4, 10, 0), close=104.0),
                _make_candle("NIFTY", datetime.datetime(2024, 1, 5, 10, 0), close=103.0),
            ]
            return await engine.run({"NIFTY": candles})

        result1 = await run_once()
        result2 = await run_once()

        assert result1.total_bars == result2.total_bars
        assert result1.statistics.total_return == result2.statistics.total_return
        assert result1.statistics.sharpe_ratio == result2.statistics.sharpe_ratio
        assert len(result1.trades) == len(result2.trades)
        assert len(result1.equity_curve) == len(result2.equity_curve)

    async def test_no_signal_strategy(self, backtest_config, event_bus, audit_logger, alpha_config):
        broker = PaperBrokerAdapter(market_price=100.0)
        portfolio_svc = PortfolioService(event_bus=event_bus, audit_logger=audit_logger, config=alpha_config)
        risk_engine = RiskEngine(portfolio_service=portfolio_svc, config=alpha_config, event_bus=event_bus, audit_logger=audit_logger)
        exec_svc = ExecutionService(broker=broker, event_bus=event_bus, audit_logger=audit_logger, config=alpha_config)
        signal_svc = SignalService(
            strategies=[_NoSignalStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
        )
        engine = BacktestEngine(
            signal_service=signal_svc,
            risk_engine=risk_engine,
            execution_service=exec_svc,
            portfolio_service=portfolio_svc,
            config=backtest_config,
            event_bus=event_bus,
            audit_logger=audit_logger,
            alpha_config=alpha_config,
        )
        candles = [
            _make_candle("NIFTY", datetime.datetime(2024, 1, 1, 10, 0), close=100.0),
            _make_candle("NIFTY", datetime.datetime(2024, 1, 5, 10, 0), close=105.0),
        ]
        result = await engine.run({"NIFTY": candles})
        assert result.statistics.total_trades == 0
        assert result.statistics.total_return == 0.0
        assert result.statistics.final_capital == 1_000_000.0

    async def test_kill_switch_stops_early(self, alpha_config):
        cfg = BacktestConfig(
            start_date=datetime.date(2024, 1, 1),
            end_date=datetime.date(2024, 1, 10),
            initial_capital=1_000_000.0,
            symbols=["NIFTY"],
            timeframe="1d",
        )
        bus = EventBus()
        audit = AuditLogger(audit_dir="logs/test_audit")
        broker = PaperBrokerAdapter(market_price=100.0)
        portfolio_svc = PortfolioService(event_bus=bus, audit_logger=audit, config=alpha_config)
        risk_engine = RiskEngine(portfolio_service=portfolio_svc, config=alpha_config, event_bus=bus, audit_logger=audit)
        exec_svc = ExecutionService(broker=broker, event_bus=bus, audit_logger=audit, config=alpha_config)
        signal_svc = SignalService(
            strategies=[_LongOnlyStrategy()],
            event_bus=bus,
            audit_logger=audit,
        )
        engine = BacktestEngine(
            signal_service=signal_svc,
            risk_engine=risk_engine,
            execution_service=exec_svc,
            portfolio_service=portfolio_svc,
            config=cfg,
            event_bus=bus,
            audit_logger=audit,
            alpha_config=alpha_config,
        )
        risk_engine.activate_kill_switch(reason="Test kill switch")
        candles = [
            _make_candle("NIFTY", datetime.datetime(2024, 1, 1, 10, 0), close=100.0),
            _make_candle("NIFTY", datetime.datetime(2024, 1, 2, 10, 0), close=101.0),
        ]
        result = await engine.run({"NIFTY": candles})
        assert result.total_bars == 0
        assert result.statistics.total_trades == 0
        assert result.statistics.final_capital == 1_000_000.0

    async def test_equity_curve_is_recorded(self, backtest_config, event_bus, audit_logger, alpha_config):
        broker = PaperBrokerAdapter(market_price=100.0)
        portfolio_svc = PortfolioService(event_bus=event_bus, audit_logger=audit_logger, config=alpha_config)
        risk_engine = RiskEngine(portfolio_service=portfolio_svc, config=alpha_config, event_bus=event_bus, audit_logger=audit_logger)
        exec_svc = ExecutionService(broker=broker, event_bus=event_bus, audit_logger=audit_logger, config=alpha_config)
        signal_svc = SignalService(
            strategies=[_LongOnlyStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
        )
        engine = BacktestEngine(
            signal_service=signal_svc,
            risk_engine=risk_engine,
            execution_service=exec_svc,
            portfolio_service=portfolio_svc,
            config=backtest_config,
            event_bus=event_bus,
            audit_logger=audit_logger,
            alpha_config=alpha_config,
        )
        candles = [
            _make_candle("NIFTY", datetime.datetime(2024, 1, 1, 10, 0), close=100.0),
            _make_candle("NIFTY", datetime.datetime(2024, 1, 5, 10, 0), close=105.0),
        ]
        result = await engine.run({"NIFTY": candles})
        assert len(result.equity_curve) == 2
        assert result.equity_curve[0].equity == 1_000_000.0

    async def test_run_with_multiple_instruments(self, backtest_config, event_bus, audit_logger, alpha_config):
        broker = PaperBrokerAdapter(market_price=100.0)
        portfolio_svc = PortfolioService(event_bus=event_bus, audit_logger=audit_logger, config=alpha_config)
        risk_engine = RiskEngine(portfolio_service=portfolio_svc, config=alpha_config, event_bus=event_bus, audit_logger=audit_logger)
        exec_svc = ExecutionService(broker=broker, event_bus=event_bus, audit_logger=audit_logger, config=alpha_config)
        signal_svc = SignalService(
            strategies=[_LongOnlyStrategy()],
            event_bus=event_bus,
            audit_logger=audit_logger,
            min_confidence=0.0,
        )
        cfg = BacktestConfig(
            start_date=datetime.date(2024, 1, 1),
            end_date=datetime.date(2024, 1, 3),
            symbols=["NIFTY", "BANKNIFTY"],
            timeframe="1d",
        )
        engine = BacktestEngine(
            signal_service=signal_svc,
            risk_engine=risk_engine,
            execution_service=exec_svc,
            portfolio_service=portfolio_svc,
            config=cfg,
            event_bus=event_bus,
            audit_logger=audit_logger,
            alpha_config=alpha_config,
        )
        candles = {
            "NIFTY": _make_series(
                "NIFTY",
                datetime.datetime(2024, 1, 1, 10, 0),
                count=60,
                start_close=100.0,
                step=0.2,
            ),
            "BANKNIFTY": _make_series(
                "BANKNIFTY",
                datetime.datetime(2024, 1, 1, 10, 0),
                count=60,
                start_close=500.0,
                step=1.0,
            ),
        }
        result = await engine.run(candles)
        # Engine gates signal evaluation behind MIN_LOOKBACK=55 (confidence engine's
        # 50-period EMA), so enough bars must be supplied for signals to fire.
        assert result.total_bars == 60
        assert len(result.trades) >= 1
        assert {t.instrument for t in result.trades} == {"NIFTY", "BANKNIFTY"}
