'use client';

import { useEffect, useState, useCallback } from 'react';
import { getStatus, getHealth, StatusResponse, HealthResponse } from '@/lib/api';
import { Card, CardHeader, CardTitle, Badge, LoadingSkeleton, ErrorState } from '@/components/UI';

export default function SystemPage() {
  const [status, setStatus] = useState<StatusResponse | null>(null);
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [lastUpdated, setLastUpdated] = useState<Date | null>(null);

  const refresh = useCallback(() => {
    Promise.all([
      getStatus().catch(() => null),
      getHealth().catch(() => null),
    ]).then(([s, h]) => {
      setStatus(s);
      setHealth(h);
      setLastUpdated(new Date());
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
  if (loading) return <LoadingSkeleton lines={6} />;

  const components = status?.components || {};
  const healthComponents = health?.components || [];

  return (
    <div className="space-y-4">
      <div className="flex items-center justify-between">
        <h1 className="text-lg font-bold" style={{ color: 'var(--text-primary)' }}>System</h1>
        <div className="flex items-center space-x-3">
          {lastUpdated && (
            <span className="text-[10px]" style={{ color: 'var(--text-secondary)' }}>
              Updated {lastUpdated.toLocaleTimeString('en-IN')}
            </span>
          )}
          <button
            onClick={() => { setLoading(true); refresh(); }}
            className="px-3 py-1 rounded text-xs font-medium"
            style={{ background: 'var(--accent)', color: 'white' }}
          >
            Refresh
          </button>
        </div>
      </div>

      {/* Mode & Safety */}
      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        <Card>
          <CardHeader><CardTitle>Mode</CardTitle></CardHeader>
          <Badge variant={status?.mode === 'paper' ? 'green' : 'yellow'}>
            {status?.mode?.toUpperCase() || 'UNKNOWN'}
          </Badge>
        </Card>
        <Card>
          <CardHeader><CardTitle>Broker</CardTitle></CardHeader>
          <Badge variant="blue">
            {status?.broker === 'angel_one' ? 'Angel One' : status?.broker || 'Unknown'}
          </Badge>
        </Card>
        <Card>
          <CardHeader><CardTitle>Live Trading</CardTitle></CardHeader>
          <Badge variant={status?.safety?.enable_live_trading ? 'red' : 'green'}>
            {status?.safety?.enable_live_trading ? 'ENABLED' : 'DISABLED'}
          </Badge>
        </Card>
        <Card>
          <CardHeader><CardTitle>Freshness Gate</CardTitle></CardHeader>
          <div className="text-lg font-bold" style={{ color: 'var(--text-primary)' }}>
            {status?.safety?.candle_freshness_seconds || '--'}s
          </div>
        </Card>
      </div>

      {/* API Health Table */}
      <Card>
        <CardHeader>
          <CardTitle>API Health</CardTitle>
          <Badge variant={health?.overall_status === 'OK' ? 'green' : health?.overall_status === 'WARNING' ? 'yellow' : 'red'}>
            {health?.overall_status || 'UNKNOWN'}
          </Badge>
        </CardHeader>
        {healthComponents.length > 0 ? (
          <table className="alpha-table">
            <thead>
              <tr>
                <th>Component</th>
                <th>Status</th>
                <th>Message</th>
                <th>Response</th>
              </tr>
            </thead>
            <tbody>
              {healthComponents.map((c) => (
                <tr key={c.component_name}>
                  <td className="font-medium">{c.component_name}</td>
                  <td>
                    <Badge variant={c.status === 'OK' ? 'green' : c.status === 'WARNING' ? 'yellow' : 'red'}>
                      {c.status}
                    </Badge>
                  </td>
                  <td style={{ color: 'var(--text-secondary)' }}>{c.message}</td>
                  <td style={{ color: 'var(--text-secondary)' }}>{c.response_time_ms.toFixed(1)}ms</td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <div className="text-xs py-4 text-center" style={{ color: 'var(--text-secondary)' }}>
            Health check not available
          </div>
        )}
      </Card>

      {/* Component Status */}
      <Card>
        <CardHeader>
          <CardTitle>Component Status</CardTitle>
        </CardHeader>
        <table className="alpha-table">
          <thead>
            <tr>
              <th>Component</th>
              <th>Type</th>
              <th>Status</th>
            </tr>
          </thead>
          <tbody>
            {Object.entries(components).map(([name, type]) => (
              <tr key={name}>
                <td className="font-medium">{name.replace(/_/g, ' ')}</td>
                <td style={{ color: 'var(--text-secondary)' }}>{type || 'Not initialized'}</td>
                <td>
                  <Badge variant={type ? 'green' : 'gray'}>
                    {type ? 'Active' : 'Off'}
                  </Badge>
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </Card>

      {/* Connection Status */}
      <Card>
        <CardHeader>
          <CardTitle>Connections</CardTitle>
        </CardHeader>
        <div className="grid grid-cols-2 gap-4">
          <div className="flex items-center justify-between py-2">
            <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>Market Data Provider</span>
            <Badge variant={components.market_data_provider ? 'green' : 'gray'}>
              {components.market_data_provider || 'Not connected'}
            </Badge>
          </div>
          <div className="flex items-center justify-between py-2">
            <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>Angel One Connection</span>
            <Badge variant={components.execution_service ? 'green' : 'gray'}>
              {components.execution_service ? 'Connected' : 'Paper mode'}
            </Badge>
          </div>
          <div className="flex items-center justify-between py-2">
            <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>Risk Engine</span>
            <Badge variant={components.risk_engine ? 'green' : 'gray'}>
              {components.risk_engine ? 'Active' : 'Off'}
            </Badge>
          </div>
          <div className="flex items-center justify-between py-2">
            <span className="text-xs" style={{ color: 'var(--text-secondary)' }}>Monitoring</span>
            <Badge variant={components.monitoring ? 'green' : 'gray'}>
              {components.monitoring ? 'Active' : 'Off'}
            </Badge>
          </div>
        </div>
      </Card>
    </div>
  );
}
