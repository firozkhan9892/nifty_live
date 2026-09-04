"""Diagnose signal generation and confidence rejection."""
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


async def main():
    cache = NiftyDataCache()
    candles = cache.load(start_date=datetime.date(2020,1,1), end_date=datetime.date(2026,12,31))

    candles_by_instrument = {}
    for c in candles:
        candles_by_instrument.setdefault(c.instrument, []).append(c)
    nifty_candles = candles_by_instrument.get('NIFTY', [])
    print(f'Total candles: {len(nifty_candles)}')

    strategy_ids = ['ema_crossover_v1','rsi_mean_reversion_v1','breakout_v1','vwap_trend_v1','indicator_alignment_v1']

    # Build signal service with confidence engine, min_confidence=70
    alpha_config = AlphaConfig()
    alpha_config.signals.min_confidence = 70.0
    signal_svc, _, _, _ = _build_backtest_services(
        strategy_ids=strategy_ids, alpha_config=alpha_config, min_confidence=70.0)

    print(f'Strategies: {list(signal_svc._strategies.keys())}')
    print(f'Min confidence: {signal_svc._min_confidence}')
    print(f'Confidence engine: {signal_svc._confidence_engine is not None}')
    print()

    # Scan with confidence engine
    accepted = 0
    for i in range(55, len(nifty_candles)):
        window = nifty_candles[i-55:i+1]
        results = await signal_svc.evaluate(candles=window, instrument='NIFTY', timeframe='1d', request_id='diag')
        for signal in results:
            accepted += 1
            print(f'  i={i} ACCEPTED: {signal.action.value} conf={signal.confidence:.1f} strat={signal.strategy_id}')

    print(f'\nTotal accepted (conf_engine, min_conf=70): {accepted}')

    # Now: build with min_confidence=0 to capture ALL signals from confidence engine
    alpha_config2 = AlphaConfig()
    alpha_config2.signals.min_confidence = 0.0
    signal_svc2, _, _, _ = _build_backtest_services(
        strategy_ids=strategy_ids, alpha_config=alpha_config2, min_confidence=0.0)

    all_signals = []
    for i in range(55, len(nifty_candles)):
        window = nifty_candles[i-55:i+1]
        results = await signal_svc2.evaluate(candles=window, instrument='NIFTY', timeframe='1d', request_id='diag2')
        for signal in results:
            all_signals.append((i, signal))

    print(f'\nTotal signals (conf_engine, min_conf=0): {len(all_signals)}')
    conf_values = [s.confidence for _, s in all_signals]
    if conf_values:
        print(f'Confidence range: {min(conf_values):.1f} - {max(conf_values):.1f}')
        print(f'Mean confidence: {sum(conf_values)/len(conf_values):.1f}')

        # Distribution
        buckets = {}
        for c in conf_values:
            b = int(c // 10) * 10
            buckets[b] = buckets.get(b, 0) + 1
        print(f'Confidence distribution:')
        for b in sorted(buckets.keys()):
            print(f'  {b}-{b+10}: {buckets[b]} signals')

        # Show first 20 signals with confidence breakdown
        print(f'\nFirst 20 signals with metadata:')
        for idx, (i, signal) in enumerate(all_signals[:20]):
            components = signal.metadata.get('confidence_components', {})
            adjustments = signal.metadata.get('confidence_adjustments', [])
            print(f'  [{idx+1}] i={i} {signal.action.value} conf={signal.confidence:.1f} strat={signal.strategy_id}')
            print(f'      components: {components}')
            print(f'      adjustments: {adjustments}')
    else:
        print('NO signals generated at all!')


if __name__ == "__main__":
    asyncio.run(main())
