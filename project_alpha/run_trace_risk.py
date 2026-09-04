"""Trace every RiskEngine rejection with full metadata."""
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
from alpha.common.events import SignalEvent, SignalAction
from alpha.intelligence.signals.service import SignalService
from alpha.intelligence.signals.confidence import ConfidenceScoringEngine
from alpha.risk.engine import RiskEngine
from alpha.risk.rules import (
    KillSwitchRule, MaxPositionSizeRule, MaxOpenPositionsRule,
    MaxExposureRule, MaxDailyLossRule, MaxDrawdownRule,
    PerTradeRiskRule, CooldownRule
)
from alpha.portfolio.service import PortfolioService
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.infrastructure.logging.audit import AuditLogger


async def main():
    cache = NiftyDataCache()
    candles = cache.load(start_date=datetime.date(2020,1,1), end_date=datetime.date(2026,12,31))

    candles_by_instrument = {}
    for c in candles:
        candles_by_instrument.setdefault(c.instrument, []).append(c)
    nifty_candles = candles_by_instrument.get('NIFTY', [])

    # Build services
    alpha_config = AlphaConfig()
    alpha_config.signals.min_confidence = 0.0  # Accept all signals
    signal_svc, _, _, _ = _build_backtest_services(
        strategy_ids=['ema_crossover_v1','rsi_mean_reversion_v1','breakout_v1','vwap_trend_v1','indicator_alignment_v1'],
        alpha_config=alpha_config, min_confidence=0.0)

    # Build a SEPARATE risk engine for tracing (not the one inside the backtest)
    event_bus = EventBus()
    audit_logger = AuditLogger()
    portfolio_svc = PortfolioService(event_bus=event_bus, audit_logger=audit_logger, config=alpha_config)
    risk_engine = RiskEngine(
        portfolio_service=portfolio_svc,
        config=alpha_config,
        event_bus=event_bus,
        audit_logger=audit_logger,
    )

    # Patch each rule to capture rejections
    rule_rejections = {}
    rule_passes = {}
    rejection_details = []

    original_evaluates = {}
    for rule in risk_engine._rules:
        rule_name = rule.__class__.__name__
        rule_rejections[rule_name] = 0
        rule_passes[rule_name] = 0
        original_evaluates[rule_name] = rule.check

    # Trace each signal
    total_signals = 0
    risk_approved = 0
    risk_rejected = 0
    risk_modified = 0

    for i in range(55, len(nifty_candles)):
        window = nifty_candles[i-55:i+1]
        signals = await signal_svc.evaluate(
            candles=window, instrument='NIFTY', timeframe='1d', request_id=f'trace_{i}')

        for signal in signals:
            total_signals += 1
            # Manually trace through each rule
            portfolio = portfolio_svc.portfolio
            reject_reasons = []
            approved_qty = signal.quantity

            for rule in risk_engine._rules:
                rule_name = rule.__class__.__name__
                try:
                    verdict = rule.check(signal, portfolio)
                except Exception as e:
                    rule_passes[rule_name] += 1
                    continue

                if not verdict.approved:
                    rule_rejections[rule_name] += 1
                    reject_reasons.append((rule_name, verdict.reason))
                    if verdict.approved_quantity is not None:
                        approved_qty = min(approved_qty, verdict.approved_quantity)
                else:
                    rule_passes[rule_name] += 1

            if reject_reasons:
                risk_rejected += 1
                # Get the FIRST rule that rejected (the primary blocker)
                primary_rule, primary_reason = reject_reasons[0]
                rejection_details.append({
                    'bar': i,
                    'timestamp': str(nifty_candles[i].timestamp),
                    'strategy': signal.strategy_id,
                    'action': signal.action.value,
                    'confidence': signal.confidence,
                    'quantity': signal.quantity,
                    'metadata': dict(signal.metadata),
                    'primary_rule': primary_rule,
                    'primary_reason': primary_reason,
                    'all_rejections': reject_reasons,
                    'portfolio_exposure': portfolio.total_exposure,
                    'portfolio_value': portfolio.total_value,
                    'portfolio_cash': portfolio.cash,
                })
            else:
                risk_approved += 1

    # Print summary
    print(f"\n{'='*70}")
    print(f"  RISK ENGINE REJECTION TRACE")
    print(f"{'='*70}")
    print(f"  Total signals evaluated:   {total_signals}")
    print(f"  Risk approved:             {risk_approved}")
    print(f"  Risk rejected:             {risk_rejected}")
    print(f"  Approval rate:             {risk_approved/total_signals*100:.1f}%")
    print(f"  Rejection rate:            {risk_rejected/total_signals*100:.1f}%")

    print(f"\n{'='*70}")
    print(f"  REJECTIONS BY RULE")
    print(f"{'='*70}")
    sorted_rules = sorted(rule_rejections.items(), key=lambda x: -x[1])
    for rule_name, count in sorted_rules:
        passes = rule_passes.get(rule_name, 0)
        total = count + passes
        pct = count / total * 100 if total > 0 else 0
        print(f"  {rule_name:<30} {count:>6} rejections  ({pct:.1f}% of {total} checks)")

    # Primary blocker analysis
    print(f"\n{'='*70}")
    print(f"  PRIMARY BLOCKER ANALYSIS (first rejecting rule)")
    print(f"{'='*70}")
    primary_counts = {}
    for d in rejection_details:
        r = d['primary_rule']
        primary_counts[r] = primary_counts.get(r, 0) + 1
    sorted_primary = sorted(primary_counts.items(), key=lambda x: -x[1])
    for rule_name, count in sorted_primary:
        pct = count / risk_rejected * 100 if risk_rejected > 0 else 0
        print(f"  {rule_name:<30} {count:>6} times  ({pct:.1f}% of rejections)")

    # Sample rejections per rule
    print(f"\n{'='*70}")
    print(f"  SAMPLE REJECTIONS (first 3 per primary rule)")
    print(f"{'='*70}")
    shown = {}
    for d in rejection_details:
        r = d['primary_rule']
        if shown.get(r, 0) >= 3:
            continue
        shown[r] = shown.get(r, 0) + 1
        print(f"\n  [{shown[r]}] Rule: {r}")
        print(f"      Strategy:     {d['strategy']}")
        print(f"      Timestamp:    {d['timestamp']}")
        print(f"      Action:       {d['action']}")
        print(f"      Confidence:   {d['confidence']}")
        print(f"      Quantity:     {d['quantity']}")
        print(f"      Metadata:     {d['metadata']}")
        print(f"      Reason:       {d['primary_reason']}")
        print(f"      Portfolio:    value={d['portfolio_value']:.0f} cash={d['portfolio_cash']:.0f} exposure={d['portfolio_exposure']:.0f}")

    # Check if PerTradeRiskRule or MaxExposureRule receive metadata
    print(f"\n{'='*70}")
    print(f"  METADATA ANALYSIS")
    print(f"{'='*70}")
    has_current_price = sum(1 for d in rejection_details if d['metadata'].get('current_price', 0) > 0)
    has_stop_loss = sum(1 for d in rejection_details if d['metadata'].get('stop_loss', 0) > 0)
    print(f"  Signals with current_price > 0: {has_current_price}/{len(rejection_details)}")
    print(f"  Signals with stop_loss > 0:     {has_stop_loss}/{len(rejection_details)}")

    # Check PerTradeRiskRule specifically
    ptr_rejections = [d for d in rejection_details if d['primary_rule'] == 'PerTradeRiskRule']
    if ptr_rejections:
        print(f"\n  PerTradeRiskRule rejections: {len(ptr_rejections)}")
        for d in ptr_rejections[:3]:
            cp = d['metadata'].get('current_price', 0)
            sl = d['metadata'].get('stop_loss', 0)
            risk_per_unit = abs(cp - sl) if cp > 0 and sl > 0 else 0
            print(f"    cp={cp:.2f} sl={sl:.2f} risk_per_unit={risk_per_unit:.2f} qty={d['quantity']} total_risk={risk_per_unit * d['quantity']:.0f}")

    # Check MaxExposureRule specifically
    mer_rejections = [d for d in rejection_details if d['primary_rule'] == 'MaxExposureRule']
    if mer_rejections:
        print(f"\n  MaxExposureRule rejections: {len(mer_rejections)}")
        for d in mer_rejections[:3]:
            cp = d['metadata'].get('current_price', 0)
            print(f"    cp={cp:.2f} exposure={d['portfolio_exposure']:.0f} portfolio_value={d['portfolio_value']:.0f}")


if __name__ == "__main__":
    asyncio.run(main())
