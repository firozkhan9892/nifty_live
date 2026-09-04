/**
 * API client for Project Alpha backend.
 */

const API_BASE = process.env.NEXT_PUBLIC_API_URL || '/api/v1';

async function fetchApi<T>(endpoint: string): Promise<T> {
  const response = await fetch(`${API_BASE}${endpoint}`);
  if (!response.ok) {
    throw new Error(`API error: ${response.status}`);
  }
  return response.json();
}

// ─── Status ──────────────────────────────────────────────

export interface StatusResponse {
  status: string;
  timestamp: string;
  mode: string;
  broker: string;
  safety: {
    enable_live_trading: boolean;
    candle_freshness_seconds: number;
  };
  components: Record<string, string | null>;
}

export async function getStatus(): Promise<StatusResponse> {
  return fetchApi<StatusResponse>('/status');
}

// ─── Health ──────────────────────────────────────────────

export interface HealthResponse {
  overall_status: string;
  components: Array<{
    component_name: string;
    status: string;
    message: string;
    last_check: string;
    response_time_ms: number;
  }>;
  warning_count: number;
  critical_count: number;
  total_components: number;
}

export async function getHealth(): Promise<HealthResponse> {
  return fetchApi<HealthResponse>('/health');
}

// ─── Config ──────────────────────────────────────────────

export interface ConfigResponse {
  system: { mode: string; name: string };
  execution: { broker: string; mode: string };
  data: { nse_source: string; feed_enabled: boolean };
  signals: { min_confidence: number; paper_min_confidence: number };
  risk: {
    max_daily_loss_pct: number;
    max_drawdown_pct: number;
    max_position_size_lots: number;
    max_open_positions: number;
    max_trades_per_day: number;
    kill_switch_enabled: boolean;
  };
  angel_one: { enable_live_trading: boolean; exchange: string };
}

export async function getConfig(): Promise<ConfigResponse> {
  return fetchApi<ConfigResponse>('/config');
}

// ─── Dashboard ───────────────────────────────────────────

export interface DashboardResponse {
  symbol: string;
  timestamp: string;
  market_status: string;
  price: number | null;
  last_candle_time: string;
  last_candle_timestamp: string;
  freshness_seconds: number;
  freshness_ok: boolean;
  stale: boolean;
  stale_reason: string | null;
  error: string | null;
  indicators: {
    adx: number | null;
    rsi: number | null;
    vwap: number | null;
    vwap_dev: number | null;
    ema_fast: number | null;
    ema_slow: number | null;
    ema_gap: number | null;
    volume: number | null;
    avg_volume: number | null;
    vol_ratio: number | null;
    atr: number | null;
    market_score: number;
  };
  signal: {
    action: string | null;
    confidence: number | null;
    strategy: string;
    entry: number | null;
    sl: number | null;
    target: number | null;
    target2: number | null;
    decision: string;
    decision_reason: string;
    confidence_adjustments: string[];
    min_confidence: number;
  } | null;
  config: {
    mode: string;
    broker: string;
    symbols: string[];
  };
}

export async function getDashboard(symbol = 'NIFTY'): Promise<DashboardResponse> {
  return fetchApi<DashboardResponse>(`/dashboard?symbol=${encodeURIComponent(symbol)}`);
}

// ─── Signals ─────────────────────────────────────────────

export interface SignalRecord {
  signal_id: string;
  timestamp: string;
  symbol: string;
  action: string;
  direction: string;
  strategy: string;
  confidence: number;
  entry_price: number | null;
  stop_loss: number | null;
  target1: number | null;
  target2: number | null;
  exit_price: number | null;
  exit_time: string | null;
  outcome: string;
  realized_pnl: number;
  rejection_reason: string;
  market_regime: string;
}

export interface SignalsResponse {
  current: {
    symbol: string;
    timestamp: string;
    market_status: string;
    action: string | null;
    confidence: number | null;
    entry: number | null;
    sl: number | null;
    target: number | null;
    strategy: string;
    reason: string;
    rejected: boolean;
    rejection_reason: string;
    indicators: Record<string, number | null>;
    error: string | null;
  };
  history: SignalRecord[];
  history_count: number;
}

export async function getSignals(symbol = 'NIFTY', limit = 20): Promise<SignalsResponse> {
  return fetchApi<SignalsResponse>(
    `/signals?symbol=${encodeURIComponent(symbol)}&limit=${limit}`
  );
}

// ─── Portfolio ───────────────────────────────────────────

export interface Position {
  position_id: string;
  instrument: string;
  side: string;
  quantity: number;
  avg_entry_price: number;
  current_price: number;
  unrealized_pnl: number;
  realized_pnl: number;
  total_pnl: number;
  return_pct: number;
  market_value: number;
  cost_basis: number;
  strategy_id: string;
  opened_at: string;
  closed_at?: string;
}

export interface PortfolioResponse {
  timestamp: string;
  error: string | null;
  capital: number;
  cash: number;
  total_value: number;
  total_exposure: number;
  exposure_pct: number;
  total_pnl: number;
  realized_pnl: number;
  unrealized_pnl: number;
  return_pct: number;
  open_position_count: number;
  pnl_breakdown: {
    realized_pnl: number;
    unrealized_pnl: number;
    total_pnl: number;
    total_commission: number;
    return_pct: number;
  };
  open_positions: Position[];
  closed_positions: Position[];
}

export async function getPortfolio(): Promise<PortfolioResponse> {
  return fetchApi<PortfolioResponse>('/portfolio');
}

// ─── Trades ──────────────────────────────────────────────

export interface TradeRecord {
  trade_id: string;
  symbol: string;
  strategy: string;
  side: string;
  entry_price: number;
  entry_time: string | null;
  exit_price: number | null;
  exit_time: string | null;
  duration_minutes: number | null;
  stop_loss: number | null;
  target1: number | null;
  target2: number | null;
  confidence: number;
  grade: string;
  rsi: number | null;
  adx: number | null;
  volume_status: string;
  htf_trend: string;
  result: string;
  pnl: number;
  pnl_pct: number;
  quantity: number;
  risk_reward: number | null;
}

export interface TradesResponse {
  timestamp: string;
  error: string | null;
  mode: string;
  trades: TradeRecord[];
  total_count: number;
  filtered_count: number;
  summary: {
    total: number;
    wins: number;
    losses: number;
    win_rate: number;
    total_pnl: number;
    avg_pnl: number;
  };
}

export async function getTrades(
  symbol?: string,
  strategy?: string,
  days = 30,
  limit = 50,
): Promise<TradesResponse> {
  const params = new URLSearchParams();
  if (symbol) params.set('symbol', symbol);
  if (strategy) params.set('strategy', strategy);
  params.set('days', String(days));
  params.set('limit', String(limit));
  return fetchApi<TradesResponse>(`/trades?${params.toString()}`);
}

// ─── Performance ─────────────────────────────────────────

export interface BucketStats {
  label: string;
  count: number;
  win_rate: number;
  avg_rr: number;
  avg_pnl: number;
  profit_factor: number;
  avg_confidence: number;
}

export interface PerformanceResponse {
  timestamp: string;
  period_days: number;
  total_records: number;
  executed_trades: number;
  wins: number;
  losses: number;
  win_rate: number;
  loss_rate: number;
  total_pnl: number;
  gross_profit: number;
  gross_loss: number;
  avg_profit: number;
  avg_loss: number;
  profit_factor: number;
  expectancy: number;
  max_drawdown: number;
  max_drawdown_pct: number;
  sharpe_ratio: number;
  avg_risk_reward: number;
  avg_trade_duration: number;
  recovery_factor: number;
  confidence_stats: {
    average: number;
    median: number;
    highest: number;
    lowest: number;
  };
  strategy_performance: {
    strategy_id: string;
    trades: number;
    win_rate: number;
    profit_factor: number;
    avg_confidence: number;
    avg_rr: number;
    total_pnl: number;
  }[];
  monthly_stats: {
    month: string;
    trades: number;
    wins: number;
    win_rate: number;
    total_pnl: number;
    avg_pnl: number;
  }[];
  equity_curve: {
    timestamp: string;
    equity: number;
    pnl: number;
    drawdown: number;
  }[];
  grade_distribution: BucketStats[];
}

export async function getPerformance(days = 30): Promise<PerformanceResponse> {
  return fetchApi<PerformanceResponse>(`/performance?days=${days}`);
}

// ─── Risk ────────────────────────────────────────────────

export interface RiskState {
  kill_switch_active: boolean;
  kill_switch_reason: string;
  kill_switches: Record<string, string>;
  daily_realized_pnl: number;
  daily_loss_date: string | null;
  cooldown_last_loss_time: string | null;
  drawdown_peak_value: number;
  circuit_breaker_tripped: boolean;
  circuit_breaker_reason: string;
  circuit_breaker_session_date: string | null;
}

export interface RiskLimits {
  max_daily_loss_pct: number;
  max_drawdown_pct: number;
  max_position_size_lots: number;
  max_open_positions: number;
  max_portfolio_exposure_pct: number;
  max_trades_per_day: number;
  cooldown_minutes: number;
  consecutive_loss_reduction: number;
  circuit_breaker_drop_pct: number;
  per_trade_risk_pct: number;
  kill_switch_enabled: boolean;
}

export interface RiskResponse {
  timestamp: string;
  state: RiskState | null;
  limits: RiskLimits;
}

export async function getRisk(): Promise<RiskResponse> {
  return fetchApi<RiskResponse>('/risk');
}
