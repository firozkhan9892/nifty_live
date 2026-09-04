"""Backtest comparison: min_confidence=85 vs min_confidence=70."""

import asyncio
import datetime
import sys
import os
import logging

# Suppress all logging
logging.disable(logging.CRITICAL)

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from alpha.validation.data_cache import NiftyDataCache
from alpha.validation.validation import _build_backtest_services, _compute_composite_score
from alpha.backtest.engine import BacktestEngine
from alpha.backtest.models import BacktestConfig, BacktestMode
from alpha.infrastructure.config.models import AlphaConfig


async def run_single_backtest(candles, min_confidence):
    """Run one backtest and return statistics."""
    strategy_ids = [
        "ema_crossover_v1",
        "rsi_mean_reversion_v1",
        "breakout_v1",
        "vwap_trend_v1",
        "indicator_alignment_v1",
    ]

    alpha_config = AlphaConfig()
    alpha_config.signals.min_confidence = min_confidence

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


def print_stats(label, stats):
    """Print key statistics."""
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


async def main():
    print("Loading historical data...")
    cache = NiftyDataCache()
    candles = cache.load(
        start_date=datetime.date(2020, 1, 1),
        end_date=datetime.date(2026, 12, 31),
    )
    print(f"Loaded {len(candles)} candles")

    # Config A: min_confidence = 85
    print("\nRunning backtest A: min_confidence=85...")
    result_a = await run_single_backtest(candles, 85.0)
    print_stats("Config A: min_confidence=85", result_a.statistics)

    # Config B: min_confidence = 70
    print("\nRunning backtest B: min_confidence=70...")
    result_b = await run_single_backtest(candles, 70.0)
    print_stats("Config B: min_confidence=70", result_b.statistics)

    # Comparison
    sa = result_a.statistics
    sb = result_b.statistics

    print(f"\n{'='*60}")
    print(f"  COMPARISON")
    print(f"{'='*60}")
    print(f"  {'Metric':<25} {'Conf=85':>12} {'Conf=70':>12} {'Delta':>12}")
    print(f"  {'-'*25} {'-'*12} {'-'*12} {'-'*12}")

    def cmp(name, va, vb, fmt=".1f", pct=False):
        delta = vb - va
        suffix = "%" if pct else ""
        print(f"  {name:<25} {va:>11{fmt}}{suffix} {vb:>11{fmt}}{suffix} {delta:>+11{fmt}}{suffix}")

    cmp("Total Trades", sa.total_trades, sb.total_trades, "d")
    cmp("Win Rate", sa.win_rate * 100, sb.win_rate * 100, ".1f", True)
    cmp("Profit Factor", sa.profit_factor, sb.profit_factor, ".2f")
    cmp("Max Drawdown %", sa.max_drawdown_pct, sb.max_drawdown_pct, ".2f", True)
    cmp("Net P&L (INR)", sa.final_capital - 1_000_000, sb.final_capital - 1_000_000, ",.0f")
    cmp("Sharpe Ratio", sa.sharpe_ratio, sb.sharpe_ratio, ".2f")
    cmp("Sortino Ratio", sa.sortino_ratio, sb.sortino_ratio, ".2f")
    cmp("Expectancy/Trade", sa.expectancy, sb.expectancy, ",.0f")

    composite_a = _compute_composite_score(sa)
    composite_b = _compute_composite_score(sb)
    print(f"\n  Composite Score:  A={composite_a:.3f}  B={composite_b:.3f}")

    # Strategy breakdown for Config B
    print(f"\n{'='*60}")
    print(f"  STRATEGY BREAKDOWN (Config B)")
    print(f"{'='*60}")
    strategy_trades = {}
    for t in result_b.trades:
        sid = t.strategy_id or "unknown"
        if sid not in strategy_trades:
            strategy_trades[sid] = {"trades": 0, "wins": 0, "pnl": 0.0}
        strategy_trades[sid]["trades"] += 1
        if t.pnl > 0:
            strategy_trades[sid]["wins"] += 1
        strategy_trades[sid]["pnl"] += t.pnl

    for sid, data in sorted(strategy_trades.items()):
        wr = data["wins"] / data["trades"] * 100 if data["trades"] > 0 else 0
        print(f"  {sid}: {data['trades']} trades, {wr:.0f}% win rate, P&L INR {data['pnl']:,.0f}")


if __name__ == "__main__":
    asyncio.run(main())
