"""Pydantic models for configuration validation.

Each config section maps to a Pydantic model with:
- Type validation
- Range constraints (ge, le, gt, lt)
- Sensible defaults
- Clear field descriptions
"""

from __future__ import annotations

from pydantic import BaseModel, Field


class LoggingConfig(BaseModel):
    """Logging subsystem configuration."""

    level: str = Field(default="INFO", pattern=r"^(DEBUG|INFO|WARNING|ERROR|CRITICAL)$")
    format: str = Field(default="json", pattern=r"^(json|console)$")
    output: str = Field(default="both", pattern=r"^(file|stdout|both)$")
    file_path: str = Field(default="logs/{mode}/{component}_{date}.log")
    max_file_size_mb: int = Field(default=500, ge=10, le=10000)
    retention_days: int = Field(default=30, ge=1, le=365)
    redact_fields: list[str] = Field(
        default_factory=lambda: ["api_key", "token", "password", "pin", "totp"]
    )


class PositionSizingConfig(BaseModel):
    """Position sizing defaults."""

    method: str = Field(
        default="percent_risk",
        pattern=r"^(fixed_quantity|fixed_capital|percent_risk|atr_based)$",
    )
    default_quantity: int = Field(default=1, gt=0, le=10000)
    default_capital: float = Field(default=50000.0, gt=0.0)
    risk_per_trade_pct: float = Field(default=1.0, gt=0.0, le=10.0)
    atr_multiplier: float = Field(default=2.0, gt=0.0, le=10.0)
    lot_size: int = Field(default=1, ge=1, le=10000)


class RiskConfig(BaseModel):
    """Risk engine limits and thresholds."""

    max_daily_loss_pct: float = Field(default=3.0, gt=0.0, lt=100.0)
    max_position_size_lots: int = Field(default=100, gt=0, le=10000)
    max_portfolio_exposure_pct: float = Field(default=50.0, gt=0.0, le=100.0)
    max_drawdown_pct: float = Field(default=20.0, gt=0.0, lt=100.0)
    per_trade_risk_pct: float = Field(default=1.0, gt=0.0, le=10.0)
    consecutive_loss_reduction: int = Field(default=5, ge=1, le=20)
    max_open_positions: int = Field(default=5, ge=1, le=100)
    max_trades_per_day: int = Field(default=50, ge=1, le=100000)
    per_strategy_max_open_positions: int = Field(default=10, ge=1, le=100)
    cooldown_minutes: int = Field(default=30, ge=0, le=1440)
    kill_switch_enabled: bool = Field(default=True)
    circuit_breaker_drop_pct: float = Field(default=5.0, gt=0.0, lt=50.0)
    sizing: PositionSizingConfig = Field(default_factory=PositionSizingConfig)


class MomentumConfig(BaseModel):
    """Momentum feature parameters."""

    rsi_period: int = Field(default=14, ge=2, le=100)
    macd_fast: int = Field(default=12, ge=2, le=100)
    macd_slow: int = Field(default=26, ge=2, le=200)
    macd_signal: int = Field(default=9, ge=2, le=50)


class VolatilityConfig(BaseModel):
    """Volatility feature parameters."""

    atr_period: int = Field(default=14, ge=2, le=100)
    bollinger_period: int = Field(default=20, ge=2, le=100)
    bollinger_std: float = Field(default=2.0, ge=0.5, le=5.0)


class VolumeConfig(BaseModel):
    """Volume feature parameters."""

    vwap_period: str = Field(default="session", pattern=r"^(session|rolling)$")
    volume_ma_period: int = Field(default=20, ge=2, le=200)


class FeatureConfig(BaseModel):
    """Feature computation configuration."""

    momentum: MomentumConfig = Field(default_factory=MomentumConfig)
    volatility: VolatilityConfig = Field(default_factory=VolatilityConfig)
    volume: VolumeConfig = Field(default_factory=VolumeConfig)


class EmaCrossoverStrategyConfig(BaseModel):
    """EMA crossover strategy parameters."""

    enabled: bool = Field(default=True)
    fast_period: int = Field(default=12, ge=2, le=100)
    slow_period: int = Field(default=26, ge=2, le=200)


class RsiReversionStrategyConfig(BaseModel):
    """RSI mean-reversion strategy parameters."""

    enabled: bool = Field(default=True)
    period: int = Field(default=14, ge=2, le=100)
    oversold: int = Field(default=30, ge=5, le=50)
    overbought: int = Field(default=70, ge=50, le=95)


class BreakoutStrategyConfig(BaseModel):
    """Breakout strategy parameters."""

    enabled: bool = Field(default=True)
    lookback: int = Field(default=20, ge=2, le=200)
    volume_factor: float = Field(default=1.5, ge=1.1, le=5.0)


class VwapTrendStrategyConfig(BaseModel):
    """VWAP trend strategy parameters."""

    enabled: bool = Field(default=True)
    min_bars: int = Field(default=5, ge=2, le=50)
    deviation_pct: float = Field(default=0.5, ge=0.1, le=5.0)


class IndicatorAlignmentStrategyConfig(BaseModel):
    """Indicator alignment strategy parameters."""

    enabled: bool = Field(default=True)
    min_adx: float = Field(default=15.0, ge=10.0, le=50.0)
    min_vol_ratio: float = Field(default=0.8, ge=0.1, le=5.0)


class MLSignalConfig(BaseModel):
    """Trained ML model used for live signal generation.

    Train a model with ``alpha ml train`` and set ``model_id`` to the
    returned ID. The strategy only activates when ``enabled`` is true
    and ``model_id`` is non-empty.
    """

    enabled: bool = Field(default=False, description="Enable ML-driven signals")
    model_id: str = Field(default="", description="Model ID from `alpha ml train`")
    confidence_threshold: float = Field(
        default=60.0, ge=0.0, le=100.0,
        description="Minimum raw model confidence to emit a signal",
    )


class SignalConfig(BaseModel):
    """Signal engine configuration."""

    min_confidence: float = Field(default=85.0, ge=0.0, le=100.0)
    paper_min_confidence: float = Field(
        default=60.0, ge=0.0, le=100.0,
        description=(
            "Minimum signal confidence for PAPER-decision eligibility. "
            "PAPER-only: signals below this are NO TRADE. The live safety "
            "threshold remains ``min_confidence``."
        ),
    )
    dedup_cooldown_minutes: int = Field(
        default=60, ge=0, le=1440,
        description="Suppress identical signals within this window (0 = disabled)",
    )
    adx_period: int = Field(default=14, ge=2, le=100)
    ema_crossover: EmaCrossoverStrategyConfig = Field(default_factory=EmaCrossoverStrategyConfig)
    rsi_reversion: RsiReversionStrategyConfig = Field(default_factory=RsiReversionStrategyConfig)
    breakout: BreakoutStrategyConfig = Field(default_factory=BreakoutStrategyConfig)
    vwap_trend: VwapTrendStrategyConfig = Field(default_factory=VwapTrendStrategyConfig)
    indicator_alignment: IndicatorAlignmentStrategyConfig = Field(
        default_factory=IndicatorAlignmentStrategyConfig
    )
    ml: MLSignalConfig = Field(default_factory=MLSignalConfig)

    def effective_min_confidence(self, mode: str) -> float:
        """Return the applicable confidence threshold for a trading mode.

        PAPER/development use ``paper_min_confidence`` (lower PAPER
        eligibility bar); the live safety threshold (``min_confidence``)
        is never reduced and remains protected for live modes.
        """
        if mode in ("paper", "development"):
            return self.paper_min_confidence
        return self.min_confidence


class SignalQualityConfig(BaseModel):
    """Signal quality display and SL/Target calculation."""

    sl_atr_multiplier: float = Field(
        default=1.5, gt=0.0, le=10.0,
        description="SL = ATR * multiplier",
    )
    target_rr_ratio: float = Field(
        default=2.0, gt=0.0, le=10.0,
        description="Target = SL distance * ratio",
    )
    target2_rr_ratio: float = Field(
        default=3.5, gt=0.0, le=10.0,
        description="Target 2 = SL distance * ratio",
    )
    target3_rr_ratio: float = Field(
        default=5.0, gt=0.0, le=20.0,
        description="Target 3 (final) = SL distance * ratio",
    )
    trail_enabled: bool = Field(
        default=True,
        description="Enable trailing stop / dynamic target extension after Target 1",
    )
    trail_activation_atr: float = Field(
        default=1.0, ge=0.0, le=10.0,
        description="Trailing arms once price moves this many ATRs above entry (long)",
    )
    trail_distance_atr: float = Field(
        default=2.0, ge=0.0, le=20.0,
        description="Trailed stop is kept this many ATRs behind the current price",
    )
    use_target2_when_in_profit: bool = Field(
        default=True,
        description="While trailing, extend the final exit to Target 3 (not Target 1)",
    )


class DataStorageConfig(BaseModel):
    """Data storage paths."""

    raw_path: str = Field(default="data/raw/")
    processed_path: str = Field(default="data/processed/")
    metadata_db: str = Field(default="data/metadata.db")


class NseSourceConfig(BaseModel):
    """NSE data source configuration."""

    source: str = Field(default="angel_one")
    symbols: list[str] = Field(default_factory=lambda: ["NIFTY", "BANKNIFTY"])
    timeframes: list[str] = Field(default_factory=lambda: ["1m", "5m", "15m", "1h", "1d"])


class MarketFeedConfig(BaseModel):
    """Real-time market data feed configuration.

    Governs the streaming feed, candle engine, and data-quality gates.
    These settings only affect live market-data processing; they never
    change order placement behaviour (paper trading is enforced elsewhere).
    """

    feed_enabled: bool = Field(default=True, description="Enable the real-time market data feed")
    stale_after_seconds: float = Field(
        default=5.0, ge=0.5, le=300.0,
        description="Feed is stale when no tick arrives within this window",
    )
    max_price_jump_pct: float = Field(
        default=1.5, ge=0.1, le=20.0,
        description="Abnormal per-tick price jump threshold (percent)",
    )
    max_clock_skew_seconds: float = Field(
        default=5.0, ge=0.5, le=60.0,
        description="Reject ticks dated ahead of the wall clock beyond this (seconds)",
    )
    clock_stale_seconds: float = Field(
        default=30.0, ge=1.0, le=600.0,
        description="Reject ticks dated behind the wall clock beyond this (seconds)",
    )
    reconnect_max_attempts: int = Field(
        default=10, ge=1, le=100,
        description="WebSocket reconnect attempts before giving up",
    )
    reconnect_backoff_seconds: float = Field(
        default=1.0, ge=0.1, le=60.0,
        description="Base reconnect backoff (doubles after each attempt)",
    )
    emit_timeframes: list[str] = Field(
        default_factory=lambda: ["1m", "5m", "15m"],
        description="Candle timeframes aggregated by the feed",
    )
    candle_cache_ttl_seconds: float = Field(
        default=600.0, ge=30.0, le=3600.0,
        description="How long historical candles are cached before refetching (seconds)",
    )


class MarketDataSafetyConfig(BaseModel):
    """P0-7 fail-closed market-data gating configuration.

    Stale, invalid, missing, or disconnected market data blocks strategy
    evaluation before anything reaches the risk engine or execution
    service. These settings only gate data consumption; they never change
    order placement behaviour (paper trading is enforced elsewhere).
    """

    candle_freshness_seconds: float = Field(
        default=900.0, ge=60.0, le=86400.0,
        description="Max age of the latest candle close before it is treated as stale",
    )


class DataConfig(BaseModel):
    """Data pipeline configuration."""

    nse: NseSourceConfig = Field(default_factory=NseSourceConfig)
    storage: DataStorageConfig = Field(default_factory=DataStorageConfig)
    feed: MarketFeedConfig = Field(default_factory=MarketFeedConfig)
    safety: MarketDataSafetyConfig = Field(default_factory=MarketDataSafetyConfig)


class ExecutionConfig(BaseModel):
    """Execution engine configuration."""

    broker: str = Field(default="paper")
    mode: str = Field(default="paper", pattern=r"^(paper|live|backtest)$")
    order_type: str = Field(default="MARKET", pattern=r"^(MARKET|LIMIT|SL_MARKET|SL_LIMIT)$")
    default_product_type: str = Field(default="MIS", pattern=r"^(MIS|NRML|CNC)$")
    default_time_in_force: str = Field(default="DAY", pattern=r"^(DAY|IOC|GTC)$")
    max_retries: int = Field(default=3, ge=0, le=10)
    retry_delay_ms: int = Field(default=100, ge=0, le=10000)
    slippage_model: str = Field(default="fixed", pattern=r"^(fixed|percentage|atr_based)$")
    slippage_fixed_points: float = Field(default=0.0, ge=0.0)
    timeout_seconds: int = Field(default=30, ge=1, le=300)


class TelegramConfig(BaseModel):
    """Telegram notification configuration."""

    enabled: bool = Field(default=False)
    chat_id: str = Field(default="")
    bot_token: str = Field(default="")
    alert_levels: list[str] = Field(default_factory=lambda: ["CRITICAL", "WARNING"])
    alert_on_signal: bool = Field(default=True, description="Send alert on new signal")
    alert_on_risk_rejection: bool = Field(default=True, description="Send alert on risk rejection")
    alert_on_execution: bool = Field(default=True, description="Send alert on order execution")
    alert_on_error: bool = Field(default=True, description="Send alert on system errors")
    daily_summary_enabled: bool = Field(default=False, description="Send daily portfolio summary")


class NotificationConfig(BaseModel):
    """Notification subsystem configuration."""

    telegram: TelegramConfig = Field(default_factory=TelegramConfig)


class SystemConfig(BaseModel):
    """Top-level system configuration."""

    name: str = Field(default="Project Alpha")
    version: str = Field(default="0.1.0")
    mode: str = Field(default="development", pattern=r"^(development|backtest|paper|production)$")


class BacktestSectionConfig(BaseModel):
    """Backtest section in the top-level config (defaults only)."""

    start_date: str = Field(default="", description="YYYY-MM-DD start date")
    end_date: str = Field(default="", description="YYYY-MM-DD end date")
    initial_capital: float = Field(default=1_000_000.0, ge=1_000.0)
    symbols: list[str] = Field(default_factory=lambda: ["NIFTY"])
    timeframe: str = Field(default="1d")
    commission_pct: float = Field(default=0.0, ge=0.0, le=1.0)
    commission_fixed: float = Field(default=0.0, ge=0.0)
    slippage_points: float = Field(default=0.0, ge=0.0)
    risk_free_rate: float = Field(default=0.05, ge=0.0)


class AngelOneConfig(BaseModel):
    """Angel One SmartAPI broker configuration."""

    api_key: str = Field(default="", description="SmartAPI API key")
    client_code: str = Field(default="", description="Angel One client code / user ID")
    password: str = Field(default="", description="Trading password")
    totp_secret: str = Field(default="", description="TOTP secret for 2FA")
    twofa_type: str = Field(default="totp", pattern=r"^(totp|pin)$")
    enable_live_trading: bool = Field(
        default=False, description="Must be True to place live orders"
    )
    exchange: str = Field(default="NSE", pattern=r"^(NSE|BSE|NFO|BFO|CDS|MCX)$")
    product_type: str = Field(default="MIS", pattern=r"^(MIS|NRML|CNC)$")
    variety: str = Field(
        default="NORMAL",
        pattern=r"^(NORMAL|AMO|ICEBERG|AUCTION|SUPERMULTI|STOPLOSS)$",
        description="Default order variety for non-stop-loss orders",
    )
    api_min_interval_seconds: float = Field(
        default=0.0,
        ge=0.0,
        description="Minimum interval between live API calls; 0 disables throttling",
    )
    api_max_wait_seconds: float = Field(
        default=30.0,
        ge=0.0,
        description="Max time to wait for the API throttle before failing closed",
    )
    session_refresh_margin_seconds: float = Field(
        default=300.0,
        ge=0.0,
        description="Proactive JWT refresh margin before token expiry",
    )
    rate_limit_backoff_seconds: float = Field(
        default=5.0,
        ge=0.0,
        le=3600.0,
        description="Base cooldown applied when Angel One rate limiting is detected",
    )
    rate_limit_backoff_max_seconds: float = Field(
        default=120.0,
        ge=0.0,
        le=86400.0,
        description="Upper bound for the exponential rate-limit backoff",
    )
    login_backoff_seconds: float = Field(
        default=60.0,
        ge=0.0,
        le=3600.0,
        description="Base cooldown applied after a failed login attempt",
    )
    login_backoff_max_seconds: float = Field(
        default=300.0,
        ge=0.0,
        le=86400.0,
        description="Upper bound for the exponential login backoff",
    )
    symbol_mapping_csv: str = Field(default="", description="Path to symbol mapping CSV file")
    request_timeout_seconds: float = Field(
        default=0.0,
        ge=0.0,
        description="Hard wall-clock timeout for SmartAPI calls; 0 disables the guard",
    )
    logout_timeout_seconds: float = Field(
        default=10.0,
        ge=0.0,
        description="Hard wall-clock budget for SmartAPI session logout; 0 disables",
    )


class UpstoxConfig(BaseModel):
    """Upstox API configuration for market data fallback."""

    api_key: str = Field(default="", description="Upstox API key")
    api_secret: str = Field(default="", description="Upstox API secret")
    analytics_token: str = Field(
        default="", description="Upstox Analytics Token for market data"
    )
    access_token: str = Field(
        default="", description="Upstox OAuth access token"
    )
    exchange: str = Field(default="NSE", pattern=r"^(NSE|BSE|NFO)$")
    enabled: bool = Field(default=False, description="Enable Upstox as fallback provider")


class FailoverConfig(BaseModel):
    """Market data failover / circuit-breaker configuration."""

    enabled: bool = Field(
        default=False,
        description="Enable automatic market data failover to secondary provider",
    )
    auto_market_data_failover: bool = Field(
        default=True,
        description="Auto-switch market data on primary failure (false = manual only)",
    )
    auto_order_failover: bool = Field(
        default=False,
        description="DO NOT enable without explicit confirmation — risks duplicate trades",
    )
    rate_limit_threshold: int = Field(
        default=3,
        ge=1,
        le=50,
        description="Consecutive rate-limit hits before opening circuit breaker",
    )
    failure_threshold: int = Field(
        default=3,
        ge=1,
        le=50,
        description="Consecutive transient failures before opening circuit breaker",
    )
    cooldown_seconds: float = Field(
        default=30.0,
        ge=1.0,
        le=600.0,
        description="Minimum time in fallback mode before attempting primary recovery",
    )
    recovery_check_seconds: float = Field(
        default=15.0,
        ge=5.0,
        le=300.0,
        description="Interval between primary recovery health checks",
    )
    max_cooldown_seconds: float = Field(
        default=300.0,
        ge=10.0,
        le=3600.0,
        description="Maximum cooldown before giving up on primary recovery",
    )


class RuntimeConfig(BaseModel):
    """Production runtime configuration."""

    enabled: bool = Field(default=False, description="Enable the continuous runtime runner")
    interval_seconds: int = Field(
        default=60, ge=15, le=300, description="Trading cycle interval in seconds"
    )
    symbols: list[str] = Field(
        default_factory=lambda: ["NIFTY"], description="Symbols to trade in runtime"
    )
    market_timezone: str = Field(default="Asia/Kolkata", description="Market timezone")
    auto_shutdown: bool = Field(
        default=True, description="Shut down automatically after market close"
    )
    send_daily_summary: bool = Field(
        default=True, description="Send end-of-day summary via Telegram"
    )


class VideoConfig(BaseModel):
    """Video generation configuration."""

    output_dir: str = Field(default="output/", description="Directory for generated video assets")
    width: int = Field(default=1920, ge=320, le=7680)
    height: int = Field(default=1080, ge=240, le=4320)
    fps: int = Field(default=30, ge=1, le=120)
    subtitle_duration_sec: int = Field(default=4, ge=1, le=15)
    background_color: str = Field(default="black", description="FFmpeg color name or hex")


class StateConfig(BaseModel):
    """Safety-critical state persistence configuration (P0-6).

    The state directory holds the safety state snapshot (portfolio, risk
    counters, kill switch, broker positions, reconciliation) and the order
    store. Both are written atomically and loaded FAIL-CLOSED on restart: a
    missing, corrupt, or incomplete snapshot blocks execution rather than
    silently resetting safety-critical state.
    """

    state_dir: str = Field(
        default="data/state",
        description="Directory for safety state snapshot and order store",
    )


class EvidenceConfig(BaseModel):
    """Evidence & Trade Intelligence journal configuration.

    The evidence journal persists one ``SignalRecord`` per generated
    signal and records every stage of its lifecycle (creation, confidence
    evaluation, accept/reject, risk decision, entry, position open,
    mark-to-market, exit, realized P&L, final outcome). Rejected signals
    are recorded for calibration and rejection analytics; they never
    reach the entry stages.
    """

    enabled: bool = Field(default=True, description="Persist the signal lifecycle evidence journal")
    journal_dir: str = Field(
        default="data/analytics/evidence", description="JSONL journal directory"
    )
    persist_rejected_signals: bool = Field(
        default=True,
        description="Record signals rejected before entry (confidence/dedup/risk)",
    )
    persist_mtm_updates: bool = Field(
        default=True,
        description="Record per-cycle mark-to-market stages for open positions",
    )
    incomplete_trade_timeout_minutes: int = Field(
        default=1440, ge=1, le=525600,
        description="Stale open-signal threshold before finalizing as incomplete",
    )
    calibration_buckets: list[list[float]] = Field(
        default_factory=lambda: [
            [95.0, 100.0], [90.0, 95.0], [85.0, 90.0],
            [80.0, 85.0], [75.0, 80.0], [0.0, 75.0],
        ],
        description="Confidence calibration bucket ranges as [low, high)",
    )


class OperationalConfig(BaseModel):
    """Production observability & operational-safety configuration.

    Governs the operational-health monitor: heartbeat/liveness tracking,
    execution-health counters, degraded-condition detection, and Telegram
    alerting with dedup/cooldown/recovery. These settings only influence
    monitoring and alerting; they never change order placement behaviour
    (safe-degradation gating is enforced by the existing market-data and
    pre-trade gates).
    """

    enabled: bool = Field(
        default=True,
        description="Enable the operational-health monitor and alerting",
    )
    broker_failure_threshold: int = Field(
        default=3,
        ge=1,
        le=100,
        description=(
            "Repeated broker health-check failures within the window that "
            "mark the broker unhealthy and trigger a degraded alert."
        ),
    )
    broker_failure_window_seconds: float = Field(
        default=300.0,
        ge=1.0,
        le=86400.0,
        description="Trailing window for counting repeated broker failures",
    )
    unresolved_orders_threshold: int = Field(
        default=5,
        ge=1,
        le=1000,
        description=(
            "Outstanding UNKNOWN/unresolved orders at which a degraded "
            "operational state is declared."
        ),
    )
    reconcile_failure_threshold: int = Field(
        default=3,
        ge=1,
        le=100,
        description="Repeated reconciliation failures before a degraded alert",
    )
    alert_cooldown_seconds: float = Field(
        default=300.0,
        ge=0.0,
        le=86400.0,
        description="Minimum interval before the same alert may be re-sent",
    )
    alert_dedup_seconds: float = Field(
        default=600.0,
        ge=0.0,
        le=86400.0,
        description="Window in which identical alerts are suppressed",
    )
    recovery_alert_enabled: bool = Field(
        default=True,
        description="Send a Telegram recovery notification when a condition clears",
    )
    heartbeat_enabled: bool = Field(
        default=True,
        description="Track heartbeat/liveness timestamps in runtime state",
    )


class AlphaConfig(BaseModel):
    """Root configuration model for Project Alpha.

    All config sections are validated at load time. Missing optional
    sections are replaced with safe defaults.
    """

    system: SystemConfig = Field(default_factory=SystemConfig)
    logging: LoggingConfig = Field(default_factory=LoggingConfig)
    data: DataConfig = Field(default_factory=DataConfig)
    features: FeatureConfig = Field(default_factory=FeatureConfig)
    risk: RiskConfig = Field(default_factory=RiskConfig)
    execution: ExecutionConfig = Field(default_factory=ExecutionConfig)
    notifications: NotificationConfig = Field(default_factory=NotificationConfig)
    signals: SignalConfig = Field(default_factory=SignalConfig)
    signal_quality: SignalQualityConfig = Field(default_factory=SignalQualityConfig)
    backtest: BacktestSectionConfig = Field(default_factory=BacktestSectionConfig)
    angel_one: AngelOneConfig = Field(default_factory=AngelOneConfig)
    upstox: UpstoxConfig = Field(default_factory=UpstoxConfig)
    failover: FailoverConfig = Field(default_factory=FailoverConfig)
    runtime: RuntimeConfig = Field(default_factory=RuntimeConfig)
    state: StateConfig = Field(default_factory=StateConfig)
    evidence: EvidenceConfig = Field(default_factory=EvidenceConfig)
    operational: OperationalConfig = Field(default_factory=OperationalConfig)
    video: VideoConfig = Field(default_factory=VideoConfig)
