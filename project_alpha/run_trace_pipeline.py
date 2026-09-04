"""Trace the full BacktestEngine pipeline to find where signals are lost."""
import asyncio
import datetime
import sys
import os
import logging

logging.disable(logging.CRITICAL)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from alpha.validation.data_cache import NiftyDataCache
from alpha.validation.validation import _build_backtest_services
from alpha.infrastructure.config.models import AlphaConfig
from alpha.backtest.engine import BacktestEngine
from alpha.backtest.models import BacktestConfig, BacktestMode
from alpha.common.events import RiskDecision


async def main():
    cache = NiftyDataCache()
    candles = cache.load(start_date=datetime.date(2020,1,1), end_date=datetime.date(2026,12,31))

    alpha_config = AlphaConfig()
    alpha_config.signals.min_confidence = 0.0  # Accept all signals

    strategy_ids = ['ema_crossover_v1','rsi_mean_reversion_v1','breakout_v1','vwap_trend_v1','indicator_alignment_v1']
    signal_svc, risk_engine, exec_svc, portfolio_svc = _build_backtest_services(
        strategy_ids=strategy_ids, alpha_config=alpha_config, min_confidence=0.0)

    config = BacktestConfig(
        start_date=datetime.date(2020, 1, 1),
        end_date=datetime.date(2026, 12, 31),
        initial_capital=1_000_000.0,
        symbols=["NIFTY"],
        timeframe="1d",
        execution_mode=BacktestMode.PAPER,
        lot_size=75,
    )

    engine = BacktestEngine(
        signal_service=signal_svc,
        risk_engine=risk_engine,
        execution_service=exec_svc,
        portfolio_service=portfolio_svc,
        config=config,
        alpha_config=alpha_config,
    )
    engine._max_lookback = max(engine._max_lookback, 55)

    candles_by_instrument = {}
    for c in candles:
        candles_by_instrument.setdefault(c.instrument, []).append(c)

    # Instrument the backtest engine to trace each step
    signal_count = 0
    risk_approved = 0
    risk_rejected = 0
    risk_modified = 0
    exec_filled = 0
    exec_rejected = 0
    position_open = 0
    position_close = 0
    already_open = 0

    original_process_execution = engine._process_execution

    def traced_process_execution(exec_event, signal, timestamp, bar_idx, open_trades, completed_trades):
        nonlocal position_open, position_close
        from alpha.portfolio.models import PositionStatus
        position = portfolio_svc.portfolio.get_instrument_position(exec_event.instrument)
        if position is not None and position.status == PositionStatus.OPEN:
            position_close += 1
        else:
            position_open += 1
        return original_process_execution(exec_event, signal, timestamp, bar_idx, open_trades, completed_trades)

    engine._process_execution = traced_process_execution

    # Patch risk_engine.evaluate to trace
    original_risk_evaluate = risk_engine.evaluate
    def traced_risk_evaluate(signal):
        nonlocal risk_approved, risk_rejected, risk_modified
        result = original_risk_evaluate(signal)
        if result.decision == RiskDecision.APPROVED:
            risk_approved += 1
        elif result.decision == RiskDecision.REJECTED:
            risk_rejected += 1
        elif result.decision == RiskDecision.MODIFIED:
            risk_modified += 1
        return result
    risk_engine.evaluate = traced_risk_evaluate

    # Patch signal service to trace
    original_signal_evaluate = signal_svc.evaluate
    async def traced_signal_evaluate(*args, **kwargs):
        nonlocal signal_count
        result = await original_signal_evaluate(*args, **kwargs)
        signal_count += len(result)
        return result
    signal_svc.evaluate = traced_signal_evaluate

    # Patch execution service to trace
    original_exec_execute = exec_svc.execute
    async def traced_exec_execute(decision):
        nonlocal exec_filled, exec_rejected
        result = await original_exec_execute(decision)
        if result is not None and hasattr(result, 'status'):
            from alpha.common.events import OrderStatus
            if result.status in (OrderStatus.FILLED, OrderStatus.PARTIALLY_FILLED):
                exec_filled += 1
            else:
                exec_rejected += 1
        else:
            exec_rejected += 1
        return result
    exec_svc.execute = traced_exec_execute

    # Run backtest
    result = await engine.run(candles_by_instrument)

    print(f"\n{'='*70}")
    print(f"  BACKTEST PIPELINE TRACE (min_confidence=0)")
    print(f"{'='*70}")
    print(f"  SignalService.evaluate() calls:  signals returned: {signal_count}")
    print(f"  RiskEngine.evaluate() approved:  {risk_approved}")
    print(f"  RiskEngine.evaluate() rejected:  {risk_rejected}")
    print(f"  RiskEngine.evaluate() modified:  {risk_modified}")
    print(f"  ExecutionService.execute() filled: {exec_filled}")
    print(f"  ExecutionService.execute() rejected: {exec_rejected}")
    print(f"  Position opened:                 {position_open}")
    print(f"  Position closed:                 {position_close}")
    print(f"  Completed trades:                {len(result.trades)}")
    print(f"  Total bars processed:            {result.total_bars}")
    print(f"  Final capital:                   INR {result.statistics.final_capital:,.0f}")

    # Now check: how many unique signals does the backtest see?
    # The issue might be that signals arrive but open_trades already has a position
    print(f"\n  Checking open_trades state...")
    # The engine should have open_trades populated
    print(f"  (open_trades tracked internally)")

    # The key question: why does signal_count > risk_approved + risk_rejected?
    print(f"\n  Pipeline efficiency:")
    if signal_count > 0:
        print(f"    Signals -> Risk:        {risk_approved + risk_rejected}/{signal_count} ({(risk_approved+risk_rejected)/signal_count*100:.1f}%)")
    if risk_approved > 0:
        print(f"    Risk approved -> Exec:  {exec_filled + exec_rejected}/{risk_approved} ({(exec_filled+exec_rejected)/risk_approved*100:.1f}%)")
    if exec_filled > 0:
        print(f"    Exec filled -> Trades:  {len(result.trades)}/{exec_filled} ({len(result.trades)/exec_filled*100:.1f}%)")


if __name__ == "__main__":
    asyncio.run(main())
