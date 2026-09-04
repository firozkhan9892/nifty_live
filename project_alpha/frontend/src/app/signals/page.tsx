'use client';

import { useEffect, useState, useCallback } from 'react';
import { getSignals, SignalsResponse } from '@/lib/api';
import { Card, CardHeader, CardTitle, Badge, StaleWarning, LoadingSkeleton, ErrorState } from '@/components/UI';

function fmt(n: number | null) {
  if (n == null) return '--';
  return n.toLocaleString('en-IN', { minimumFractionDigits: 2, maximumFractionDigits: 2 });
}

export default function SignalsPage() {
  const [data, setData] = useState<SignalsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);

  const refresh = useCallback(() => {
    getSignals('NIFTY', 20)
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

  const cur = data?.current;
  const history = data?.history || [];
  const ind = cur?.indicators || {};

  const actionColor =
    cur?.action === 'BUY' ? '#22c55e' :
    cur?.action === 'SELL' ? '#ef4444' :
    'var(--text-secondary)';

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-lg font-bold" style={{ color: 'var(--text-primary)' }}>Signals</h1>
        <div className="flex items-center space-x-3">
          {cur?.error && <StaleWarning />}
          <span className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>
            {data?.history_count ?? 0} historical
          </span>
          {lastUpdated && (
            <span className="text-[10px]" style={{ color: 'var(--text-secondary)' }}>
              Updated {lastUpdated.toLocaleTimeString('en-IN')}
            </span>
          )}
        </div>
      </div>

      {/* Market Status Banner */}
      {cur?.market_status && (
        <div className="flex items-center space-x-2 text-[11px]" style={{ color: 'var(--text-secondary)' }}>
          <span className={`w-1.5 h-1.5 rounded-full ${cur.market_status === 'OPEN' ? 'bg-green-500' : 'bg-yellow-500'}`} />
          <span>Market: {cur.market_status}</span>
          <span style={{ color: 'var(--border)' }}>|</span>
          <span>{cur.symbol}</span>
        </div>
      )}

      {/* Current Signal */}
      <Card>
        <CardHeader>
          <CardTitle>Current Signal</CardTitle>
          <Badge variant={
            cur?.action === 'BUY' ? 'green' :
            cur?.action === 'SELL' ? 'red' :
            'gray'
          }>
            {cur?.action || 'NO SIGNAL'}
          </Badge>
        </CardHeader>

        {cur?.error ? (
          <div className="py-4">
            <div className="text-sm text-red-400">{cur.error}</div>
          </div>
        ) : (
          <>
            {/* Signal Grid */}
            <div className="grid grid-cols-2 lg:grid-cols-6 gap-4">
              <div>
                <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>Action</div>
                <div className="text-sm font-bold" style={{ color: actionColor }}>
                  {cur?.action || 'NO SIGNAL'}
                </div>
              </div>
              <div>
                <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>Confidence</div>
                <div className="text-sm font-bold" style={{ color: 'var(--text-primary)' }}>
                  {cur?.confidence != null ? `${cur.confidence}%` : '--%'}
                </div>
              </div>
              <div>
                <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>Entry</div>
                <div className="text-sm font-bold" style={{ color: 'var(--text-primary)' }}>
                  {fmt(cur?.entry)}
                </div>
              </div>
              <div>
                <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>Stop Loss</div>
                <div className="text-sm font-bold text-red-400">{fmt(cur?.sl)}</div>
              </div>
              <div>
                <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>Target</div>
                <div className="text-sm font-bold text-green-400">{fmt(cur?.target)}</div>
              </div>
              <div>
                <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>Strategy</div>
                <div className="text-sm font-medium" style={{ color: 'var(--text-primary)' }}>
                  {cur?.strategy || '--'}
                </div>
              </div>
            </div>

            {/* Reason */}
            {cur?.reason && (
              <div className="mt-3 pt-3 border-t" style={{ borderColor: 'var(--border)' }}>
                <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>Reason</div>
                <div className="text-xs mt-0.5" style={{ color: 'var(--text-primary)' }}>{cur.reason}</div>
              </div>
            )}

            {/* Rejection */}
            {cur?.rejected && cur.rejection_reason && (
              <div className="mt-2">
                <Badge variant="red">Rejected: {cur.rejection_reason}</Badge>
              </div>
            )}

            {/* Indicators Row */}
            <div className="mt-3 pt-3 border-t grid grid-cols-3 lg:grid-cols-6 gap-3" style={{ borderColor: 'var(--border)' }}>
              {[
                { label: 'ADX', value: ind.adx != null ? ind.adx.toFixed(1) : null },
                { label: 'RSI', value: ind.rsi != null ? ind.rsi.toFixed(1) : null },
                { label: 'VWAP', value: ind.vwap != null ? fmt(ind.vwap) : null },
                { label: 'ATR', value: ind.atr != null ? ind.atr.toFixed(1) : null },
                { label: 'EMA Fast', value: ind.ema_fast != null ? fmt(ind.ema_fast) : null },
                { label: 'EMA Slow', value: ind.ema_slow != null ? fmt(ind.ema_slow) : null },
              ].map((item) => (
                <div key={item.label}>
                  <div className="text-[11px]" style={{ color: 'var(--text-secondary)' }}>{item.label}</div>
                  <div className="text-xs font-medium" style={{ color: 'var(--text-primary)' }}>
                    {item.value || '--'}
                  </div>
                </div>
              ))}
            </div>
          </>
        )}
      </Card>

      {/* Signal History */}
      <Card>
        <CardHeader>
          <CardTitle>Signal History</CardTitle>
        </CardHeader>
        {history.length === 0 ? (
          <div className="text-center py-8">
            <div className="text-sm" style={{ color: 'var(--text-secondary)' }}>No signal history yet</div>
            <div className="text-xs mt-1" style={{ color: 'var(--text-secondary)', opacity: 0.5 }}>
              Signals will appear here after the monitor runs
            </div>
          </div>
        ) : (
          <div className="overflow-x-auto">
            <table className="alpha-table">
              <thead>
                <tr>
                  <th>Time</th>
                  <th>Symbol</th>
                  <th>Action</th>
                  <th>Confidence</th>
                  <th>Entry</th>
                  <th>SL</th>
                  <th>Target</th>
                  <th>Outcome</th>
                  <th>P&L</th>
                </tr>
              </thead>
              <tbody>
                {history.map((rec) => (
                  <tr key={rec.signal_id}>
                    <td className="whitespace-nowrap">
                      {new Date(rec.timestamp).toLocaleString('en-IN', {
                        month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit',
                      })}
                    </td>
                    <td>{rec.symbol}</td>
                    <td>
                      <Badge variant={rec.action === 'BUY' ? 'green' : rec.action === 'SELL' ? 'red' : 'gray'}>
                        {rec.action}
                      </Badge>
                    </td>
                    <td>{rec.confidence.toFixed(0)}%</td>
                    <td>{rec.entry_price?.toLocaleString('en-IN', { minimumFractionDigits: 2 }) || '--'}</td>
                    <td className="text-red-400">{rec.stop_loss?.toLocaleString('en-IN', { minimumFractionDigits: 2 }) || '--'}</td>
                    <td className="text-green-400">{rec.target1?.toLocaleString('en-IN', { minimumFractionDigits: 2 }) || '--'}</td>
                    <td>
                      <Badge variant={
                        rec.outcome === 'win' ? 'green' :
                        rec.outcome === 'loss' ? 'red' :
                        rec.outcome === 'open' ? 'blue' :
                        'gray'
                      }>
                        {rec.outcome.toUpperCase()}
                      </Badge>
                    </td>
                    <td className={rec.realized_pnl >= 0 ? 'text-green-400' : 'text-red-400'}>
                      {rec.realized_pnl !== 0 ? `₹${rec.realized_pnl.toLocaleString('en-IN', { minimumFractionDigits: 2 })}` : '--'}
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
