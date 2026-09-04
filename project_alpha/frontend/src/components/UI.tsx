export function Card({ children, className = '' }: { children: React.ReactNode; className?: string }) {
  return (
    <div
      className={`rounded-lg border p-4 ${className}`}
      style={{ background: 'var(--bg-card)', borderColor: 'var(--border)' }}
    >
      {children}
    </div>
  );
}

export function CardHeader({ children, className = '' }: { children: React.ReactNode; className?: string }) {
  return (
    <div className={`flex items-center justify-between mb-3 ${className}`}>
      {children}
    </div>
  );
}

export function CardTitle({ children }: { children: React.ReactNode }) {
  return (
    <h3 className="text-xs font-semibold uppercase tracking-wider" style={{ color: 'var(--text-secondary)' }}>
      {children}
    </h3>
  );
}

export function StatValue({ children, color }: { children: React.ReactNode; color?: string }) {
  return (
    <div className="text-xl font-bold" style={{ color: color || 'var(--text-primary)' }}>
      {children}
    </div>
  );
}

export function StatLabel({ children }: { children: React.ReactNode }) {
  return (
    <div className="text-[11px] mt-0.5" style={{ color: 'var(--text-secondary)' }}>
      {children}
    </div>
  );
}

function badgeStyle(variant: string): React.CSSProperties {
  switch (variant) {
    case 'green':
      return { background: 'rgba(34,197,94,0.15)', color: '#22c55e' };
    case 'red':
      return { background: 'rgba(239,68,68,0.15)', color: '#ef4444' };
    case 'yellow':
      return { background: 'rgba(234,179,8,0.15)', color: '#eab308' };
    case 'blue':
      return { background: 'rgba(59,130,246,0.15)', color: '#3b82f6' };
    case 'gray':
      return { background: 'var(--bg-hover)', color: 'var(--text-secondary)' };
    default:
      return { background: 'var(--bg-hover)', color: 'var(--text-secondary)' };
  }
}

export function Badge({ children, variant = 'default' }: { children: React.ReactNode; variant?: string }) {
  return (
    <span
      className="inline-flex items-center px-2 py-0.5 rounded text-[11px] font-medium"
      style={badgeStyle(variant)}
    >
      {children}
    </span>
  );
}

export function EmptyState({ title, description }: { title: string; description: string }) {
  return (
    <div className="flex flex-col items-center justify-center py-12 text-center">
      <div className="text-sm font-medium" style={{ color: 'var(--text-secondary)' }}>{title}</div>
      <div className="text-xs mt-1" style={{ color: 'var(--text-secondary)', opacity: 0.6 }}>{description}</div>
    </div>
  );
}

export function LoadingSkeleton({ lines = 3 }: { lines?: number }) {
  return (
    <div className="space-y-3 animate-pulse">
      {Array.from({ length: lines }).map((_, i) => (
        <div key={i} className="h-4 rounded" style={{ background: 'var(--bg-hover)', width: `${60 + (i * 10) % 30}%` }} />
      ))}
    </div>
  );
}

export function ErrorState({ message }: { message: string }) {
  return (
    <div className="rounded-lg border p-4" style={{ background: 'rgba(239,68,68,0.08)', borderColor: 'rgba(239,68,68,0.2)' }}>
      <div className="text-sm font-medium text-red-400">Error</div>
      <div className="text-xs mt-1 text-red-400 opacity-70">{message}</div>
    </div>
  );
}

export function PendingBadge() {
  return (
    <span
      className="inline-flex items-center px-2 py-0.5 rounded text-[10px] font-medium"
      style={{ background: 'rgba(234,179,8,0.12)', color: '#eab308' }}
    >
      PENDING API
    </span>
  );
}

export function StaleWarning({ age }: { age?: string }) {
  return (
    <span className="inline-flex items-center space-x-1 text-[10px]" style={{ color: '#f97316' }}>
      <span className="w-1.5 h-1.5 rounded-full bg-orange-500 pulse-dot" />
      <span>STALE{age ? ` (${age})` : ''}</span>
    </span>
  );
}
