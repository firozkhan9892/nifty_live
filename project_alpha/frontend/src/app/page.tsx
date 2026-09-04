'use client';

import { useEffect, useState, useCallback } from 'react';
import {
  getStatus, getHealth, getDashboard,
  StatusResponse, HealthResponse, DashboardResponse,
} from '@/lib/api';
import {
  Card, CardHeader, CardTitle, StatValue, StatLabel,
  Badge, PendingBadge, StaleWarning, LoadingSkeleton, ErrorState,
} from '@/components/UI';

export default function DashboardPage() {
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [dashboard, setDashboard] = useState<DashboardResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(() => {
    Promise.all([
      getStatus().catch(() => null),
      getHealth().catch(() => null),
      getDashboard('NIFTY').catch(() => null),
    ]).then(([s, h, d]) => {
      setStatus(s);
      setHealth(h);
      setDashboard(d);
      setLoading(false);
    }).catch((e) => {
      setError(e.message);
      setLoading(false);
    });
  }, []);

  useEffect(() => {
    refresh();
    const interval = setInterval(refresh, 30000);
    return () => clearInterval(interval);
  }, [refresh]);

  if (error) return <ErrorState message={error} />;
  if (loading) return <LoadingSkeleton lines={8} />;

  const d = dashboard;
  const sig = d?.signal;
  const ind = d?.indicators;

  const actionColor =
    sig?.action === 'BUY' ? '#22c55e' :
    sig?.action === 'SELL' ? '#ef4444' :
    'var(--text-secondary)';

  const actionBadge =
    sig?.action === 'BUY' ? 'green' :
    sig?.action === 'SELL' ? 'red' :
    'gray';

  return (
    <div className="space-y-4">
      {/* Page Header */}
      <div className="flex items-center justify-between">
        <h1 className="text-lg font-bold" style={{ color: 'var(--text-primary)' }}>Dashboard</h1>
        <div className="flex items-center space-x-3">
          {d?.stale && <StaleWarning age={`${d.freshness_seconds}s`} />}
          <span className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
            Auto-refresh: 30s
          </span>
        </div>
      </div>

      {/* Top Stats Row */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        {/* NIFTY Price Card */}
        <Card>
          <CardHeader>
            <CardTitle>NIFTY 50</CardTitle>
            {d?.stale && <StaleWarning />}
          </CardHeader>
          <StatValue color={d?.error ? 'var(--text-secondary)' : undefined}>
            {d?.price != null ? d.price.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 }) : '--'}
          </StatValue>
          <StatLabel>
            {d?.last_candle_time ? `Last candle: ${d.last_candle_time}` : 'Market data pending'}
          </StatLabel>
        </Card>

        {/* Market Status */}
        <Card>
          <CardHeader>
            <CardTitle>Market</CardTitle>
          </CardHeader>
          <StatValue color={
            d?.market_status === 'OPEN' ? '#22c55e' :
            d?.market_status === 'CLOSED' ? 'var(--text-secondary)' :
            '#eab308'
          }>
            {d?.market_status || 'UNKNOWN'}
          </StatValue>
          <StatLabel>
            {d?.config?.mode === 'paper' ? 'Paper Mode' : d?.config?.mode || '--'}
          </StatLabel>
        </Card>

        {/* System Health */}
        <Card>
          <CardHeader>
            <CardTitle>Health</CardTitle>
          </CardHeader>
          <StatValue color={
            health?.overall_status === 'OK' ? '#22c55e' :
            health?.overall_status === 'WARNING' ? '#eab308' :
            health?.overall_status === 'CRITICAL' ? '#ef4444' :
            'var(--text-secondary)'
          }>
            {health?.overall_status || 'UNKNOWN'}
          </StatValue>
          <StatLabel>
            {health ? `${health.total_components} components` : 'Not connected'}
          </StatLabel>
        </Card>

        {/* Safety */}
        <Card>
          <CardHeader>
            <CardTitle>Safety</CardTitle>
          </CardHeader>
          <StatValue color={status?.safety?.enable_live_trading ? '#ef4444' : '#22c55e'}>
            {status?.safety?.enable_live_trading ? 'ON' : 'OFF'}
          </StatValue>
          <StatLabel>
            {status?.mode === 'paper' ? 'Paper trading mode' : 'Live trading'}
          </StatLabel>
        </Card>
      </div>

      {/* Main Content Grid */}
      <div className="grid grid-cols-1 lg:grid-cols-3 gap-4">
        {/* Signal Card — 2 cols */}
        <Card className="lg:col-span-2">
          <CardHeader>
            <CardTitle>Latest Signal — {d?.symbol || 'NIFTY'}</CardTitle>
            <Badge variant={actionBadge}>
              {sig?.action || 'NO SIGNAL'}
            </Badge>
          </CardHeader>

          {d?.error ? (
            <div className="py-6 text-center">
              <div className="text-sm text-red-400">{d.error}</div>
              {d.stale_reason && (
                <div className="text-xs mt-1" style={{ color: 'var(--text-secondary)' }}>{d.stale_reason}</div>
              )}
            </div>
          ) : (
            <>
              <div className="grid grid-cols-3 gap-4">
                <div>
                  <StatLabel>Action</StatLabel>
                  <div className="text-sm font-bold" style={{ color: actionColor }}>
                    {sig?.action || 'NO SIGNAL'}
                  </div>
                </div>
                <div>
                  <StatLabel>Confidence</StatLabel>
                  <div className="text-sm font-bold" style={{ color: 'var(--text-primary)' }}>
                    {sig?.confidence != null ? `${sig.confidence}%` : '--%'}
                  </div>
                </div>
                <div>
                  <StatLabel>Entry</StatLabel>
                  <div className="text-sm font-bold" style={{ color: 'var(--text-primary)' }}>
                    {sig?.entry != null ? sig.entry.toLocaleString('en-IN', { minimumFractionDigits: 2 }) : '--'}
                  </div>
                </div>
                <div>
                  <StatLabel>Stop Loss</StatLabel>
                  <div className="text-sm font-bold" style={{ color: '#ef4444' }}>
                    {sig?.sl != null ? sig.sl.toLocaleString('en-IN', { minimumFractionDigits: 2 }) : '--'}
                  </div>
                </div>
                <div>
                  <StatLabel>Target</StatLabel>
                  <div className="text-sm font-bold" style={{ color: '#22c55e' }}>
                    {sig?.target != null ? sig.target.toLocaleString('en-IN', { minimumFractionDigits: 2 }) : '--'}
                  </div>
                </div>
                <div>
                  <StatLabel>Decision</StatLabel>
                  <Badge variant={
                    sig?.decision === 'TRADE' ? 'green' : 'gray'
                  }>
                    {sig?.decision || 'NO TRADE'}
                  </Badge>
                </div>
              </div>

              {/* Indicator Row */}
              <div className="mt-3 pt-3 border-t grid grid-cols-4 gap-3" style={{ borderColor: 'var(--border)' }}>
                <div>
                  <StatLabel>ADX</StatLabel>
                  <div className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                    {ind?.adx != null ? ind.adx.toFixed(1) : '--'}
                  </div>
                </div>
                <div>
                  <StatLabel>Volume</StatLabel>
                  <div className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                    {ind?.vol_ratio != null ? `${ind.vol_ratio}x` : '--'}
                  </div>
                </div>
                <div>
                  <StatLabel>1H Trend</StatLabel>
                  <div className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                    {ind?.ema_fast && ind?.ema_slow
                      ? ind.ema_fast > ind.ema_slow ? 'Bullish' : 'Bearish'
                      : '--'}
                  </div>
                </div>
                <div>
                  <StatLabel>Data Freshness</StatLabel>
                  {d?.freshness_ok ? (
                    <span className="text-xs text-green-400">Fresh ({d.freshness_seconds}s)</span>
                  ) : (
                    <StaleWarning age={d?.freshness_seconds != null ? `${d.freshness_seconds}s` : undefined} />
                  )}
                </div>
              </div>

              {/* Decision Reason */}
              {sig?.decision_reason && (
                <div className="mt-2 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
                  {sig.decision_reason}
                </div>
              )}
            </>
          )}
        </Card>

        {/* Right Column — System Info */}
        <div className="space-y-4">
          {/* Components */}
          <Card>
            <CardHeader>
              <CardTitle>Components</CardTitle>
            </CardHeader>
            <div className="space-y-2">
              {status?.components ? (
                Object.entries(status.components).map(([name, component]) => (
                  <div key={name} className="flex items-center justify-between py-1">
                    <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>
                      {name.replace(/_/g, ' ')}
                    </span>
                    <Badge variant={component ? 'green' : 'gray'}>
                      {component ? 'Active' : 'Off'}
                    </Badge>
                  </div>
                ))
              ) : (
                <div className="text-xs" style={{ color: 'var(--text-secondary)' }}>No data</div>
              )}
            </div>
          </Card>

          {/* Health Breakdown */}
          <Card>
            <CardHeader>
              <CardTitle>Health Details</CardTitle>
            </CardHeader>
            {health?.components ? (
              <div className="space-y-2">
                {health.components.map((c) => (
                  <div key={c.component_name} className="flex items-center justify-between py-1">
                    <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>
                      {c.component_name}
                    </span>
                    <Badge variant={
                      c.status === 'OK' ? 'green' :
                      c.status === 'WARNING' ? 'yellow' :
                      'red'
                    }>
                      {c.status}
                    </Badge>
                  </div>
                ))}
              </div>
            ) : (
              <div className="text-xs" style={{ color: 'var(--text-secondary)' }}>No health data</div>
            )}
          </Card>

          {/* Indicators */}
          <Card>
            <CardHeader>
              <CardTitle>Indicators</CardTitle>
            </CardHeader>
            <div className="space-y-2">
              <div className="flex justify-between py-1">
                <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>RSI</span>
                <span className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                  {ind?.rsi != null ? ind.rsi.toFixed(1) : '--'}
                </span>
              </div>
              <div className="flex justify-between py-1">
                <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>VWAP</span>
                <span className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                  {ind?.vwap != null ? ind.vwap.toLocaleString('en-IN') : '--'}
                </span>
              </div>
              <div className="flex justify-between py-1">
                <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>ATR</span>
                <span className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                  {ind?.atr != null ? ind.atr.toFixed(1) : '--'}
                </span>
              </div>
              <div className="flex justify-between py-1">
                <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>EMA Fast</span>
                <span className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                  {ind?.ema_fast != null ? ind.ema_fast.toLocaleString('en-IN') : '--'}
                </span>
              </div>
              <div className="flex justify-between py-1">
                <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>EMA Slow</span>
                <span className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                  {ind?.ema_slow != null ? ind.ema_slow.toLocaleString('en-IN') : '--'}
                </span>
              </div>
              <div className="flex justify-between py-1">
                <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>Market Score</span>
                <span className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                  {ind?.market_score ?? '--'}
                </span>
              </div>
            </div>
          </Card>
        </div>
      </div>
    </div>
  );
}
