"""Find the actual max confidence the engine produces."""
import sys, os, logging
logging.disable(logging.CRITICAL)
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))
import datetime
from alpha.validation.data_cache import NiftyDataCache
from alpha.validation.validation import _build_backtest_services
from alpha.infrastructure.config.models import AlphaConfig

cache = NiftyDataCache()
candles = cache.load(start_date=datetime.date(2020,1,1), end_date=datetime.date(2026,12,31))

candles_by_instrument = {}
for c in candles:
    candles_by_instrument.setdefault(c.instrument, []).append(c)
nifty_candles = candles_by_instrument.get('NIFTY', [])

alpha_config = AlphaConfig()
alpha_config.signals.min_confidence = 0.0
signal_svc, _, _, _ = _build_backtest_services(
    strategy_ids=['ema_crossover_v1','rsi_mean_reversion_v1','breakout_v1','vwap_trend_v1','indicator_alignment_v1'],
    alpha_config=alpha_config, min_confidence=0.0)

import asyncio
max_scored_conf = 0.0
max_event_conf = 0.0
total_count = 0
for i in range(55, len(nifty_candles)):
    window = nifty_candles[i-55:i+1]
    # We need to intercept ScoredSignal confidence BEFORE _build_event divides by 100
    # But evaluate() only returns SignalEvents. Let's patch _build_event to capture.
    pass

# Better approach: use the confidence engine directly on all strategies
from alpha.intelligence.signals.confidence import ConfidenceScoringEngine
from alpha.intelligence.signals.scoring import ScoredSignal, SignalDirection, ReasonCode
from alpha.intelligence.signals.strategies.indicator_alignment import IndicatorAlignmentStrategy
from alpha.intelligence.signals.strategies import EmaCrossoverStrategy, RsiMeanReversionStrategy, BreakoutStrategy, VwapTrendStrategy

strategies = [
    IndicatorAlignmentStrategy(),
    EmaCrossoverStrategy(),
    RsiMeanReversionStrategy(),
    BreakoutStrategy(),
    VwapTrendStrategy(),
]

conf_engine = ConfidenceScoringEngine()
max_conf = 0.0
conf_values = []

for i in range(55, len(nifty_candles)):
    window = nifty_candles[i-55:i+1]
    for strat in strategies:
        try:
            scored = asyncio.get_event_loop().run_until_complete(
                strat.generate_signal(candles=window, run_id='test', request_id='test'))
        except:
            continue
        if scored is None:
            continue
        # Re-score with confidence engine
        result = conf_engine.score(scored, window)
        conf_values.append(result.confidence)
        if result.confidence > max_conf:
            max_conf = result.confidence

print(f"Total raw signals from all strategies: {len(conf_values)}")
print(f"Max confidence from engine: {max_conf}")
if conf_values:
    print(f"Confidence distribution:")
    buckets = {}
    for c in conf_values:
        b = int(c // 10) * 10
        buckets[b] = buckets.get(b, 0) + 1
    for b in sorted(buckets.keys()):
        print(f"  {b}-{b+10}: {buckets[b]} signals")
    
    above_85 = sum(1 for c in conf_values if c >= 85)
    above_80 = sum(1 for c in conf_values if c >= 80)
    above_75 = sum(1 for c in conf_values if c >= 75)
    above_70 = sum(1 for c in conf_values if c >= 70)
    print(f"\nSignals >= 85: {above_85}")
    print(f"Signals >= 80: {above_80}")
    print(f"Signals >= 75: {above_75}")
    print(f"Signals >= 70: {above_70}")
    print(f"Signals < 70: {len(conf_values) - above_70}")
