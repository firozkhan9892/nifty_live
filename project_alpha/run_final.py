import asyncio, sys, os, time
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
os.environ.setdefault("ALPHA_CONFIG_PATH", "config/alpha.yaml")

import logging
logging.disable(logging.CRITICAL)

from alpha.infrastructure.config.models import AlphaConfig
from alpha.validation.data_cache import NiftyDataCache
from alpha.validation.validation import _build_backtest_services
from alpha.backtest.engine import BacktestEngine
from alpha.backtest.models import BacktestConfig

ALL_STRATEGIES = [
    "ema_crossover_v1", "rsi_mean_reversion_v1", "breakout_v1",
    "vwap_trend_v1", "indicator_alignment_v1",
]

async def run():
    config = AlphaConfig()
    config.risk.max_portfolio_exposure_pct = 90.0

    cache = NiftyDataCache()
    candles = cache.load()
    print(f"[DATA] {len(candles)} candles", flush=True)

    bt_config = BacktestConfig(
        start_date=candles[0].timestamp.date(),
        end_date=candles[-1].timestamp.date(),
        initial_capital=1_000_000.0, lot_size=75,
    )

    # Run COMBINED at threshold 70 (best prior result)
    t0 = time.time()
    signal_svc, risk_engine, exec_svc, portfolio_svc = _build_backtest_services(
        ALL_STRATEGIES, config, min_confidence=70,
    )
    engine = BacktestEngine(
        signal_service=signal_svc, risk_engine=risk_engine,
        execution_service=exec_svc, portfolio_service=portfolio_svc,
        config=bt_config, alpha_config=config,
    )
    result = await engine.run({"NIFTY": candles})
    elapsed = time.time() - t0
    s = result.statistics
    trades = len(result.trades)

    print(f"\n{'='*60}", flush=True)
    print(f"  COMBINED @ min_confidence=70  ({elapsed:.0f}s)", flush=True)
    print(f"{'='*60}", flush=True)
    if trades > 0:
        print(f"  Trades:     {trades}", flush=True)
        print(f"  Win Rate:   {s.win_rate:.0%}", flush=True)
        print(f"  PF:         {s.profit_factor:.2f}", flush=True)
        print(f"  Sharpe:     {s.sharpe_ratio:.2f}", flush=True)
        print(f"  Max DD:     {s.max_drawdown_pct:.1f}%", flush=True)
        print(f"  Return:     {s.total_return_pct:.1f}%", flush=True)
        print(f"  Expectancy: {s.expectancy:,.0f} INR", flush=True)
        print(f"\n  Trade Details:", flush=True)
        for i, t in enumerate(result.trades):
            print(f"    #{i+1}: {t.side} @ {t.entry_price:,.0f} -> {t.exit_price:,.0f} "
                  f"PnL={t.pnl:+,.0f} ({t.exit_reason}) [{t.holding_bars} bars]", flush=True)
    else:
        print(f"  No trades generated", flush=True)

    # Also run each strategy individually at 70
    print(f"\n{'='*60}", flush=True)
    print(f"  Individual strategies @ min_confidence=70", flush=True)
    print(f"{'='*60}", flush=True)
    for strat_id in ALL_STRATEGIES:
        try:
            t1 = time.time()
            ss, re, es, ps = _build_backtest_services([strat_id], config, min_confidence=70)
            eng = BacktestEngine(
                signal_service=ss, risk_engine=re,
                execution_service=es, portfolio_service=ps,
                config=bt_config, alpha_config=config,
            )
            r = await eng.run({"NIFTY": candles})
            el = time.time() - t1
            tr = len(r.trades)
            if tr > 0:
                print(f"  {strat_id:30s}  trades={tr:3d}  WR={r.statistics.win_rate:.0%}  "
                      f"PF={r.statistics.profit_factor:.2f}  Sharpe={r.statistics.sharpe_ratio:.2f}  "
                      f"MaxDD={r.statistics.max_drawdown_pct:.1f}%  Return={r.statistics.total_return_pct:.1f}%  "
                      f"({el:.0f}s)", flush=True)
            else:
                print(f"  {strat_id:30s}  trades=0  ({el:.0f}s)", flush=True)
        except Exception as e:
            print(f"  {strat_id:30s}  ERROR: {e}", flush=True)

if __name__ == "__main__":
    asyncio.run(run())
