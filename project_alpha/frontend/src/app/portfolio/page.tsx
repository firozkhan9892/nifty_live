'use client';

import { useEffect, useState, useCallback } from 'react';
import { getPortfolio, PortfolioResponse } from '@/lib/api';
import { Card, CardHeader, CardTitle, StatValue, StatLabel, Badge, LoadingSkeleton, ErrorState } from '@/components/UI';

function fmt(n: number) {
  return n.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export default function PortfolioPage() {
  const [data, setData] = useState<PortfolioResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);

  const refresh = useCallback(() => {
    getPortfolio()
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

  const d = data;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-lg font-bold" style={{ color: 'var(--text-primary)' }}>Paper Portfolio</h1>
        <div className="flex items-center space-x-3">
          <Badge variant="green">PAPER MODE</Badge>
          {lastUpdated && (
            <span className="text-[10px]" style={{ color: 'var(--text-secondary)' }}>
              Updated {lastUpdated.toLocaleTimeString('en-IN')}
            </span>
          )}
        </div>
      </div>

      {d?.error && (
        <div className="text-xs text-yellow-400" style={{ background: 'rgba(234,179,8,0.08)', padding: '8px 12px', borderRadius: '6px' }}>
          {d.error}
        </div>
      )}

      {/* Portfolio Summary */}
      <div className="grid grid-cols-2 lg:grid-cols-5 gap-3">
        <Card>
          <CardHeader><CardTitle>Capital</CardTitle></CardHeader>
          <StatValue>₹{fmt(d?.capital || 0)}</StatValue>
          <StatLabel>Initial capital</StatLabel>
        </Card>
        <Card>
          <CardHeader><CardTitle>Available Cash</CardTitle></CardHeader>
          <StatValue>₹{fmt(d?.cash || 0)}</StatValue>
          <StatLabel>{d?.open_position_count || 0} open positions</StatLabel>
        </Card>
        <Card>
          <CardHeader><CardTitle>Total Value</CardTitle></CardHeader>
          <StatValue>₹{fmt(d?.total_value || 0)}</StatValue>
          <StatLabel>Exposure: {(d?.exposure_pct || 0).toFixed(1)}%</StatLabel>
        </Card>
        <Card>
          <CardHeader><CardTitle>Unrealized P&L</CardTitle></CardHeader>
          <StatValue color={(d?.unrealized_pnl || 0) >= 0 ? '#22c55e' : '#ef4444'}>
            ₹{fmt(d?.unrealized_pnl || 0)}
          </StatValue>
          <StatLabel>Open positions</StatLabel>
        </Card>
        <Card>
          <CardHeader><CardTitle>Realized P&L</CardTitle></CardHeader>
          <StatValue color={(d?.realized_pnl || 0) >= 0 ? '#22c55e' : '#ef4444'}>
            ₹{fmt(d?.realized_pnl || 0)}
          </StatValue>
          <StatLabel>Return: {(d?.return_pct || 0).toFixed(2)}%</StatLabel>
        </Card>
      </div>

      {/* Open Positions */}
      <Card>
        <CardHeader>
          <CardTitle>Open Positions</CardTitle>
          <Badge variant="blue">{d?.open_positions?.length || 0} positions</Badge>
        </CardHeader>
        {!d?.open_positions?.length ? (
          <div className="text-center py-8">
            <div className="text-sm" style={{ color: 'var(--text-secondary)' }}>No open positions</div>
            <div className="text-xs mt-1" style={{ color: 'var(--text-secondary)', opacity: 0.5 }}>
              Positions will appear when signals are executed
            </div>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="alpha-table">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Side</th>
                  <th>Qty</th>
                  <th>Avg Entry</th>
                  <th>Current</th>
                  <th>Unrealized P&L</th>
                  <th>Return %</th>
                  <th>Strategy</th>
                </tr>
              </thead>
              <tbody>
                {d.open_positions.map((pos) => (
                  <tr key={pos.position_id}>
                    <td className="font-medium">{pos.instrument}</td>
                    <td>
                      <Badge variant={pos.side === 'BUY' ? 'green' : 'red'}>
                        {pos.side}
                      </Badge>
                    </td>
                    <td>{pos.quantity}</td>
                    <td>₹{fmt(pos.avg_entry_price)}</td>
                    <td>₹{fmt(pos.current_price)}</td>
                    <td className={pos.unrealized_pnl >= 0 ? 'text-green-400' : 'text-red-400'}>
                      ₹{fmt(pos.unrealized_pnl)}
                    </td>
                    <td className={pos.return_pct >= 0 ? 'text-green-400' : 'text-red-400'}>
                      {pos.return_pct.toFixed(2)}%
                    </td>
                    <td style={{ color: 'var(--text-secondary)' }}>{pos.strategy_id || '--'}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>

      {/* Closed Positions */}
      <Card>
        <CardHeader>
          <CardTitle>Closed Positions</CardTitle>
          <Badge variant="gray">{d?.closed_positions?.length || 0} closed</Badge>
        </CardHeader>
        {!d?.closed_positions?.length ? (
          <div className="text-center py-8">
            <div className="text-sm" style={{ color: 'var(--text-secondary)' }}>No closed positions</div>
            <div className="text-xs mt-1" style={{ color: 'var(--text-secondary)', opacity: 0.5 }}>
              Closed positions will appear after trades are completed
            </div>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="alpha-table">
              <thead>
                <tr>
                  <th>Symbol</th>
                  <th>Side</th>
                  <th>Entry</th>
                  <th>Qty</th>
                  <th>P&L</th>
                  <th>Return %</th>
                  <th>Opened</th>
                  <th>Closed</th>
                </tr>
              </thead>
              <tbody>
                {d.closed_positions.map((pos) => (
                  <tr key={pos.position_id}>
                    <td className="font-medium">{pos.instrument}</td>
                    <td>
                      <Badge variant={pos.side === 'BUY' ? 'green' : 'red'}>
                        {pos.side}
                      </Badge>
                    </td>
                    <td>₹{fmt(pos.avg_entry_price)}</td>
                    <td>{pos.quantity}</td>
                    <td className={pos.realized_pnl >= 0 ? 'text-green-400' : 'text-red-400'}>
                      ₹{fmt(pos.realized_pnl)}
                    </td>
                    <td className={pos.return_pct >= 0 ? 'text-green-400' : 'text-red-400'}>
                      {pos.return_pct.toFixed(2)}%
                    </td>
                    <td style={{ color: 'var(--text-secondary)' }}>
                      {new Date(pos.opened_at).toLocaleDateString('en-IN')}
                    </td>
                    <td style={{ color: 'var(--text-secondary)' }}>
                      {pos.closed_at ? new Date(pos.closed_at).toLocaleDateString('en-IN') : '--'}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Card>
    </div>
  );
}
