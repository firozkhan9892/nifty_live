'use client';

import { useEffect, useState, useCallback } from 'react';
import { getRisk, RiskResponse } from '@/lib/api';
import { Card, CardHeader, CardTitle, StatValue, StatLabel, Badge, LoadingSkeleton, ErrorState } from '@/components/UI';

export default function RiskPage() {
  const [data, setData] = useState<RiskResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);

  const refresh = useCallback(() => {
    getRisk()
      .then((d) => {
        setData(d);
        setLastUpdated(new Date());
        setLoading(false);
      })
      .catch((e) => { setError(e.message); setLoading(false); });
  }, []);

  useEffect(() => {
    refresh();
    const interval = setInterval(refresh, 30000);
    return () => clearInterval(interval);
  }, [refresh]);

  if (error) return <ErrorState message={error} />;
  if (loading && !data) return <LoadingSkeleton lines={8} />;

  const state = data?.state;
  const limits = data?.limits;
  const killActive = state?.kill_switch_active ?? false;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-lg font-bold" style={{ color: 'var(--text-primary)' }}>Risk Management</h1>
        <div className="flex items-center space-x-3">
          <Badge variant={killActive ? 'red' : 'green'}>
            {killActive ? 'KILL SWITCH ACTIVE' : 'SYSTEMS NOMINAL'}
          </Badge>
          {lastUpdated && (
            <span className="text-[10px]" style={{ color: 'var(--text-secondary)' }}>
              Updated {lastUpdated.toLocaleTimeString('en-IN')}
            </span>
          )}
        </div>
      </div>

      {/* Kill Switch & Status */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <Card>
          <CardHeader><CardTitle>Kill Switch</CardTitle></CardHeader>
          <StatValue color={killActive ? '#ef4444' : '#22c55e'}>
            {killActive ? 'ACTIVE' : 'INACTIVE'}
          </StatValue>
          <StatLabel>{state?.kill_switch_reason || 'No kill switch triggered'}</StatLabel>
        </Card>
        <Card>
          <CardHeader><CardTitle>Daily Loss</CardTitle></CardHeader>
          <StatValue>
            ₹{(state?.daily_realized_pnl ?? 0).toLocaleString('en-IN')}
          </StatValue>
          <StatLabel>Limit: {limits?.max_daily_loss_pct ?? 0}%</StatLabel>
        </Card>
        <Card>
          <CardHeader><CardTitle>Circuit Breaker</CardTitle></CardHeader>
          <StatValue color={state?.circuit_breaker_tripped ? '#ef4444' : '#22c55e'}>
            {state?.circuit_breaker_tripped ? 'TRIPPED' : 'OK'}
          </StatValue>
          <StatLabel>
            {state?.circuit_breaker_reason || `Drop limit: ${limits?.circuit_breaker_drop_pct ?? 0}%`}
          </StatLabel>
        </Card>
        <Card>
          <CardHeader><CardTitle>Peak Equity</CardTitle></CardHeader>
          <StatValue>₹{(state?.drawdown_peak_value ?? 0).toLocaleString('en-IN')}</StatValue>
          <StatLabel>Drawdown limit: {limits?.max_drawdown_pct ?? 0}%</StatLabel>
        </Card>
      </div>

      {/* Risk Limits */}
      <Card>
        <CardHeader>
          <CardTitle>Risk Limits</CardTitle>
        </CardHeader>
        <div className="grid grid-cols-2 lg:grid-cols-3 gap-3">
          {[
            { label: 'Max Position Size', value: `${limits?.max_position_size_lots ?? 0} lots` },
            { label: 'Max Open Positions', value: String(limits?.max_open_positions ?? 0) },
            { label: 'Max Exposure', value: `${limits?.max_portfolio_exposure_pct ?? 0}%` },
            { label: 'Max Trades/Day', value: String(limits?.max_trades_per_day ?? 0) },
            { label: 'Cooldown', value: `${limits?.cooldown_minutes ?? 0} min` },
            { label: 'Per Trade Risk', value: `${limits?.per_trade_risk_pct ?? 0}%` },
            { label: 'Kill Switch', value: limits?.kill_switch_enabled ? 'Enabled' : 'Disabled' },
            { label: 'Consecutive Loss', value: `${limits?.consecutive_loss_reduction ?? 0} reduction` },
            { label: 'Circuit Breaker', value: `${limits?.circuit_breaker_drop_pct ?? 0}% drop` },
          ].map((item) => (
            <div key={item.label} className="flex items-center justify-between py-2 px-3 rounded"
              style={{ background: 'var(--bg-hover)' }}>
              <span className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>{item.label}</span>
              <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>{item.value}</span>
            </div>
          ))}
        </div>
      </Card>

      {/* Active Kill Switches */}
      {state?.kill_switches && Object.keys(state.kill_switches).length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>Active Kill Switches</CardTitle>
          </CardHeader>
          <div className="space-y-2">
            {Object.entries(state.kill_switches).map(([domain, reason]) => (
              <div key={domain} className="flex items-center justify-between py-2 px-3 rounded"
                style={{ background: 'rgba(239,68,68,0.08)' }}>
                <span className="text-xs font-medium text-red-400">{domain}</span>
                <span className="text-xs text-red-300">{reason}</span>
              </div>
            ))}
          </div>
        </Card>
      )}

      {/* Risk Rules */}
      <Card>
        <CardHeader>
          <CardTitle>Active Risk Rules</CardTitle>
        </CardHeader>
        <div className="grid grid-cols-2 lg:grid-cols-3 gap-3">
          {[
            'KillSwitch', 'MaxPositionSize', 'MaxOpenPositions',
            'MaxExposure', 'MaxDailyLoss', 'MaxDrawdown',
            'PerTradeRisk', 'Cooldown', 'MaxTradesPerDay',
            'ConsecutiveLoss', 'PerStrategyLimit', 'CircuitBreaker',
          ].map((rule) => (
            <div key={rule} className="flex items-center justify-between py-2 px-3 rounded"
              style={{ background: 'var(--bg-hover)' }}>
              <span className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>{rule}</span>
              <Badge variant="green">Active</Badge>
            </div>
          ))}
        </div>
      </Card>
    </div>
  );
}
