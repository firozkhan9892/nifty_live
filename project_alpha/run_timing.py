import asyncio, sys, os, time, logging
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
os.environ.setdefault("ALPHA_CONFIG_PATH", "config/alpha.yaml")

# Suppress all logging
for name in logging.Logger.manager.loggerDict:
    logging.getLogger(name).setLevel(logging.CRITICAL)
logging.getLogger().setLevel(logging.CRITICAL)

from alpha.infrastructure.config.models import AlphaConfig
from alpha.validation.data_cache import NiftyDataCache
from alpha.validation.validation import _build_backtest_services
from alpha.backtest.engine import BacktestEngine
from alpha.backtest.models import BacktestConfig

async def run():
    t0 = time.time()
    config = AlphaConfig()
    config.risk.max_portfolio_exposure_pct = 90.0

    cache = NiftyDataCache()
    candles = cache.load()
    print(f"[DATA] {len(candles)} candles loaded ({time.time()-t0:.1f}s)", flush=True)

    bt_config = BacktestConfig(
        start_date=candles[0].timestamp.date(),
        end_date=candles[-1].timestamp.date(),
        initial_capital=1_000_000.0, lot_size=75,
    )

    # Test one strategy at threshold=70
    t1 = time.time()
    signal_svc, risk_engine, exec_svc, portfolio_svc = _build_backtest_services(
        ["indicator_alignment_v1"], config, min_confidence=70,
    )
    print(f"[BUILD] Services built ({time.time()-t1:.1f}s)", flush=True)

    t2 = time.time()
    engine = BacktestEngine(
        signal_service=signal_svc, risk_engine=risk_engine,
        execution_service=exec_svc, portfolio_service=portfolio_svc,
        config=bt_config, alpha_config=config,
    )
    result = await engine.run({"NIFTY": candles})
    elapsed = time.time()-t2
    s = result.statistics
    trades = len(result.trades)
    print(f"[RESULT] indicator_alignment @70: {trades} trades, WR={s.win_rate:.0%}, "
          f"PF={s.profit_factor:.2f}, Sharpe={s.sharpe_ratio:.2f}, "
          f"MaxDD={s.max_drawdown_pct:.1f}%, Return={s.total_return_pct:.1f}% "
          f"({elapsed:.1f}s)", flush=True)

    if trades > 0:
        for t in result.trades[:5]:
            print(f"  TRADE: {t.side} @ {t.entry_price:.0f} -> {t.exit_price:.0f} "
                  f"PnL={t.pnl:+.0f} ({t.exit_reason})")

if __name__ == "__main__":
    asyncio.run(run())
