'use client';

import { useEffect, useState, useCallback } from 'react';
import { getPerformance, PerformanceResponse } from '@/lib/api';
import { Card, CardHeader, CardTitle, StatValue, LoadingSkeleton, ErrorState, EmptyState } from '@/components/UI';

function fmt(n: number) {
  return n.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

function na(v: number | null | undefined) {
  return v == null || v === 0 ? 'N/A' : String(v);
}

export default function PerformancePage() {
  const [data, setData] = useState<PerformanceResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);

  const refresh = useCallback(() => {
    getPerformance(30)
      .then((d) => {
        setData(d);
        setLastUpdated(new Date());
        setLoading(false);
      })
      .catch((e) => { setError(e.message); setLoading(false); });
  }, []);

  useEffect(() => {
    refresh();
    const interval = setInterval(refresh, 60000);
    return () => clearInterval(interval);
  }, [refresh]);

  if (error) return <ErrorState message={error} />;
  if (loading && !data) return <LoadingSkeleton lines={8} />;

  const hasTrades = (data?.executed_trades ?? 0) > 0;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-lg font-bold" style={{ color: 'var(--text-primary)' }}>Performance</h1>
        <div className="flex items-center space-x-3">
          <span className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
            {data?.period_days || 30}-day — {data?.executed_trades || 0} trades
          </span>
          {lastUpdated && (
            <span className="text-[10px]" style={{ color: 'var(--text-secondary)' }}>
              Updated {lastUpdated.toLocaleTimeString('en-IN')}
            </span>
          )}
        </div>
      </div>

      {!hasTrades ? (
        <EmptyState
          title="No performance data yet"
          description="Performance metrics will appear after trades are executed in paper mode"
        />
      ) : (
        <>
          {/* Key Metrics */}
          <div className="grid grid-cols-3 lg:grid-cols-6 gap-3">
            <Card>
              <CardHeader><CardTitle>Win Rate</CardTitle></CardHeader>
              <StatValue>{data?.win_rate || 0}%</StatValue>
            </Card>
            <Card>
              <CardHeader><CardTitle>Profit Factor</CardTitle></CardHeader>
              <StatValue>{na(data?.profit_factor)}</StatValue>
            </Card>
            <Card>
              <CardHeader><CardTitle>Total P&L</CardTitle></CardHeader>
              <StatValue color={(data?.total_pnl ?? 0) >= 0 ? '#22c55e' : '#ef4444'}>
                ₹{fmt(data?.total_pnl ?? 0)}
              </StatValue>
            </Card>
            <Card>
              <CardHeader><CardTitle>Max Drawdown</CardTitle></CardHeader>
              <StatValue>{na(data?.max_drawdown_pct)}</StatValue>
            </Card>
            <Card>
              <CardHeader><CardTitle>Sharpe Ratio</CardTitle></CardHeader>
              <StatValue>{na(data?.sharpe_ratio)}</StatValue>
            </Card>
            <Card>
              <CardHeader><CardTitle>Expectancy</CardTitle></CardHeader>
              <StatValue>₹{fmt(data?.expectancy ?? 0)}</StatValue>
            </Card>
          </div>

          {/* Additional Metrics */}
          <div className="grid grid-cols-4 gap-3">
            <Card>
              <CardHeader><CardTitle>Gross Profit</CardTitle></CardHeader>
              <StatValue color="#22c55e">₹{fmt(data?.gross_profit ?? 0)}</StatValue>
            </Card>
            <Card>
              <CardHeader><CardTitle>Gross Loss</CardTitle></CardHeader>
              <StatValue color="#ef4444">₹{fmt(data?.gross_loss ?? 0)}</StatValue>
            </Card>
            <Card>
              <CardHeader><CardTitle>Avg R/R</CardTitle></CardHeader>
              <StatValue>{na(data?.avg_risk_reward)}</StatValue>
            </Card>
            <Card>
              <CardHeader><CardTitle>Avg Duration</CardTitle></CardHeader>
              <StatValue>{data?.avg_trade_duration ? `${data.avg_trade_duration.toFixed(0)}m` : 'N/A'}</StatValue>
            </Card>
          </div>

          {/* Strategy Performance */}
          <Card>
            <CardHeader>
              <CardTitle>Strategy Performance</CardTitle>
            </CardHeader>
            <table className="alpha-table">
              <thead>
                <tr>
                  <th>Strategy</th>
                  <th>Trades</th>
                  <th>Win Rate</th>
                  <th>Profit Factor</th>
                  <th>Avg Confidence</th>
                  <th>Total P&L</th>
                </tr>
              </thead>
              <tbody>
                {!data?.strategy_performance?.length ? (
                  <tr>
                    <td colSpan={6} className="text-center py-4" style={{ color: 'var(--text-secondary)' }}>
                      No strategy data
                    </td>
                  </tr>
                ) : (
                  data.strategy_performance.map((s) => (
                    <tr key={s.strategy_id}>
                      <td className="font-medium">{s.strategy_id}</td>
                      <td>{s.trades}</td>
                      <td>{s.win_rate}%</td>
                      <td>{na(s.profit_factor)}</td>
                      <td>{s.avg_confidence}%</td>
                      <td className={s.total_pnl >= 0 ? 'text-green-400' : 'text-red-400'}>
                        ₹{fmt(s.total_pnl)}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </Card>

          {/* Monthly Stats */}
          <Card>
            <CardHeader>
              <CardTitle>Monthly Performance</CardTitle>
            </CardHeader>
            <table className="alpha-table">
              <thead>
                <tr>
                  <th>Month</th>
                  <th>Trades</th>
                  <th>Wins</th>
                  <th>Win Rate</th>
                  <th>Total P&L</th>
                  <th>Avg P&L</th>
                </tr>
              </thead>
              <tbody>
                {!data?.monthly_stats?.length ? (
                  <tr>
                    <td colSpan={6} className="text-center py-4" style={{ color: 'var(--text-secondary)' }}>
                      No monthly data
                    </td>
                  </tr>
                ) : (
                  data.monthly_stats.map((m) => (
                    <tr key={m.month}>
                      <td className="font-medium">{m.month}</td>
                      <td>{m.trades}</td>
                      <td>{m.wins}</td>
                      <td>{m.win_rate}%</td>
                      <td className={m.total_pnl >= 0 ? 'text-green-400' : 'text-red-400'}>
                        ₹{fmt(m.total_pnl)}
                      </td>
                      <td className={m.avg_pnl >= 0 ? 'text-green-400' : 'text-red-400'}>
                        ₹{fmt(m.avg_pnl)}
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          </Card>

          {/* Equity Curve */}
          {data?.equity_curve && data.equity_curve.length > 0 && (
            <Card>
              <CardHeader>
                <CardTitle>Equity Curve</CardTitle>
              </CardHeader>
              <div className="space-y-1">
                {data.equity_curve.slice(-10).map((pt, i) => (
                  <div key={i} className="flex items-center justify-between py-1 text-[11px]">
                    <span style={{ color: 'var(--text-secondary)' }}>
                      {new Date(pt.timestamp).toLocaleString('en-IN', { month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' })}
                    </span>
                    <span style={{ color: 'var(--text-primary)' }}>₹{fmt(pt.equity)}</span>
                    <span className={pt.pnl >= 0 ? 'text-green-400' : 'text-red-400'}>
                      {pt.pnl >= 0 ? '+' : ''}{fmt(pt.pnl)}
                    </span>
                    <span className="text-red-400">DD: {pt.drawdown.toFixed(1)}</span>
                  </div>
                ))}
              </div>
            </Card>
          )}
        </>
      )}
    </div>
  );
}
