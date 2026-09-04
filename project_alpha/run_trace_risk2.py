"""Trace RiskEngine rejections during actual backtest."""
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
    alpha_config.signals.min_confidence = 0.0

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

    # Patch RiskEngine.evaluate to trace rejections with rule details
    original_risk_evaluate = risk_engine.evaluate
    rejection_counts = {}
    rejection_details = []

    def traced_risk_evaluate(signal, **kwargs):
        result = original_risk_evaluate(signal, **kwargs)
        if result.decision == RiskDecision.REJECTED:
            # Parse the reason to find which rule
            reason = result.reason
            # Try to identify the rule from the reason text
            rule_name = "unknown"
            for r in risk_engine._rules:
                rname = r.__class__.__name__
                if rname.lower().replace('rule', '') in reason.lower():
                    rule_name = rname
                    break
            # Fallback: use the first part of the reason
            if rule_name == "unknown":
                rule_name = reason.split(';')[0].split(':')[0].strip()[:50]

            rejection_counts[rule_name] = rejection_counts.get(rule_name, 0) + 1

            rejection_details.append({
                'strategy': signal.strategy_id,
                'action': signal.action.value,
                'confidence': signal.confidence,
                'quantity': signal.quantity,
                'metadata': dict(signal.metadata) if signal.metadata else {},
                'reason': reason,
                'rule': rule_name,
            })
        return result
    risk_engine.evaluate = traced_risk_evaluate

    result = await engine.run(candles_by_instrument)

    total_rejected = sum(rejection_counts.values())
    print(f"\n{'='*70}")
    print(f"  RISK ENGINE REJECTION BREAKDOWN (during actual backtest)")
    print(f"{'='*70}")
    print(f"  Total signals:     2722")
    print(f"  Total rejected:    {total_rejected}")
    print(f"  Total approved:    4")
    print(f"  Rejection rate:    {total_rejected/2722*100:.1f}%")

    print(f"\n  Rejections by rule:")
    sorted_rules = sorted(rejection_counts.items(), key=lambda x: -x[1])
    for rule_name, count in sorted_rules:
        pct = count / total_rejected * 100 if total_rejected > 0 else 0
        print(f"    {rule_name:<40} {count:>6}  ({pct:.1f}%)")

    # Show first 5 rejection details
    print(f"\n  Sample rejections (first 5):")
    for i, d in enumerate(rejection_details[:5]):
        print(f"\n  [{i+1}] Rule: {d['rule']}")
        print(f"      Strategy:   {d['strategy']}")
        print(f"      Action:     {d['action']}")
        print(f"      Confidence: {d['confidence']}")
        print(f"      Quantity:   {d['quantity']}")
        print(f"      Metadata:   {d['metadata']}")
        print(f"      Reason:     {d['reason']}")

    # Check what the portfolio state is
    print(f"\n  Portfolio state at end:")
    snapshot = portfolio_svc.snapshot()
    print(f"    Cash:           INR {snapshot.cash:,.0f}")
    print(f"    Total value:    INR {snapshot.total_value:,.0f}")
    print(f"    Total exposure: INR {snapshot.total_exposure:,.0f}")
    print(f"    Open positions: {len(portfolio_svc.portfolio.active_positions)}")
    for pos in portfolio_svc.portfolio.active_positions:
        print(f"      {pos.instrument}: {pos.side.value} qty={pos.quantity} avg_price={pos.avg_price:.2f}")


if __name__ == "__main__":
    asyncio.run(main())
