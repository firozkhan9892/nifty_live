'use client';

import { useEffect, useState } from 'react';
import { getStatus, StatusResponse } from '@/lib/api';

export default function TopBar() {
  const [status, setStatus] = useState<StatusResponse | null>(null);

  useEffect(() => {
    getStatus().then(setStatus).catch(() => {});
    const interval = setInterval(() => {
      getStatus().then(setStatus).catch(() => {});
    }, 30000);
    return () => clearInterval(interval);
  }, []);

  const now = new Date();
  const ist = new Date(now.getTime() + (5.5 * 60 * 60 * 1000) - (now.getTimezoneOffset() * 60 * 1000));
  const istTime = ist.toLocaleTimeString('en-IN', { hour: '2-digit', minute: '2-digit', second: '2-digit', hour12: false });

  const mode = status?.mode || 'unknown';
  const broker = status?.broker || 'unknown';
  const liveTrading = status?.safety?.enable_live_trading ?? false;

  return (
    <header className="h-10 flex items-center justify-between px-4 border-b flex-shrink-0"
      style={{ background: 'var(--bg-secondary)', borderColor: 'var(--border)' }}>
      {/* Left: breadcrumb area */}
      <div className="flex items-center space-x-4">
        <span className="text-xs font-medium" style={{ color: 'var(--text-secondary)' }}>
          Project Alpha Dashboard
        </span>
      </div>

      {/* Right: status indicators */}
      <div className="flex items-center space-x-4 text-[11px]">
        {/* Market status */}
        <div className="flex items-center space-x-1.5">
          <span className={`w-1.5 h-1.5 rounded-full ${mode === 'paper' ? 'bg-green-500' : 'bg-yellow-500'}`} />
          <span style={{ color: 'var(--text-secondary)' }}>
            {mode === 'paper' ? 'PAPER' : mode.toUpperCase()}
          </span>
        </div>

        <span style={{ color: 'var(--border)' }}>|</span>

        {/* Broker */}
        <span style={{ color: 'var(--text-secondary)' }}>
          {broker === 'angel_one' ? 'Angel One' : broker}
        </span>

        <span style={{ color: 'var(--border)' }}>|</span>

        {/* Live trading safety */}
        <span className={liveTrading ? 'text-red-400' : 'text-green-400'}>
          LT: {liveTrading ? 'ON' : 'OFF'}
        </span>

        <span style={{ color: 'var(--border)' }}>|</span>

        {/* Time */}
        <span style={{ color: 'var(--text-secondary)' }}>
          {istTime} IST
        </span>
      </div>
    </header>
  );
}
