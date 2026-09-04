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

    bt_config = BacktestConfig(
        start_date=candles[0].timestamp.date(),
        end_date=candles[-1].timestamp.date(),
        initial_capital=1_000_000.0, lot_size=75,
    )

    print(f"{'Threshold':>10} | {'Trades':>6} | {'WR%':>5} | {'PF':>8} | {'Sharpe':>7} | {'MaxDD%':>7} | {'Return%':>8} | {'Time':>6}")
    print("-" * 80)

    for threshold in [60, 65, 70, 75, 80]:
        t0 = time.time()
        signal_svc, risk_engine, exec_svc, portfolio_svc = _build_backtest_services(
            ALL_STRATEGIES, config, min_confidence=threshold,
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

        if trades > 0:
            print(f"{threshold:>10} | {trades:>6} | {s.win_rate:>4.0%} | {s.profit_factor:>8.2f} | {s.sharpe_ratio:>7.2f} | {s.max_drawdown_pct:>6.1f}% | {s.total_return_pct:>7.1f}% | {elapsed:>5.0f}s")
        else:
            print(f"{threshold:>10} | {trades:>6} |   N/A |      N/A |     N/A |     N/A |      N/A | {elapsed:>5.0f}s")

if __name__ == "__main__":
    asyncio.run(run())
