'use client';

import { useEffect, useState, useCallback } from 'react';
import { getTrades, TradesResponse } from '@/lib/api';
import { Card, CardHeader, CardTitle, StatValue, Badge, LoadingSkeleton, ErrorState } from '@/components/UI';

function fmt(n: number) {
  return n.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export default function TradesPage() {
  const [data, setData] = useState<TradesResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);

  const refresh = useCallback(() => {
    getTrades(undefined, undefined, 30, 100)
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

  const s = data?.summary;

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-lg font-bold" style={{ color: 'var(--text-primary)' }}>Trades</h1>
        <div className="flex items-center space-x-3">
          <Badge variant="green">{data?.mode?.toUpperCase() || 'PAPER'}</Badge>
          <span className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
            {data?.total_count || 0} total
          </span>
          {lastUpdated && (
            <span className="text-[10px]" style={{ color: 'var(--text-secondary)' }}>
              Updated {lastUpdated.toLocaleTimeString('en-IN')}
            </span>
          )}
        </div>
      </div>

      {data?.error && (
        <div className="text-xs text-yellow-400" style={{ background: 'rgba(234,179,8,0.08)', padding: '8px 12px', borderRadius: '6px' }}>
          {data.error}
        </div>
      )}

      {/* Trade Summary */}
      <div className="grid grid-cols-4 gap-3">
        <Card>
          <CardHeader><CardTitle>Total Trades</CardTitle></CardHeader>
          <StatValue>{s?.total || 0}</StatValue>
        </Card>
        <Card>
          <CardHeader><CardTitle>Wins</CardTitle></CardHeader>
          <StatValue color="#22c55e">{s?.wins || 0}</StatValue>
        </Card>
        <Card>
          <CardHeader><CardTitle>Losses</CardTitle></CardHeader>
          <StatValue color="#ef4444">{s?.losses || 0}</StatValue>
        </Card>
        <Card>
          <CardHeader><CardTitle>Win Rate</CardTitle></CardHeader>
          <StatValue>{s?.win_rate || 0}%</StatValue>
        </Card>
      </div>

      {/* Trade History Table */}
      <Card>
        <CardHeader>
          <CardTitle>Trade History</CardTitle>
        </CardHeader>
        {!data?.trades?.length ? (
          <div className="text-center py-8">
            <div className="text-sm" style={{ color: 'var(--text-secondary)' }}>No trades yet</div>
            <div className="text-xs mt-1" style={{ color: 'var(--text-secondary)', opacity: 0.5 }}>
              Trades will appear after signals are executed in paper mode
            </div>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="alpha-table">
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Symbol</th>
                  <th>Side</th>
                  <th>Entry</th>
                  <th>Exit</th>
                  <th>Qty</th>
                  <th>P&L</th>
                  <th>Result</th>
                  <th>Grade</th>
                </tr>
              </thead>
              <tbody>
                {data.trades.map((t) => (
                  <tr key={t.trade_id}>
                    <td className="whitespace-nowrap">
                      {t.entry_time ? new Date(t.entry_time).toLocaleString('en-IN', {
                        month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
                      }) : '--'}
                    </td>
                    <td className="font-medium">{t.symbol}</td>
                    <td>
                      <Badge variant={t.side === 'BUY' ? 'green' : 'red'}>
                        {t.side}
                      </Badge>
                    </td>
                    <td>₹{fmt(t.entry_price)}</td>
                    <td>{t.exit_price != null ? `₹${fmt(t.exit_price)}` : '--'}</td>
                    <td>{t.quantity}</td>
                    <td className={t.pnl >= 0 ? 'text-green-400' : 'text-red-400'}>
                      ₹{fmt(t.pnl)}
                    </td>
                    <td>
                      <Badge variant={
                        t.result === 'WIN' || t.result === 'TARGET1' || t.result === 'TARGET2' ? 'green' :
                        t.result === 'LOSS' || t.result === 'STOPLOSS' ? 'red' :
                        t.result === 'OPEN' ? 'blue' :
                        'gray'
                      }>
                        {t.result}
                      </Badge>
                    </td>
                    <td style={{ color: 'var(--text-secondary)' }}>{t.grade}</td>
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
