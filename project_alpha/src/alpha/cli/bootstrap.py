"""Application bootstrap — wires all components together.

Initialization order:
    1. Load config
    2. Initialize logger
    3. Initialize event bus
    4. Initialize audit logger
    5. Initialize market data provider
    6. Initialize signal service
    7. Initialize portfolio service
    8. Initialize risk engine
    9. Initialize execution service
    10. Initialize notification/monitoring services
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.infrastructure.state.errors import StateCorruptionError
from alpha.infrastructure.state.persister import SafetyStatePersister
from alpha.infrastructure.state.store import StateStore
from alpha.monitoring.service import MonitoringService
from alpha.notifications.telegram import TelegramNotifier


@dataclass
class BootstrapContext:
    """Holds references to all initialized application components."""

    config: AlphaConfig
    event_bus: EventBus = field(default_factory=EventBus)
    notifier: TelegramNotifier = field(default_factory=TelegramNotifier)
    monitoring: MonitoringService | None = None
    # Placeholder slots for component references
    audit_logger: Any = None
    market_data_provider: Any = None
    market_data_feed: Any = None
    signal_service: Any = None
    portfolio_service: Any = None
    risk_engine: Any = None
    execution_service: Any = None
    trade_storage: Any = None
    evidence_journal: Any = None
    safety_persister: Any = None
    operations: Any = None


logger = logging.getLogger(__name__)

# Shared bootstrap context. ``initialize_application`` builds the
# component graph exactly once and reuses it on subsequent calls so the
# runtime, wizard, and Telegram command listener never double-initialize.
_shared_context: BootstrapContext | None = None


def initialize_application(config: AlphaConfig) -> BootstrapContext:
    """Initialize all application components in dependency order.

    Idempotent: the first call builds and caches a shared
    ``BootstrapContext``; later calls return the same instance.

    Args:
        config: Validated application configuration.

    Returns:
        BootstrapContext with references to all initialized components.
    """
    global _shared_context

    if _shared_context is not None:
        logger.debug("Reusing existing BootstrapContext")
        return _shared_context

    _shared_context = _build_context(config)
    return _shared_context


def reset_shared_context() -> None:
    """Drop the cached context (used by tests and isolation scenarios)."""
    global _shared_context
    _shared_context = None


def _build_context(config: AlphaConfig) -> BootstrapContext:
    """Build a fresh component graph for the given configuration."""
    ctx = BootstrapContext(config=config)

    # Shared safety-state store + persister.  The persister is created after the
    # execution service (it needs the broker/reconciler), but the ``on_change``
    # callbacks below reference it lazily via the closure below, so it is safe to
    # declare the slot here and assign it later in this function.
    state_store = StateStore(config.state.state_dir)
    safety_persister: Any = None

    async def _persist_safety_state() -> None:
        """Await a single persist, logging (never raising) on failure."""
        if safety_persister is None:
            return
        try:
            ok = await safety_persister.persist()
        except Exception:  # noqa: BLE001 - persistence must never break trading
            logger.exception("Safety state persistence raised unexpectedly")
            return
        if not ok:
            # persist() already logged the underlying error; surface it so a
            # persistence failure is never silently swallowed (req 6).
            logger.warning(
                "Safety state persistence failed — trading continues but "
                "restart recovery state may be stale; see error log above"
            )

    def _safety_change() -> None:
        """Persist safety state on portfolio/risk mutations (deduped).

        ``SafetyStatePersister.persist`` is a coroutine (it awaits the
        broker's async ``export_positions``).  This sync callback is invoked
        from inside ``process_trade`` / risk-engine mutations, which in
        production run inside the event loop.  When a loop is running we
        schedule the persist as a task on it (fire-and-forget, non-blocking).
        When no loop is running (e.g. a direct synchronous call in a test or a
        one-off script) we run it to completion via ``asyncio.run`` — which is
        safe precisely because no loop is already running.
        """
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            loop = None
        if loop is not None:
            # Schedule on the running loop; the loop keeps a strong reference
            # until the task completes, so no "pending task" GC warning.
            loop.create_task(_persist_safety_state())
        else:
            try:
                asyncio.run(_persist_safety_state())
            except Exception:  # noqa: BLE001 - best-effort in sync context
                logger.exception("Synchronous safety state persistence failed")

    # 1. Logger — already configured by config loading
    _init_logger(config)

    # 2. Event bus
    ctx.event_bus = EventBus()
    logger.info("Event bus initialized")

    # 3. Audit logger
    ctx.audit_logger = _init_audit_logger(config)
    logger.info("Audit logger initialized")

    # 4. Market data provider
    ctx.market_data_provider = _init_market_data(config)
    logger.info("Market data provider initialized")

    # 4b. Real-time market data feed (wraps the provider, publishes events)
    ctx.market_data_feed = _init_market_data_feed(config, ctx)
    logger.info("Market data feed initialized")

    # 5. Signal service
    ctx.signal_service = _init_signal_service(config, ctx)
    logger.info("Signal service initialized")

    # 6. Portfolio service
    ctx.portfolio_service = _init_portfolio_service(config, ctx, on_change=_safety_change)
    logger.info("Portfolio service initialized")

    # 7. Risk engine
    ctx.risk_engine = _init_risk_engine(config, ctx, on_change=_safety_change)
    logger.info("Risk engine initialized")

    # 8. Execution service
    ctx.execution_service = _init_execution_service(config, ctx)
    logger.info("Execution service initialized")

    # 8b. Restore persisted safety state (fail-closed on corruption).  Must run
    # after the risk engine exists; uses the same store the persister writes.
    _safety_restore(ctx, state_store)

    # 8c. Build the safety-state persister now that the broker/reconciler exist,
    # and register it on the context so the runner can flush it on shutdown.
    safety_persister = SafetyStatePersister(
        state_store=state_store,
        portfolio_service=ctx.portfolio_service,
        risk_engine=ctx.risk_engine,
    )
    _broker = getattr(ctx.execution_service, "_broker", None)
    _gate = getattr(ctx.execution_service, "_gate", None)
    _reconciler = getattr(_gate, "_reconciler", None) if _gate is not None else None
    safety_persister.set_sources(_broker, _reconciler)
    ctx.safety_persister = safety_persister
    logger.info("Safety state persister wired into runtime lifecycle")

    # 9. Analytics trade storage
    ctx.trade_storage = _init_trade_storage()
    logger.info("Trade storage initialized")

    # 10. Evidence journal
    ctx.evidence_journal = _init_evidence_journal(config, ctx)
    logger.info("Evidence journal initialized")

    # 10b. Wire market-data evidence into the journal (the feed was built
    # earlier, so attach the journal to it once both exist).
    if ctx.market_data_feed is not None and ctx.evidence_journal is not None:
        ctx.market_data_feed.evidence_journal = ctx.evidence_journal

    # 11. Notifications and monitoring
    # broker_health() calls broker.health_check() which lives on
    # BrokerAdapter, not ExecutionService — extract the actual adapter.
    _broker_adapter = None
    if ctx.execution_service is not None:
        _broker_adapter = getattr(ctx.execution_service, "_broker", None)

    ctx.notifier = TelegramNotifier(config.notifications.telegram)
    ctx.monitoring = MonitoringService(
        event_bus=ctx.event_bus,
        notifier=ctx.notifier,
        config=config.notifications,
        broker=_broker_adapter,
        market_data_provider=ctx.market_data_provider,
        market_feed=ctx.market_data_feed,
        audit_logger=ctx.audit_logger,
        app_config=config,
    )
    if ctx.notifier.enabled:
        logger.info("Telegram notifier enabled")
    logger.info("Monitoring service initialized")

    # 11b. Kill-switch alerts: route risk-engine kill events to Telegram.
    if ctx.risk_engine is not None and ctx.notifier is not None:
        ctx.risk_engine.on_alert = _kill_switch_alert_handler(ctx.notifier)
        logger.info("Kill switch alert handler attached")

    # 11c. Operational-health monitor (Phase 4 Task 2): heartbeat/liveness,
    # execution-health tracking, and deduplicated/cooldown-bounded alerting.
    # Built after the notifier/monitoring/risk-engine exist so it can observe
    # them; attached as the execution service's health-monitor observer.
    try:
        from alpha.operations import OperationalHealthMonitor

        ctx.operations = OperationalHealthMonitor(
            config=config.operational,
            notifier=ctx.notifier,
            event_bus=ctx.event_bus,
            risk_engine=ctx.risk_engine,
        )
        ctx.operations.start()
        if ctx.execution_service is not None:
            ctx.execution_service.health_monitor = ctx.operations
            _gate = getattr(ctx.execution_service, "_gate", None)
            if _gate is not None:
                _gate._operations = ctx.operations
        logger.info("Operational health monitor initialized")
    except Exception:
        logger.exception("Operational health monitor failed to initialize")
        ctx.operations = None


    return ctx


# ---------------------------------------------------------------------------
# Private component initializers (stubs that can be swapped for real wiring)
# ---------------------------------------------------------------------------


def _init_logger(config: AlphaConfig) -> None:
    """Configure Python logging based on config (stub for full logger setup)."""
    # AppLogger handles handler setup idempotently; only set level here.
    level = getattr(logging, config.logging.level.upper(), logging.INFO)
    logging.getLogger().setLevel(level)


def _init_audit_logger(config: AlphaConfig) -> Any:
    """Initialize the audit logger.

    Returns None if audit module is not available or cannot be initialized.
    """
    try:
        from alpha.infrastructure.logging.audit import AuditLogger

        return AuditLogger()
    except Exception:
        return None


def _init_market_data(config: AlphaConfig) -> Any:
    """Initialize the market data provider.

    Selects the provider based on mode:
      - ``backtest`` → CSV file provider (config-driven raw path)
      - ``data.nse.source == "angel_one"`` → Angel One SmartAPI live feed
        (falls back to yfinance when credentials are missing)
      - All other modes → live yfinance provider (falls back to CSV,
        then to an auto-populated cache-backed CSV)

    When ``failover.enabled`` is true, the primary provider is wrapped in
    a ``FailoverMarketDataProvider`` that automatically switches to an
    Upstox secondary on rate-limit or transient failure.

    Returns None if no provider can be initialized.
    """
    if config.system.mode == "backtest":
        return _init_csv_provider(config)

    primary_provider = None
    if config.data.nse.source == "angel_one":
        primary_provider = _init_angel_one_provider(config)
        if primary_provider is not None:
            logger.info("Angel One market data provider initialized")
        else:
            logger.info("Angel One provider unavailable — falling back to yfinance")

    if primary_provider is None:
        primary_provider = _init_yfinance_provider()
        if primary_provider is None:
            primary_provider = _init_csv_provider(config)
        if primary_provider is None:
            primary_provider = _init_cached_csv_provider(config)
        if primary_provider is None:
            return None
        return primary_provider

    if config.failover.enabled and config.upstox.enabled:
        secondary = _init_upstox_provider(config)
        if secondary is not None:
            from alpha.intelligence.market_data.failover_provider import (
                FailoverMarketDataProvider,
            )

            logger.info(
                "Wrapping primary provider with FailoverMarketDataProvider "
                "(secondary=Upstox)"
            )
            return FailoverMarketDataProvider(
                primary=primary_provider,
                secondary=secondary,
                config=config,
            )
        logger.warning(
            "Failover enabled but Upstox provider unavailable — "
            "running with primary only"
        )

    return primary_provider


def _init_angel_one_provider(config: AlphaConfig) -> Any:
    """Try to create an Angel One SmartAPI live market data provider.

    Requires configured Angel One credentials *and* the ``smartapi-python``
    package.  Returns None when either is missing so the caller can fall back
    to yfinance/CSV instead of failing at login time.
    """
    a = config.angel_one
    if not (a.api_key and a.client_code and a.password):
        logger.info("Angel One credentials missing — skipping Angel One data provider")
        return None
    if not _smartapi_available():
        logger.warning(
            "smartapi-python not installed — skipping Angel One data provider "
            "(install with `pip install '.[broker]'` or `pip install smartapi-python`)"
        )
        return None
    try:
        from alpha.intelligence.market_data.angel_one_provider import (
            AngelOneMarketDataProvider,
            SharedSmartApiRateLimiter,
        )

        symbol_mapper = _load_angel_symbol_mapper(config)
        feed_cfg = config.data.feed

        # Create the shared global rate limiter once, so both the data
        # provider and the broker adapter share the same pacing clock.
        shared_limiter = SharedSmartApiRateLimiter(
            min_interval_seconds=a.api_min_interval_seconds or 2.0,
            max_wait_seconds=a.api_max_wait_seconds or 30.0,
            rate_limit_backoff_seconds=a.rate_limit_backoff_seconds,
            rate_limit_backoff_max_seconds=a.rate_limit_backoff_max_seconds,
        )

        return AngelOneMarketDataProvider(
            config=config,
            symbol_mapper=symbol_mapper,
            reconnect_max_attempts=feed_cfg.reconnect_max_attempts,
            reconnect_backoff_seconds=feed_cfg.reconnect_backoff_seconds,
            candle_cache_ttl_seconds=feed_cfg.candle_cache_ttl_seconds,
            rate_limiter=shared_limiter,
        )
    except ImportError:
        return None
    except Exception:
        return None


def _smartapi_available() -> bool:
    """Return True when the ``smartapi-python`` package can be imported."""
    from alpha.common.utils import import_smartapi

    return import_smartapi() is not None


def _upstox_available() -> bool:
    """Return True when the ``upstox-python-sdk`` package can be imported."""
    try:
        import upstox_client  # noqa: F401

        return True
    except ImportError:
        return False


def _init_upstox_provider(config: AlphaConfig) -> Any:
    """Try to create an Upstox market data provider.

    Requires configured Upstox credentials (Analytics Token) AND the
    ``upstox-python-sdk`` package.  Returns None when either is missing.
    """
    uc = config.upstox
    if not (uc.analytics_token or uc.access_token):
        logger.info("Upstox credentials missing — skipping Upstox data provider")
        return None
    if not _upstox_available():
        logger.warning(
            "upstox-python-sdk not installed — skipping Upstox data provider "
            "(install with `pip install upstox-python-sdk`)"
        )
        return None
    try:
        from alpha.intelligence.market_data.instrument_mapper import InstrumentMapper
        from alpha.intelligence.market_data.upstox_provider import (
            UpstoxMarketDataProvider,
        )

        mapper = InstrumentMapper()
        return UpstoxMarketDataProvider(config=config, instrument_mapper=mapper)
    except ImportError:
        return None
    except Exception:
        return None


def _load_angel_symbol_mapper(config: AlphaConfig) -> Any:
    """Load the Angel One symbol mapper (CSV-backed) for the data provider.

    Returns None when the mapper module or CSV file is unavailable, in which
    case the provider falls back to its built-in index token defaults.
    """
    try:
        from alpha.execution.brokers.symbol_mapper import AngelOneSymbolMapper

        mapper = AngelOneSymbolMapper()
        csv_path = config.angel_one.symbol_mapping_csv or "config/angel_one_symbols.csv"
        if csv_path:
            try:
                mapper.load(csv_path)
                return mapper
            except Exception as exc:
                logger.warning("Symbol mapping CSV could not be loaded: %s", exc)
        return mapper
    except Exception:
        return None


def _init_market_data_feed(config: AlphaConfig, ctx: BootstrapContext) -> Any:
    """Create the real-time market data feed wrapper around the provider.

    The feed is created but not started; the runner starts it once the market
    opens.  Returns None when streaming is disabled or no provider exists.
    """
    if ctx.market_data_provider is None or not config.data.feed.feed_enabled:
        return None
    try:
        from alpha.intelligence.market_data.realtime_feed import RealtimeFeed
        from alpha.intelligence.market_data.session import MarketSession

        return RealtimeFeed(
            provider=ctx.market_data_provider,
            event_bus=ctx.event_bus,
            config=config,
            session=MarketSession(),
            audit_logger=ctx.audit_logger,
        )
    except (ImportError, Exception):
        return None


def _init_csv_provider(config: AlphaConfig) -> Any:
    """Try to create a CSV-based market data provider.

    Uses the configured raw data path (``data.storage.raw_path``) with
    a ``candles.csv`` file.  Returns None when the file is missing.
    """
    try:
        from alpha.intelligence.market_data.csv_provider import CsvMarketDataProvider

        csv_path = _raw_path_for(config, "candles.csv")
        if not csv_path.exists():
            logger.warning("Candles CSV not found: %s", csv_path)
            return None
        return CsvMarketDataProvider(csv_path)
    except Exception:
        return None


def _init_cached_csv_provider(config: AlphaConfig) -> Any:
    """Fallback provider backed by the data cache.

    Uses :class:`NiftyDataCache` to load (download + cache) daily data,
    then serves it through the CSV provider.  Returns None if the data
    cannot be obtained.
    """
    try:
        from alpha.intelligence.market_data.csv_provider import CsvMarketDataProvider
        from alpha.validation.data_cache import NiftyDataCache

        cache = NiftyDataCache(symbol="NIFTY")
        candles = cache.load()
        if not candles:
            return None
        # Defensive: offline cached CSVs (daily data) must never silently
        # masquerade as fresh live market data.  Flag loudly when the newest
        # candle is older than the configured freshness window, so the
        # operator knows live providers failed and this is a stale fallback.
        _warn_if_cached_csv_stale(config, candles, cache.csv_path)
        return CsvMarketDataProvider(cache.csv_path)
    except Exception:
        logger.warning("Cached market data fallback failed")
        return None


def _raw_path_for(config: AlphaConfig, filename: str) -> Path:
    """Resolve a file inside the configured raw data directory."""
    raw = config.data.storage.raw_path
    return Path(raw) / filename


def _warn_if_cached_csv_stale(config: AlphaConfig, candles: list[Any], csv_path: Any) -> None:
    """Emit a loud warning when an offline cached CSV is stale.

    Used as a defensive guard when the cached-CSV provider is selected as a
    fallback.  Daily offline CSVs can never satisfy a sub-daily freshness
    window; flagging this prevents the fallback from silently masquerading as
    live market data in a non-backtest runtime.
    """
    try:
        from alpha.common.utils import utc_now

        if not candles:
            return
        fresh = config.data.safety.candle_freshness_seconds
        last = max(c.close_timestamp or c.timestamp for c in candles)
        if last.tzinfo is not None:
            last_naive = last.replace(tzinfo=None)
        else:
            last_naive = last
        now = utc_now()
        if now.tzinfo is not None:
            now_naive = now.replace(tzinfo=None)
        else:
            now_naive = now
        age_s = (now_naive - last_naive).total_seconds()
        mode = config.system.mode
        if mode != "backtest" and age_s > fresh:
            logger.warning(
                "Cached CSV market-data fallback is STALE (%ds old, last candle "
                "%s UTC, mode=%s, freshness=%ds). Live providers failed or are "
                "unreachable; no fresh intra-day market data will reach the "
                "strategy. Check Angel One / Upstox credentials and connectivity. "
                "(csv=%s)",
                int(age_s),
                str(last_naive),
                mode,
                int(fresh),
                str(csv_path),
            )
    except Exception:
        logger.debug("Cached CSV staleness check failed; skipping", exc_info=True)


def _init_yfinance_provider() -> Any:
    """Try to create a yfinance-based live market data provider.

    Returns None if yfinance is not installed.
    """
    try:
        from alpha.intelligence.market_data.yfinance_provider import (
            YfinanceMarketDataProvider,
        )

        return YfinanceMarketDataProvider()
    except ImportError:
        logger.info("yfinance not available — falling back to CSV provider")
        return None
    except Exception:
        return None


def _init_signal_service(config: AlphaConfig, ctx: BootstrapContext) -> Any:
    """Initialize the signal service.

    Returns None if signal module is not available.
    """
    try:
        from alpha.intelligence.signals.service import SignalService

        return SignalService(
            event_bus=ctx.event_bus,
            strategies=[],
            audit_logger=ctx.audit_logger,
            min_confidence=config.signals.effective_min_confidence(config.execution.mode),
            dedup_cooldown_minutes=config.signals.dedup_cooldown_minutes,
        )
    except (ImportError, Exception):
        return None


def _init_portfolio_service(
    config: AlphaConfig, ctx: BootstrapContext, on_change: Any = None
) -> Any:
    """Initialize the portfolio service.

    Returns None if portfolio module is not available.
    """
    try:
        from alpha.portfolio.service import PortfolioService

        return PortfolioService(
            event_bus=ctx.event_bus,
            audit_logger=ctx.audit_logger,
            config=config,
            on_change=on_change,
        )
    except (ImportError, Exception):
        return None


def _init_risk_engine(
    config: AlphaConfig, ctx: BootstrapContext, on_change: Any = None
) -> Any:
    """Initialize the risk engine.

    Returns None if risk module is not available.
    """
    try:
        from alpha.risk.engine import RiskEngine

        return RiskEngine(
            portfolio_service=ctx.portfolio_service,
            config=config,
            event_bus=ctx.event_bus,
            audit_logger=ctx.audit_logger,
            on_change=on_change,
        )
    except (ImportError, Exception):
        return None


def _safety_restore(ctx: BootstrapContext, state_store: Any) -> None:
    """Load the persisted safety-state snapshot and restore it into the runtime.

    Fail-closed: if a snapshot file exists but is missing, invalid JSON,
    wrong schema version, or fails validation, ``StateStore.load()`` raises
    ``StateCorruptionError`` and we let it propagate so the process does NOT
    start with reset safety state.  A *missing* snapshot is treated as a
    legitimate fresh start and is tolerated.

    Only the risk-engine safety counters (kill switch, daily loss, cooldown,
    drawdown, circuit breaker) are restored here.  Portfolio positions are
    re-derived at runtime from the authoritative broker feed via the
    reconciler, so restoring them from a local snapshot is intentionally
    avoided to prevent conflicting with live broker truth.
    """
    if state_store is None or not state_store.exists():
        logger.info("No prior safety-state snapshot found — fresh start")
        return
    try:
        snapshot = state_store.load()
    except StateCorruptionError as exc:
        logger.critical(
            "Safety-state snapshot is corrupt — refusing to start with reset safety state "
            "(fail-closed): %s",
            exc,
        )
        raise
    if ctx.risk_engine is not None and snapshot is not None:
        try:
            ctx.risk_engine.load_state(snapshot.risk)
            logger.info("Restored safety state from persisted snapshot")
        except Exception:
            logger.exception("Failed to restore safety state from snapshot")
            raise


def _kill_switch_alert_handler(notifier: Any) -> Any:
    """Build the risk-engine kill-switch alert handler for a notifier.

    Sends a plain-text alert when the notifier is enabled. Fail-safe: any
    error is swallowed upstream (the kill itself is already in effect and
    audited); this handler must never raise into the engine.
    """
    from alpha.notifications.formatting import format_kill_switch_alert

    def handler(event: Any) -> None:
        if not getattr(notifier, "enabled", False):
            return
        notifier.send_message(format_kill_switch_alert(event))

    return handler


def _init_execution_service(config: AlphaConfig, ctx: BootstrapContext) -> Any:
    """Initialize the execution service with the configured broker.

    Broker selection:
      - ``execution.broker == "angel_one"`` with ``execution.mode`` in
        (``live``, ``paper_angel``) → Angel One SmartAPI adapter.
      - Otherwise → paper broker adapter (default).

    Returns None in production mode unless explicitly enabled.
    Returns None if execution module is not available.

    The execution service is guarded by an independent pre-trade gate
    (P0-2) that blocks any order before it reaches the broker unless the
    full safety state is healthy.
    """
    if config.system.mode == "production" and config.execution.mode != "live":
        logger.warning("Live trading not enabled — execution service not started")
        return None
    broker: Any = None
    try:
        from alpha.execution.brokers.symbol_mapper import AngelOneSymbolMapper
        from alpha.execution.gate import PreTradeExecutionGate
        from alpha.execution.order_store import OrderStore
        from alpha.execution.reconciliation import BrokerPositionReconciler
        from alpha.execution.service import ExecutionService

        order_store = OrderStore()

        def _build_gate(broker: Any) -> PreTradeExecutionGate:
            reconciler = BrokerPositionReconciler(
                broker=broker,
                portfolio_service=ctx.portfolio_service,
                audit_logger=ctx.audit_logger,
            )
            gate = PreTradeExecutionGate(
                broker=broker,
                config=config,
                portfolio_service=ctx.portfolio_service,
                risk_engine=ctx.risk_engine,
                market_data_provider=ctx.market_data_provider,
                market_feed=ctx.market_data_feed,
                reconciliation_check=reconciler.reconcile,
                order_store=order_store,
            )
            # Expose the reconciler so the safety-state persister can capture the
            # last reconciliation result (best-effort; persister tolerates None).
            gate._reconciler = reconciler
            return gate

        if config.execution.broker == "angel_one" and config.execution.mode in (
            "live",
            "paper_angel",
        ):
            if not config.angel_one.enable_live_trading:
                logger.warning(
                    "angel_one.enable_live_trading is False — falling back to paper broker"
                )
            else:
                from alpha.execution.brokers.angel_one import AngelOneBrokerAdapter

                symbol_mapper = AngelOneSymbolMapper()
                csv_path = config.angel_one.symbol_mapping_csv
                if csv_path:
                    try:
                        symbol_mapper.load(csv_path)
                    except Exception as exc:
                        logger.error("Symbol mapping CSV could not be loaded: %s", exc)

                # Pass the shared rate limiter from the market data
                # provider so broker + provider share one pacing clock.
                shared_limiter = None
                if ctx.market_data_provider is not None:
                    shared_limiter = getattr(
                        ctx.market_data_provider, "rate_limiter", None,
                    )

                broker = AngelOneBrokerAdapter(
                    config=config,
                    symbol_mapper=symbol_mapper,
                    rate_limiter=shared_limiter,
                )
                logger.info(
                    "Execution broker: Angel One SmartAPI (mode=%s)",
                    config.execution.mode,
                )
                return ExecutionService(
                    broker=broker,
                    event_bus=ctx.event_bus,
                    audit_logger=ctx.audit_logger,
                    config=config,
                    gate=_build_gate(broker),
                    order_store=order_store,
                )

        from alpha.execution.paper_broker import PaperBrokerAdapter

        broker = PaperBrokerAdapter()
        return ExecutionService(
            broker=broker,
            event_bus=ctx.event_bus,
            audit_logger=ctx.audit_logger,
            config=config,
            gate=_build_gate(broker),
            order_store=order_store,
        )
    except (ImportError, Exception):
        return None


def _init_trade_storage() -> Any:
    """Initialize the analytics trade storage.

    Returns None if the analytics module is not available.
    """
    try:
        from alpha.analytics.storage import TradeStorage
        return TradeStorage()
    except Exception:
        return None


def _init_evidence_journal(config: AlphaConfig, ctx: BootstrapContext) -> Any:
    """Initialize the evidence journal.

    Returns None if the evidence module is not available.
    """
    try:
        from alpha.evidence.journal import EvidenceJournal
        from alpha.evidence.regime import IndicatorRegimeDetector
        from alpha.evidence.storage import EvidenceStore

        return EvidenceJournal(
            store=EvidenceStore(config.evidence.journal_dir),
            event_bus=ctx.event_bus,
            audit_logger=ctx.audit_logger,
            regime_detector=IndicatorRegimeDetector(),
            config=config.evidence,
            run_id="",
            request_id="",
        )
    except (ImportError, Exception):
        return None
