from __future__ import annotations

import datetime
from typing import Any

from alpha.backtest.exceptions import HistoricalDataError, InvalidBacktestConfiguration, ReplayError
from alpha.backtest.metrics import calculate_statistics
from alpha.backtest.models import (
    BacktestConfig,
    BacktestResult,
    EquityPoint,
    ExitReason,
    TradeRecord,
    _OpenTrade,
)
from alpha.common.events import ExecutionEvent, RiskDecision, SignalAction, SignalEvent
from alpha.common.events import OrderStatus as EventOrderStatus
from alpha.common.utils import generate_uuid
from alpha.execution.service import ExecutionService
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.intelligence.market_data.models import Candle
from alpha.intelligence.signals.service import SignalService
from alpha.portfolio.models import PositionStatus, Trade, TradeSide
from alpha.portfolio.service import PortfolioService
from alpha.risk.engine import RiskEngine

logger = get_logger(__name__)


class BacktestEngine:
    """Orchestrates a backtest using the same pipeline as production.

    Flow per bar::

        Candle → SignalService.evaluate()
               → RiskEngine.evaluate()
               → ExecutionService.execute()
               → PortfolioService.process_trade()
               → record TradeRecord + EquityPoint
    """

    def __init__(
        self,
        signal_service: SignalService,
        risk_engine: RiskEngine,
        execution_service: ExecutionService,
        portfolio_service: PortfolioService,
        config: BacktestConfig,
        event_bus: EventBus | None = None,
        audit_logger: AuditLogger | None = None,
        alpha_config: AlphaConfig | None = None,
        run_id: str = "",
        request_id: str = "",
    ) -> None:
        self._signal_service = signal_service
        self._risk_engine = risk_engine
        self._execution_service = execution_service
        self._portfolio_service = portfolio_service
        self._config = config
        self._event_bus = event_bus
        self._audit = audit_logger
        self._alpha_config = alpha_config or AlphaConfig()
        self._run_id = run_id or generate_uuid()
        self._request_id = request_id or self._run_id
        self._candle_history: dict[str, list[Candle]] = {}
        self._max_lookback = self._compute_max_lookback()

        self._validate_config()

    def _validate_config(self) -> None:
        if self._config.start_date >= self._config.end_date:
            raise InvalidBacktestConfiguration(
                f"start_date ({self._config.start_date}) must be before end_date ({self._config.end_date})"
            )
        if not self._config.symbols:
            raise InvalidBacktestConfiguration("At least one symbol required")

    def _compute_max_lookback(self) -> int:
        """Compute the maximum lookback required across all strategies."""
        # Minimum of 55 to account for confidence engine's 50-period EMA
        MIN_LOOKBACK = 55
        if self._signal_service is None:
            return MIN_LOOKBACK
        lookbacks: list[int] = []
        for strategy in self._signal_service._strategies.values():
            meta = strategy.meta
            lb = getattr(meta, "required_lookback", 30)
            lookbacks.append(lb)
        max_lb = max(lookbacks) if lookbacks else MIN_LOOKBACK
        return max(max_lb, MIN_LOOKBACK)

    async def run(
        self,
        candles_by_instrument: dict[str, list[Candle]],
    ) -> BacktestResult:
        """Run the backtest over historical candle data.

        Args:
            candles_by_instrument: Map of instrument → chronologically sorted candle list.

        Returns:
            Complete BacktestResult with statistics, trades, and equity curve.
        """
        self._validate_data(candles_by_instrument)

        sorted_bars = self._build_bar_index(candles_by_instrument)
        total_bars = len(sorted_bars)

        open_trades: dict[str, _OpenTrade] = {}
        completed_trades: list[TradeRecord] = []
        equity_curve: list[EquityPoint] = []
        max_equity = float(self._config.initial_capital)
        processed_bars = 0

        for bar_idx, (timestamp, instruments_at_bar) in enumerate(sorted_bars):
            if self._risk_engine.kill_switch_active:
                break
            instruments_for_timestamp = sorted(instruments_at_bar.keys())

            for instrument in instruments_for_timestamp:
                candle = instruments_at_bar[instrument]

                # Update broker with current market price
                broker = getattr(self._execution_service, '_broker', None)
                if broker is not None and hasattr(broker, 'set_market_price'):
                    broker.set_market_price(candle.close)

                # Mark-to-market open positions
                open_pos = self._portfolio_service.portfolio.get_instrument_position(instrument)
                if open_pos is not None:
                    self._portfolio_service.mark_to_market(instrument, candle.close)
                    self._update_open_trade_mae_mfe(open_trades, instrument, candle)

                # Accumulate candle history for rolling window
                history = self._candle_history.setdefault(instrument, [])
                history.append(candle)

                # Only evaluate signals if we have enough history
                if len(history) < self._max_lookback:
                    continue

                window = history[-self._max_lookback:]

                signals = await self._signal_service.evaluate(
                    candles=window,
                    instrument=instrument,
                    timeframe=self._config.timeframe,
                    request_id=self._request_id,
                )

                for signal in signals:
                    # Skip rejected signals — they should not be executed
                    if getattr(signal, "rejected", False):
                        continue

                    risk_snapshot_patch = {
                        "instrument": signal.instrument,
                        "strategy_id": signal.strategy_id,
                    }
                    self._patch_risk_snapshot(signal, risk_snapshot_patch)

                    decision = self._risk_engine.evaluate(signal, now=timestamp)

                    if decision.decision in (RiskDecision.APPROVED, RiskDecision.MODIFIED) and decision.approved_quantity > 0:
                        decision.risk_snapshot["instrument"] = signal.instrument
                        decision.risk_snapshot["strategy_id"] = signal.strategy_id

                        exec_event = await self._execution_service.execute(decision)

                        if exec_event and exec_event.status in (EventOrderStatus.FILLED, EventOrderStatus.PARTIALLY_FILLED):
                            self._process_execution(
                                exec_event=exec_event,
                                signal=signal,
                                timestamp=timestamp,
                                bar_idx=bar_idx,
                                open_trades=open_trades,
                                completed_trades=completed_trades,
                            )

            for pos in self._portfolio_service.portfolio.active_positions:
                if pos.instrument in instruments_at_bar:
                    self._portfolio_service.mark_to_market(pos.instrument, instruments_at_bar[pos.instrument].close)

            snapshot = self._portfolio_service.snapshot()
            equity = snapshot.total_value
            max_equity = max(max_equity, equity)
            dd = max_equity - equity
            dd_pct = (dd / max_equity * 100.0) if max_equity > 0 else 0.0

            equity_curve.append(EquityPoint(
                timestamp=timestamp,
                equity=round(equity, 2),
                cash=round(snapshot.cash, 2),
                exposure=round(snapshot.total_exposure, 2),
                unrealized_pnl=round(snapshot.total_unrealized_pnl, 2),
                drawdown=round(dd, 2),
                drawdown_pct=round(dd_pct, 4),
            ))

            processed_bars += 1

        self._close_open_positions_at_end(
            open_trades=open_trades,
            completed_trades=completed_trades,
            last_bar_idx=total_bars - 1,
            last_timestamp=sorted_bars[-1][0] if sorted_bars else datetime.datetime.now(),
            candles_by_instrument=candles_by_instrument,
        )

        self._record_risk_trade_results(completed_trades)

        stats = calculate_statistics(
            equity_curve=equity_curve,
            trades=completed_trades,
            initial_capital=self._config.initial_capital,
            total_bars=processed_bars,
            risk_free_rate=self._config.risk_free_rate,
        )

        return BacktestResult(
            config=self._config,
            statistics=stats,
            equity_curve=equity_curve,
            trades=completed_trades,
            total_bars=processed_bars,
            run_id=self._run_id,
            metadata={
                "request_id": self._request_id,
                "timestamp": datetime.datetime.utcnow().isoformat(),
                "bar_count": total_bars,
                "symbols": self._config.symbols,
                "timeframe": self._config.timeframe,
            },
        )

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _validate_data(self, candles_by_instrument: dict[str, list[Candle]]) -> None:
        if not candles_by_instrument:
            raise HistoricalDataError("No candle data provided")
        for instrument, candles in candles_by_instrument.items():
            if not candles:
                raise HistoricalDataError(f"No candles for {instrument}")
            for i in range(1, len(candles)):
                if candles[i].timestamp <= candles[i - 1].timestamp:
                    raise ReplayError(
                        f"Candles for {instrument} not in chronological order at index {i}"
                    )
            for c in candles:
                if c.low < 0 or c.high < 0 or c.close < 0 or c.volume < 0:
                    raise HistoricalDataError(f"Negative value in candle for {instrument}")
                if c.low > c.high:
                    raise HistoricalDataError(f"Low > high in candle for {instrument}")

    def _build_bar_index(
        self,
        candles_by_instrument: dict[str, list[Candle]],
    ) -> list[tuple[datetime.datetime, dict[str, Candle]]]:
        candle_map: dict[datetime.datetime, dict[str, Candle]] = {}
        for instrument, candles in candles_by_instrument.items():
            for candle in candles:
                ts = candle.timestamp
                if ts not in candle_map:
                    candle_map[ts] = {}
                candle_map[ts][instrument] = candle
        return sorted(candle_map.items(), key=lambda x: x[0])

    def _patch_risk_snapshot(self, signal: SignalEvent, snapshot: dict[str, Any]) -> None:
        snapshot["instrument"] = signal.instrument
        snapshot["strategy_id"] = signal.strategy_id

    def _update_open_trade_mae_mfe(
        self,
        open_trades: dict[str, _OpenTrade],
        instrument: str,
        candle: Candle,
    ) -> None:
        ot = open_trades.get(instrument)
        if ot is None:
            return
        if ot.side == "LONG":
            ot.mae = max(ot.mae, ot.entry_price - candle.low)
            ot.mfe = max(ot.mfe, candle.high - ot.entry_price)
        else:
            ot.mae = max(ot.mae, candle.high - ot.entry_price)
            ot.mfe = max(ot.mfe, ot.entry_price - candle.low)

    def _process_execution(
        self,
        exec_event: ExecutionEvent,
        signal: SignalEvent,
        timestamp: datetime.datetime,
        bar_idx: int,
        open_trades: dict[str, _OpenTrade],
        completed_trades: list[TradeRecord],
    ) -> None:
        trade_side = TradeSide.BUY if exec_event.side in (SignalAction.BUY, SignalAction.HOLD) else TradeSide.SELL
        commission = self._calculate_commission(exec_event.filled_quantity, exec_event.avg_price)

        trade = Trade(
            instrument=exec_event.instrument,
            side=trade_side,
            quantity=exec_event.filled_quantity,
            price=exec_event.avg_price,
            timestamp=timestamp,
            strategy_id=signal.strategy_id,
            commission=commission,
        )

        position = self._portfolio_service.process_trade(trade)

        if position.status == PositionStatus.OPEN:
            open_trades[exec_event.instrument] = _OpenTrade(
                instrument=exec_event.instrument,
                side="LONG" if trade_side == TradeSide.BUY else "SHORT",
                entry_time=timestamp,
                entry_price=exec_event.avg_price,
                quantity=exec_event.filled_quantity,
                entry_bar=bar_idx,
                strategy_id=signal.strategy_id,
            )
        else:
            record = self._close_trade(
                instrument=exec_event.instrument,
                exit_price=exec_event.avg_price,
                exit_time=timestamp,
                exit_bar=bar_idx,
                exit_reason=ExitReason.SIGNAL,
                open_trades=open_trades,
                completed_trades=completed_trades,
                is_full_close=(position.status == PositionStatus.CLOSED),
            )
            # Record trade result for risk engine immediately
            if record is not None and abs(record.pnl) > 0:
                try:
                    self._risk_engine._record_trade_result(record.pnl, timestamp=timestamp)
                except Exception:
                    logger.exception("Failed to record risk trade result for PnL=%.2f", record.pnl)

    def _close_trade(
        self,
        instrument: str,
        exit_price: float,
        exit_time: datetime.datetime,
        exit_bar: int,
        exit_reason: ExitReason,
        open_trades: dict[str, _OpenTrade],
        completed_trades: list[TradeRecord],
        is_full_close: bool = True,
    ) -> TradeRecord | None:
        if instrument not in open_trades:
            return None
        ot = open_trades.pop(instrument, None)
        if ot is None:
            return None

        if ot.side == "LONG":
            pnl = round((exit_price - ot.entry_price) * ot.quantity, 2)
            pnl_pct = round((exit_price - ot.entry_price) / ot.entry_price * 100, 4) if ot.entry_price > 0 else 0.0
        else:
            pnl = round((ot.entry_price - exit_price) * ot.quantity, 2)
            pnl_pct = round((ot.entry_price - exit_price) / ot.entry_price * 100, 4) if ot.entry_price > 0 else 0.0

        record = TradeRecord(
            entry_time=ot.entry_time,
            exit_time=exit_time,
            instrument=instrument,
            side=ot.side,
            entry_price=round(ot.entry_price, 2),
            exit_price=round(exit_price, 2),
            quantity=ot.quantity,
            pnl=pnl,
            pnl_pct=pnl_pct,
            mae=round(ot.mae, 2),
            mfe=round(ot.mfe, 2),
            holding_bars=exit_bar - ot.entry_bar,
            exit_reason=exit_reason.value,
            commission=0.0,
            entry_bar=ot.entry_bar,
            exit_bar=exit_bar,
            strategy_id=ot.strategy_id,
        )

        self._portfolio_service.portfolio.get_instrument_position(instrument)
        completed_trades.append(record)
        return record

    def _close_open_positions_at_end(
        self,
        open_trades: dict[str, _OpenTrade],
        completed_trades: list[TradeRecord],
        last_bar_idx: int,
        last_timestamp: datetime.datetime,
        candles_by_instrument: dict[str, list[Candle]],
    ) -> None:
        instruments_to_close = list(open_trades.keys())
        for instrument in instruments_to_close:
            last_price = 0.0
            if instrument in candles_by_instrument and candles_by_instrument[instrument]:
                last_price = candles_by_instrument[instrument][-1].close

            if last_price > 0:
                trade_side = TradeSide.SELL if open_trades[instrument].side == "LONG" else TradeSide.BUY
                commission = self._calculate_commission(open_trades[instrument].quantity, last_price)
                close_trade = Trade(
                    instrument=instrument,
                    side=trade_side,
                    quantity=open_trades[instrument].quantity,
                    price=last_price,
                    timestamp=last_timestamp,
                    commission=commission,
                )
                self._portfolio_service.process_trade(close_trade)

            self._close_trade(
                instrument=instrument,
                exit_price=last_price if last_price > 0 else 0.0,
                exit_time=last_timestamp,
                exit_bar=last_bar_idx,
                exit_reason=ExitReason.END_OF_DATA,
                open_trades=open_trades,
                completed_trades=completed_trades,
            )

    def _record_risk_trade_results(self, trades: list[TradeRecord]) -> None:
        for t in trades:
            if abs(t.pnl) > 0:
                try:
                    self._risk_engine._record_trade_result(t.pnl, timestamp=t.exit_time)
                except Exception:
                    logger.exception("Failed to record risk trade result for PnL=%.2f", t.pnl)

    def _calculate_commission(self, quantity: int, price: float) -> float:
        turnover = quantity * price
        pct_comm = turnover * self._config.commission_pct
        fixed_comm = self._config.commission_fixed
        return round(pct_comm + fixed_comm, 2)
