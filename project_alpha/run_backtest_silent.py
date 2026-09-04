import asyncio, sys, os, logging
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
os.environ.setdefault("ALPHA_CONFIG_PATH", "config/alpha.yaml")

# Silence ALL logging to speed up the backtest
logging.disable(logging.CRITICAL)

from alpha.infrastructure.config.models import AlphaConfig
from alpha.validation.data_cache import NiftyDataCache
from alpha.validation.validation import _build_backtest_services
from alpha.backtest.engine import BacktestEngine
from alpha.backtest.models import BacktestConfig

async def run():
    config = AlphaConfig()
    config.risk.max_portfolio_exposure_pct = 90.0

    cache = NiftyDataCache()
    candles = cache.load()
    print(f"[DATA] {len(candles)} candles loaded")
    if not candles:
        return

    strategies = [
        "ema_crossover_v1", "rsi_mean_reversion_v1", "breakout_v1",
        "vwap_trend_v1", "indicator_alignment_v1",
    ]
    thresholds = [70, 75, 80]

    for threshold in thresholds:
        print(f"\n{'='*70}")
        print(f"  MIN_CONFIDENCE = {threshold}%")
        print(f"{'='*70}")

        for strat_id in strategies:
            try:
                signal_svc, risk_engine, exec_svc, portfolio_svc = _build_backtest_services(
                    [strat_id], config, min_confidence=threshold,
                )
                bt_config = BacktestConfig(
                    start_date=candles[0].timestamp.date(),
                    end_date=candles[-1].timestamp.date(),
                    initial_capital=1_000_000.0, lot_size=75,
                )
                engine = BacktestEngine(
                    signal_service=signal_svc, risk_engine=risk_engine,
                    execution_service=exec_svc, portfolio_service=portfolio_svc,
                    config=bt_config, alpha_config=config,
                )
                result = await engine.run({"NIFTY": candles})
                s = result.statistics
                trades = len(result.trades)
                if trades > 0:
                    print(f"  {strat_id:30s}  trades={trades:3d}  WR={s.win_rate:.0%}  "
                          f"PF={s.profit_factor:.2f}  Sharpe={s.sharpe_ratio:.2f}  "
                          f"MaxDD={s.max_drawdown_pct:.1f}%  Return={s.total_return_pct:.1f}%")
                else:
                    print(f"  {strat_id:30s}  trades=0")
            except Exception as e:
                print(f"  {strat_id:30s}  ERROR: {e}")

        # Combined
        try:
            signal_svc, risk_engine, exec_svc, portfolio_svc = _build_backtest_services(
                strategies, config, min_confidence=threshold,
            )
            bt_config = BacktestConfig(
                start_date=candles[0].timestamp.date(),
                end_date=candles[-1].timestamp.date(),
                initial_capital=1_000_000.0, lot_size=75,
            )
            engine = BacktestEngine(
                signal_service=signal_svc, risk_engine=risk_engine,
                execution_service=exec_svc, portfolio_service=portfolio_svc,
                config=bt_config, alpha_config=config,
            )
            result = await engine.run({"NIFTY": candles})
            s = result.statistics
            trades = len(result.trades)
            if trades > 0:
                print(f"  {'COMBINED':30s}  trades={trades:3d}  WR={s.win_rate:.0%}  "
                      f"PF={s.profit_factor:.2f}  Sharpe={s.sharpe_ratio:.2f}  "
                      f"MaxDD={s.max_drawdown_pct:.1f}%  Return={s.total_return_pct:.1f}%")
            else:
                print(f"  {'COMBINED':30s}  trades=0")
        except Exception as e:
            print(f"  {'COMBINED':30s}  ERROR: {e}")

if __name__ == "__main__":
    asyncio.run(run())
