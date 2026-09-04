"""Multi-threshold backtest comparison."""
import asyncio
import datetime
import sys
import os
import logging

logging.disable(logging.CRITICAL)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from alpha.validation.data_cache import NiftyDataCache
from alpha.validation.validation import _build_backtest_services, _compute_composite_score
from alpha.backtest.engine import BacktestEngine
from alpha.backtest.models import BacktestConfig, BacktestMode
from alpha.infrastructure.config.models import AlphaConfig


async def run_backtest(candles, min_confidence):
    alpha_config = AlphaConfig()
    alpha_config.signals.min_confidence = min_confidence

    strategy_ids = [
        "ema_crossover_v1",
        "rsi_mean_reversion_v1",
        "breakout_v1",
        "vwap_trend_v1",
        "indicator_alignment_v1",
    ]

    signal_svc, risk_engine, exec_svc, portfolio_svc = _build_backtest_services(
        strategy_ids=strategy_ids,
        alpha_config=alpha_config,
        min_confidence=min_confidence,
    )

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
    )
    engine._max_lookback = max(engine._max_lookback, 55)

    candles_by_instrument = {}
    for c in candles:
        candles_by_instrument.setdefault(c.instrument, []).append(c)

    result = await engine.run(candles_by_instrument)
    return result


def print_stats(label, stats, trades):
    print(f"\n{'='*60}")
    print(f"  {label}")
    print(f"{'='*60}")
    print(f"  Total Trades:      {stats.total_trades}")
    print(f"  Winners:           {stats.winners}")
    print(f"  Losers:            {stats.losers}")
    print(f"  Win Rate:          {stats.win_rate:.1%}")
    print(f"  Profit Factor:     {stats.profit_factor:.2f}")
    print(f"  Net P&L:           INR {stats.final_capital - 1_000_000:,.0f}")
    print(f"  Final Capital:     INR {stats.final_capital:,.0f}")
    print(f"  Total Return:      {stats.total_return_pct:.2f}%")
    print(f"  Max Drawdown:      {stats.max_drawdown_pct:.2f}%")
    print(f"  Sharpe Ratio:      {stats.sharpe_ratio:.2f}")
    print(f"  Sortino Ratio:     {stats.sortino_ratio:.2f}")
    print(f"  Expectancy/Trade:  INR {stats.expectancy:,.0f}")
    print(f"  Avg Win:           INR {stats.avg_win:,.0f}")
    print(f"  Avg Loss:          INR {stats.avg_loss:,.0f}")
    print(f"  Avg Holding Bars:  {stats.avg_holding_bars:.1f}")
    print(f"  Exposure %:        {stats.exposure_pct:.1f}%")
    composite = _compute_composite_score(stats)
    print(f"  Composite Score:   {composite:.3f}")

    # Trade details
    if trades:
        print(f"\n  Trade Details:")
        for t in trades:
            pnl_str = f"INR {t.pnl:>+12,.0f}" if t.pnl != 0 else "INR          0"
            exit_time_str = str(t.exit_time) if t.exit_time else "OPEN"
            print(f"    {t.entry_time} -> {exit_time_str:>10}  "
                  f"{t.side:>4} {t.instrument}  "
                  f"entry={t.entry_price:>10,.2f}  "
                  f"exit={t.exit_price:>10,.2f}  "
                  f"{pnl_str}  "
                  f"reason={t.exit_reason or 'N/A'}")


async def main():
    cache = NiftyDataCache()
    candles = cache.load(start_date=datetime.date(2020, 1, 1), end_date=datetime.date(2026, 12, 31))

    thresholds = [70, 75, 80, 85]
    results = {}

    for threshold in thresholds:
        result = await run_backtest(candles, float(threshold))
        results[threshold] = result
        print_stats(f"min_confidence={threshold}", result.statistics, result.trades)

    # Comparison table
    print(f"\n{'='*60}")
    print(f"  THRESHOLD COMPARISON")
    print(f"{'='*60}")
    print(f"  {'Threshold':>10} {'Trades':>7} {'Win%':>7} {'PF':>7} {'Net P&L':>14} {'MaxDD%':>8} {'Sharpe':>8} {'Composite':>10}")
    print(f"  {'-'*10} {'-'*7} {'-'*7} {'-'*7} {'-'*14} {'-'*8} {'-'*8} {'-'*10}")
    for t in thresholds:
        s = results[t].statistics
        c = _compute_composite_score(s)
        net = s.final_capital - 1_000_000
        print(f"  {t:>10} {s.total_trades:>7} {s.win_rate*100:>6.1f}% {s.profit_factor:>7.2f} "
              f"INR {net:>+11,.0f} {s.max_drawdown_pct:>7.2f}% {s.sharpe_ratio:>8.2f} {c:>10.3f}")


if __name__ == "__main__":
    asyncio.run(main())
