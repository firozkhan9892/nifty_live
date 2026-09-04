"""CLI application entry point for Project Alpha.

Usage:
    alpha --help
    alpha version
    alpha config validate
    alpha backtest run --config backtest.yaml
    alpha paper start
    alpha health check
    alpha report generate <path>
    alpha runtime start [--mode paper] [--interval 60] [--symbols NIFTY,BANKNIFTY]
"""

from __future__ import annotations

import argparse
import asyncio
import datetime
import os
import sys
from pathlib import Path
from typing import Any

from alpha._version import __version__
from alpha.cli.reporting import generate_cli_report
from alpha.cli.safety import run_safety_checks
from alpha.common.errors import ConfigError
from alpha.infrastructure.config.loader import load_config


def build_parser() -> argparse.ArgumentParser:
    """Build the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="alpha",
        description="Project Alpha — Quantitative Trading Research Platform for Indian Markets",
    )
    parser.add_argument(
        "--mode",
        choices=["development", "backtest", "paper", "production"],
        default=None,
        help="Override system mode",
    )
    parser.add_argument(
        "--config",
        type=str,
        default=None,
        help="Path to config directory (default: ./config/)",
    )
    parser.add_argument(
        "-v", "--verbose",
        action="store_true",
        help="Enable verbose output",
    )

    sub = parser.add_subparsers(dest="command", help="Available commands")

    # alpha version
    sub.add_parser("version", help="Show version information")

    # alpha config validate
    sub.add_parser("config", help="Validate configuration").add_argument(
        "action", nargs="?", default="validate", choices=["validate"],
        help="Config action (default: validate)",
    )

    # alpha backtest run
    bt_parser = sub.add_parser("backtest", help="Run backtest")
    bt_parser.add_argument("action", nargs="?", default="run", choices=["run"])
    bt_parser.add_argument(
        "--config", type=str, default="config/backtest.yaml",
        help="Backtest config file path",
    )

    # alpha paper start
    paper_parser = sub.add_parser("paper", help="Start paper trading")
    paper_parser.add_argument("action", nargs="?", default="start", choices=["start", "stop"])

    # alpha health check
    sub.add_parser("health", help="Run system health check").add_argument(
        "action", nargs="?", default="check", choices=["check"],
    )

    # alpha report generate
    report_parser = sub.add_parser("report", help="Generate report from backtest output")
    report_parser.add_argument("action", nargs="?", default="generate", choices=["generate"])
    report_parser.add_argument("path", type=str, help="Path to backtest JSON result file")
    report_parser.add_argument(
        "--output", type=str, default=None,
        help="Output path for generated report",
    )

    # alpha perf-report
    perf_parser = sub.add_parser("perf-report", help="Performance analytics from recorded trades")
    perf_parser.add_argument(
        "--period", type=str, default="all",
        choices=["today", "week", "month", "all"],
        help="Time period to analyze (default: all)",
    )
    perf_parser.add_argument(
        "--strategy", type=str, default=None,
        help="Filter by strategy ID",
    )
    perf_parser.add_argument(
        "--export", type=str, default=None,
        choices=["csv", "xlsx", "json", "markdown"],
        help="Export format (default: terminal output)",
    )
    perf_parser.add_argument(
        "--output", type=str, default=None,
        help="Output path for exported file",
    )

    # alpha telegram-test
    sub.add_parser("telegram-test", help="Send a test Telegram notification")

    # alpha journal
    journal_parser = sub.add_parser("journal", help="Evidence & trade intelligence journal report")
    journal_parser.add_argument(
        "--period", type=str, default="all",
        choices=["today", "week", "month", "all"],
        help="Time period to analyze (default: all)",
    )
    journal_parser.add_argument(
        "--strategy", type=str, default=None,
        help="Filter by strategy ID",
    )
    journal_parser.add_argument(
        "--symbol", type=str, default=None,
        help="Filter by symbol",
    )
    journal_parser.add_argument(
        "--rejected", action="store_true",
        help="Only include rejected signals",
    )
    journal_parser.add_argument(
        "--export", type=str, default=None,
        choices=["json", "markdown"],
        help="Export format (default: terminal markdown)",
    )
    journal_parser.add_argument(
        "--output", type=str, default=None,
        help="Output path for exported file",
    )

    # alpha telegram-bot
    sub.add_parser("telegram-bot", help="Start Telegram bot (control via /start /stop)")

    # alpha launch
    sub.add_parser("launch", help="Launch Project Alpha (opens Setup Wizard on first launch)")

    # alpha setup (Settings / Reconfigure)
    sub.add_parser("setup", help="Open the Setup Wizard to update Telegram / broker credentials")

    # alpha ml train
    ml_parser = sub.add_parser("ml", help="Train an ML model")
    ml_parser.add_argument("action", nargs="?", default="train", choices=["train"])
    ml_parser.add_argument(
        "--model-type", type=str, default="sklearn",
        choices=["majority_class", "mean_return", "ma_direction", "sklearn", "random_forest"],
        help="Model type (default: sklearn)",
    )
    ml_parser.add_argument(
        "--horizon", type=int, default=1, choices=range(1, 11),
        help="Label horizon in periods (default: 1)",
    )
    ml_parser.add_argument(
        "--symbol", type=str, default=None,
        help="Symbol to train on (default: first from config)",
    )
    ml_parser.add_argument(
        "--days", type=int, default=30,
        help="Days of history to fetch (default: 30)",
    )

    # alpha runtime start
    rt_parser = sub.add_parser("runtime", help="Run the production runtime")
    rt_parser.add_argument("action", nargs="?", default="start", choices=["start"])
    rt_parser.add_argument(
        "--interval", type=int, default=60, choices=[15, 30, 60, 300],
        help="Trading cycle interval in seconds (default: 60)",
    )
    rt_parser.add_argument(
        "--symbols", type=str, default=None,
        help="Comma-separated list of symbols (default: from config)",
    )

    # alpha dashboard
    dash_parser = sub.add_parser("dashboard", help="Start the research dashboard")
    dash_parser.add_argument(
        "--port", type=int, default=8501,
        help="Dashboard server port (default: 8501)",
    )

    # alpha validate
    val_parser = sub.add_parser("validate", help="Run historical validation pipeline")
    val_parser.add_argument(
        "--refresh-data", action="store_true",
        help="Force fresh data download from yfinance",
    )
    val_parser.add_argument(
        "--threshold", type=float, nargs="+", default=None,
        help="Custom threshold levels (default: 75 80 85 90 95)",
    )
    val_parser.add_argument(
        "--years", type=str, default=None,
        help="Year ranges as 'start-end' (default: 2018-2022 2023-2026)",
    )
    val_parser.add_argument(
        "--export", type=str, default=None,
        choices=["markdown", "html"],
        help="Export format (default: terminal markdown)",
    )
    val_parser.add_argument(
        "--output", type=str, default=None,
        help="Output file path for exported report",
    )
    val_parser.add_argument(
        "--symbol", type=str, default="NIFTY",
        help="Symbol to validate (default: NIFTY)",
    )

    # alpha data quote/history/stream
    data_parser = sub.add_parser("data", help="Live market data via Angel One")
    data_sub = data_parser.add_subparsers(dest="data_action", help="Data actions")

    quote_parser = data_sub.add_parser("quote", help="Fetch the latest quote")
    quote_parser.add_argument(
        "--symbol", type=str, default="NIFTY",
        help="Instrument (default: NIFTY)",
    )
    quote_parser.add_argument(
        "--exchange", type=str, default="NSE",
        help="Exchange (default: NSE)",
    )

    hist_parser = data_sub.add_parser("history", help="Fetch historical candles")
    hist_parser.add_argument(
        "--symbol", type=str, default="NIFTY",
        help="Instrument (default: NIFTY)",
    )
    hist_parser.add_argument(
        "--interval", type=str, default="5m",
        choices=["1m", "5m", "15m", "30m", "1h", "2h", "1d", "1w"],
        help="Candle interval (default: 5m)",
    )
    hist_parser.add_argument(
        "--days", type=int, default=1,
        help="Days of history to fetch (default: 1)",
    )
    hist_parser.add_argument(
        "--limit", type=int, default=0,
        help="Print only the last N candles (0 = all)",
    )

    stream_parser = data_sub.add_parser("stream", help="Stream live ticks")
    stream_parser.add_argument(
        "--symbol", type=str, default="NIFTY",
        help="Instrument (default: NIFTY)",
    )
    stream_parser.add_argument(
        "--exchange", type=str, default="NSE",
        help="Exchange (default: NSE)",
    )
    stream_parser.add_argument(
        "--count", type=int, default=5,
        help="Stop after N ticks (default: 5)",
    )

    return parser


def _startup_diagnostic() -> None:
    """Print runtime import paths (opt-in via ALPHA_STARTUP_DIAG=1)."""
    try:
        import alpha

        alpha_file = alpha.__file__
    except Exception as exc:  # pragma: no cover - diagnostic path
        alpha_file = f"<unavailable: {exc}>"
    try:
        from alpha._version import __version__ as _v
    except Exception:  # pragma: no cover - diagnostic path
        _v = "?"
    try:
        import alpha.notifications.telegram_bot as _tg

        tg_file = _tg.__file__
        has_fix = hasattr(_tg, "_next_freshness_status")
    except Exception as exc:  # pragma: no cover - diagnostic path
        tg_file = f"<unavailable: {exc}>"
        has_fix = False
    print(f"[startup-diag] python={sys.executable}")
    print(f"[startup-diag] version={_v}")
    print(f"[startup-diag] cwd={Path.cwd()}")
    print(f"[startup-diag] import_alpha={alpha_file}")
    print(f"[startup-diag] telegram_bot={tg_file}")
    print(f"[startup-diag] has_next_freshness_gate={has_fix}")


def main(argv: list[str] | None = None) -> int:
    """Main CLI entry point.

    Args:
        argv: Command-line arguments (defaults to sys.argv[1:]).

    Returns:
        Exit code (0 for success, 1 for error).
    """
    # Ensure UTF-8 output on Windows to support emoji characters
    if hasattr(sys.stdout, "reconfigure"):
        try:
            sys.stdout.reconfigure(encoding="utf-8")
            sys.stderr.reconfigure(encoding="utf-8")
        except Exception:
            pass

    if os.environ.get("ALPHA_STARTUP_DIAG"):
        _startup_diagnostic()

    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        if args.command == "version":
            return _cmd_version(args)

        if args.command == "launch":
            return _cmd_launch(args)

        if args.command == "setup":
            return _cmd_setup(args)

        # All other commands need config
        config = load_config(mode=args.mode)

        # Run safety checks before any command
        run_safety_checks(config)

        if args.command == "config":
            return _cmd_config_validate(args, config)

        if args.command == "backtest":
            return _cmd_backtest(args, config)

        if args.command == "paper":
            return _cmd_paper(args, config)

        if args.command == "health":
            return _cmd_health(args, config)

        if args.command == "report":
            return _cmd_report(args)

        if args.command == "perf-report":
            return _cmd_perf_report(args)

        if args.command == "journal":
            return _cmd_journal(args, config)

        if args.command == "ml":
            return _cmd_ml_train(args, config)

        if args.command == "runtime":
            return _cmd_runtime(args, config)

        if args.command == "telegram-test":
            return _cmd_telegram_test(args, config)

        if args.command == "telegram-bot":
            return _cmd_telegram_bot(config)

        if args.command == "dashboard":
            return _cmd_dashboard(args)

        if args.command == "validate":
            return _cmd_validate(args, config)

        if args.command == "data":
            return _cmd_data(args, config)

        # No command given
        parser.print_help()
        return 0

    except ConfigError as e:
        print(f"Configuration error: {e}", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        if args and getattr(args, "verbose", False):
            import traceback
            traceback.print_exc()
        return 1


# ---------------------------------------------------------------------------
# Command handlers
# ---------------------------------------------------------------------------


def _cmd_version(args: argparse.Namespace) -> int:
    print(f"Project Alpha v{__version__}")
    print("Quantitative Trading Research Platform for Indian Markets")
    return 0


def _cmd_launch(args: argparse.Namespace) -> int:
    """Launch Project Alpha — Setup Wizard only when not yet configured."""
    from alpha.gui.launcher import launch as smart_launch

    return smart_launch(reconfigure=False)


def _cmd_setup(args: argparse.Namespace) -> int:
    """Open the Setup Wizard (Settings / Reconfigure)."""
    from alpha.gui.launcher import launch as smart_launch

    return smart_launch(reconfigure=True)


def _cmd_config_validate(args: argparse.Namespace, config: Any) -> int:
    print("Configuration valid")
    print(f"  Mode: {config.system.mode}")
    print(f"  Broker: {config.execution.broker}")
    print(f"  Notifications: {'enabled' if config.notifications.telegram.enabled else 'disabled'}")
    return 0


def _cmd_backtest(args: argparse.Namespace, config: Any) -> int:
    """Run a backtest.

    NOTE: Full CLI backtest execution is planned for v1.1.
    Use ``from alpha.backtest.engine import BacktestEngine`` directly.
    """
    print("Backtest engine is available via the Python API:", file=sys.stderr)
    print("  from alpha.backtest.engine import BacktestEngine", file=sys.stderr)
    print("  from alpha.backtest.models import BacktestConfig", file=sys.stderr)
    print("  engine = BacktestEngine(config)", file=sys.stderr)
    print("  result = engine.run()", file=sys.stderr)
    print("CLI integration is planned for v1.1.", file=sys.stderr)
    return 0


def _cmd_paper(args: argparse.Namespace, config: Any) -> int:
    """Send a market update notification and exit."""
    if args.action == "stop":
        print("Paper trading stop is not available via CLI yet. See v1.1 roadmap.", file=sys.stderr)
        return 0

    from alpha.cli.bootstrap import initialize_application
    from alpha.common.utils import utc_now
    from alpha.intelligence.market_data.models import TimeFrame
    from alpha.intelligence.market_data.provider import HistoricalCandleRequest
    from alpha.intelligence.market_data.session import MarketSession
    from alpha.runtime.runner import (
        _compute_market_snapshot,
        _compute_sl_target,
        _create_strategies,
        format_market_update,
    )

    symbols = config.runtime.symbols
    session = MarketSession()
    market_status = "OPEN" if session.is_market_open() else "CLOSED"

    ctx = initialize_application(config)

    sent_any = False

    for symbol in symbols:
        price: float | None = None
        signal_action: str | None = None
        signal_confidence: float | None = None
        error: str | None = None
        indicators: dict | None = None
        sl_val: float | None = None
        target_val: float | None = None
        target2_val: float | None = None
        confidence_adjustments: list[str] = []

        provider = getattr(ctx, "market_data_provider", None)
        if provider is not None:
            try:
                import asyncio
                to_dt = utc_now()
                from_dt = to_dt - datetime.timedelta(days=7)
                request = HistoricalCandleRequest(
                    instrument=symbol,
                    interval=TimeFrame.M5,
                    from_date=from_dt,
                    to_date=to_dt,
                )
                loop = asyncio.new_event_loop()
                asyncio.set_event_loop(loop)
                try:
                    candles = loop.run_until_complete(provider.get_historical_candles(request))

                    if candles:
                        price = candles[-1].close
                        indicators = _compute_market_snapshot(candles, config)

                        strategies = _create_strategies(config)
                        if strategies:
                            from alpha.intelligence.signals.service import SignalService
                            from alpha.infrastructure.messaging.event_bus import EventBus
                            from alpha.infrastructure.logging.audit import AuditLogger
                            signal_svc = SignalService(
                                strategies=strategies,
                                event_bus=EventBus(),
                                audit_logger=AuditLogger(),
                                min_confidence=config.signals.effective_min_confidence(config.execution.mode),
                                dedup_cooldown_minutes=config.signals.dedup_cooldown_minutes,
                            )
                            signals = loop.run_until_complete(
                                signal_svc.evaluate(
                                    candles=candles,
                                    instrument=symbol,
                                    timeframe="5m",
                                )
                            )
                            if signals:
                                sig = signals[0]
                                signal_action = sig.action.value if hasattr(sig.action, "value") else str(sig.action)
                                signal_confidence = sig.confidence
                                confidence_adjustments = sig.metadata.get("confidence_adjustments", [])

                        if signal_action and indicators:
                            atr_val = indicators.get("ATR", 0)
                            sq = config.signal_quality
                            sl_val, target_val, target2_val = _compute_sl_target(
                                price, atr_val, signal_action,
                                sl_multiplier=sq.sl_atr_multiplier,
                                target_rr_ratio=sq.target_rr_ratio,
                            )
                    else:
                        error = "Market data not available"
                finally:
                    loop.close()
            except Exception:
                error = "Market data not available"
        else:
            error = "Market data not available"

        msg = format_market_update(
            symbol=symbol,
            market_status=market_status,
            price=price,
            signal_action=signal_action,
            signal_confidence=signal_confidence,
            indicators=indicators,
            error=error,
            mode=config.execution.mode,
            min_signal_confidence=config.signals.effective_min_confidence(config.execution.mode),
            sl=sl_val,
            target=target_val,
            target2=target2_val,
            confidence_adjustments=confidence_adjustments,
        )

        print(msg)
        print()

        notifier = getattr(ctx, "notifier", None)
        if notifier is not None and getattr(notifier, "enabled", False):
            if signal_action in ("BUY", "SELL"):
                try:
                    notifier.send_message(msg)
                    sent_any = True
                except Exception as e:
                    print(f"Telegram error: {e}", file=sys.stderr)

    if sent_any:
        logger_obj = getattr(ctx, "logger", None)
        if logger_obj:
            logger_obj.info("Market update sent via paper command")
    else:
        tg = config.notifications.telegram
        notifier_obj = getattr(ctx, "notifier", None)
        if tg.bot_token and tg.chat_id and notifier_obj is not None and not notifier_obj.enabled:
            print("Telegram notifier is configured but not enabled.", file=sys.stderr)
            print("  Set notifications.telegram.enabled = true in config.", file=sys.stderr)

    return 0


def _cmd_health(args: argparse.Namespace, config: Any) -> int:
    from alpha.infrastructure.messaging.event_bus import EventBus
    from alpha.monitoring.models import HealthStatus
    from alpha.monitoring.service import MonitoringService
    from alpha.notifications.telegram import TelegramNotifier

    bus = EventBus()
    notifier = TelegramNotifier(config.notifications.telegram)
    service = MonitoringService(
        event_bus=bus,
        notifier=notifier,
        config=config.notifications,
        app_config=config,
    )
    import asyncio
    report = asyncio.run(service.collect_health_report())

    print(f"System Health: {report.overall_status.value}")
    print(f"  Total components: {report.total_components}")
    print(f"  OK: {report.total_components - report.warning_count - report.critical_count}")
    print(f"  WARNING: {report.warning_count}")
    print(f"  CRITICAL: {report.critical_count}")
    print()

    for c in report.components:
        status_char = "\u2713" if c.status == HealthStatus.OK else "\u2717" if c.status in (HealthStatus.CRITICAL, HealthStatus.DOWN) else "!"
        print(f"  [{status_char}] {c.component_name}: {c.status.value} ({c.response_time_ms:.1f}ms)")
        if c.message:
            print(f"       {c.message}")

    return 0 if report.overall_status in (HealthStatus.OK, HealthStatus.WARNING) else 1


def _cmd_report(args: argparse.Namespace) -> int:
    result_path = Path(args.path)
    if not result_path.exists():
        print(f"Backtest result file not found: {args.path}", file=sys.stderr)
        return 1
    output = generate_cli_report(str(result_path), args.output)
    print(output)
    return 0


def _cmd_perf_report(args: argparse.Namespace) -> int:
    """Generate performance analytics from recorded trades."""
    import datetime as _dt
    from alpha.analytics.engine import PerformanceEngine
    from alpha.analytics.storage import TradeStorage

    storage = TradeStorage()
    now = _dt.datetime.utcnow()

    # Date filters
    start = None
    if args.period == "today":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    elif args.period == "week":
        start = now - _dt.timedelta(days=7)
    elif args.period == "month":
        start = now - _dt.timedelta(days=30)

    trades = storage.list_trades(start=start, strategy=args.strategy)
    if not trades:
        print("No trade records found for the specified period.")
        return 0

    engine = PerformanceEngine()
    report = engine.compute(trades)

    if args.export:
        from alpha.analytics.exporters import export_csv, export_excel, export_json, export_markdown
        export_map = {
            "csv": export_csv,
            "xlsx": export_excel,
            "json": export_json,
            "markdown": export_markdown,
        }
        ext_map = {"csv": ".csv", "xlsx": ".xlsx", "json": ".json", "markdown": ".md"}
        out_path = args.output or f"reports/performance{ext_map[args.export]}"
        func = export_map[args.export]
        saved = func(report, out_path)
        print(f"Report exported to {saved}")
        return 0

    # Terminal summary
    cs = report.confidence_stats
    print("=" * 55)
    print("  PROJECT ALPHA — Performance Report")
    print("=" * 55)
    print(f"  Period: {args.period.upper()}")
    if report.period_start and report.period_end:
        print(f"  Range: {report.period_start.strftime('%Y-%m-%d')} → {report.period_end.strftime('%Y-%m-%d')}")
    print(f"  Trades: {report.executed_trades}  |  Wins: {report.wins}  |  Losses: {report.losses}")
    print("-" * 55)
    print(f"  Win Rate:       {report.win_rate}%")
    print(f"  Total P&L:      {report.total_pnl:,.2f}")
    print(f"  Profit Factor:  {report.profit_factor}")
    print(f"  Expectancy:     {report.expectancy:,.2f}")
    print(f"  Avg R/R:        {report.avg_risk_reward}")
    print(f"  Max Drawdown:   {report.max_drawdown:,.2f} ({report.max_drawdown_pct}%)")
    print(f"  Sharpe Ratio:   {report.sharpe_ratio}")
    print("-" * 55)
    print(f"  Avg Confidence:  {cs.average}%")
    print(f"  Median:          {cs.median}%")
    if report.grade_distribution:
        print("  Grades:", end=" ")
        for g in report.grade_distribution:
            if g.count > 0:
                print(f"{g.label}({g.count})", end="  ")
        print()
    if report.strategy_performance:
        print("  Strategies:")
        for s in report.strategy_performance:
            print(f"    {s.strategy_id}: {s.trades} trades, {s.win_rate}% win, PF {s.profit_factor}, P&L {s.total_pnl:,.2f}")
    print("=" * 55)
    return 0


def _cmd_journal(args: argparse.Namespace, config: Any) -> int:
    """Generate an evidence & trade intelligence journal report."""
    import datetime as _dt

    from alpha.evidence.engine import render_markdown
    from alpha.evidence.journal import EvidenceJournal
    from alpha.evidence.storage import EvidenceStore

    store = EvidenceStore(config.evidence.journal_dir)
    journal = EvidenceJournal(store=store, config=config.evidence)

    now = _dt.datetime.utcnow()
    start = None
    if args.period == "today":
        start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    elif args.period == "week":
        start = now - _dt.timedelta(days=7)
    elif args.period == "month":
        start = now - _dt.timedelta(days=30)

    records = journal.query(
        start=start,
        strategy=args.strategy,
        symbol=args.symbol,
        rejected=args.rejected,
    )
    report = journal.build_report(records)

    if args.export == "json":
        content = report.model_dump_json(indent=2)
    else:
        content = render_markdown(report)

    if args.output:
        out_path = Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(content, encoding="utf-8")
        print(f"Journal report saved to {out_path}")
    else:
        print(content)

    if report.signals_created == 0:
        print("No evidence journal records found for the specified filters.")
    return 0


def _cmd_ml_train(args: argparse.Namespace, config: Any) -> int:
    """Train an ML model on live market data."""
    from alpha.common.utils import utc_now
    from alpha.intelligence.features.pipeline import build_default_pipeline
    from alpha.intelligence.market_data.models import TimeFrame
    from alpha.intelligence.market_data.provider import HistoricalCandleRequest
    from alpha.intelligence.market_data.session import MarketSession
    from alpha.ml.models import DatasetConfig
    from alpha.ml.pipeline import quick_train

    import asyncio

    session = MarketSession()
    symbols = [args.symbol] if args.symbol else config.runtime.symbols
    if not symbols:
        print("No symbols configured. Use --symbol or set runtime.symbols in config.", file=sys.stderr)
        return 1

    symbol = symbols[0]
    print(f"Fetching {args.days}d of data for {symbol} ...")

    provider = None
    from alpha.cli.bootstrap import _init_market_data
    provider = _init_market_data(config)

    if provider is None:
        print("No market data provider available.", file=sys.stderr)
        return 1

    loop = asyncio.new_event_loop()
    asyncio.set_event_loop(loop)
    try:
        to_dt = utc_now()
        from_dt = to_dt - datetime.timedelta(days=args.days)
        request = HistoricalCandleRequest(
            instrument=symbol,
            interval=TimeFrame.D1,
            from_date=from_dt,
            to_date=to_dt,
        )
        candles = loop.run_until_complete(provider.get_historical_candles(request))
    finally:
        loop.close()

    if not candles:
        print(f"No candles returned for {symbol}.", file=sys.stderr)
        return 1

    print(f"Got {len(candles)} candles. Building features ...")

    pipeline, _ = build_default_pipeline(instrument=symbol, timeframe=TimeFrame.D1)
    feature_set = pipeline.run(candles, instrument=symbol)
    close_prices = [c.close for c in candles]

    # Exclude features that are NaN for every row (broken calculators or
    # timeframe-incompatible features). These carry no signal and would make
    # every training row invalid under drop_na_features.
    all_feature_names = feature_set.feature_names
    dropped_features = [
        n for n in all_feature_names
        if all(v.features.get(n) != v.features.get(n) for v in feature_set.vectors)
    ]
    clean_features = [n for n in all_feature_names if n not in dropped_features]

    print(f"Feature set: {len(feature_set)} vectors x {len(feature_set.feature_names)} features")
    print(f"Clean features: {len(clean_features)}/{len(feature_set.feature_names)}")
    if dropped_features:
        print(
            f"WARNING: {len(dropped_features)} features are all-NaN over the "
            f"training window and will be excluded: {', '.join(dropped_features)}",
            file=sys.stderr,
        )
    print(f"Training {args.model_type} (horizon={args.horizon}) ...")

    result = quick_train(
        feature_set,
        close_prices,
        model_type=args.model_type,
        horizon=args.horizon,
        instrument=symbol,
        timeframe=TimeFrame.D1.value,
        dataset_config=DatasetConfig(min_samples=1, feature_columns=clean_features),
    )

    if result.success:
        total_labels = sum(result.label_distribution.values())
        pct_str = ", ".join(
            f"{k}: {v} ({v / total_labels * 100:.1f}%)"
            for k, v in sorted(result.label_distribution.items())
        )
        majority_class = max(result.label_distribution, key=result.label_distribution.get)
        majority_pct = max(result.label_distribution.values()) / total_labels
        baseline_acc = majority_pct

        task = "classification" if "accuracy" in result.train_metrics else "regression"
        print()
        print(f"  Model ID:      {result.model_id}")
        print(f"  Type:          {result.model_type}")
        print(f"  Task:          {task}")
        print(f"  Train:         {result.n_train} samples")
        print(f"  Test:          {result.n_test} samples")
        print(f"  Label dist:    {pct_str}")
        print(f"  Majority ({majority_class}) baseline: {baseline_acc:.1%}")
        for key in ("accuracy", "f1", "precision", "recall", "mae", "rmse"):
            val = result.train_metrics.get(key)
            if val is not None:
                print(f"  Train {key}:    {val:.4f}")
            val = result.test_metrics.get(key)
            if val is not None:
                print(f"  Test  {key}:    {val:.4f}")
        if "accuracy" in result.test_metrics:
            delta = result.test_metrics["accuracy"] - baseline_acc
            sign = "+" if delta >= 0 else ""
            print(f"  Vs baseline:   {sign}{delta:.1%}")
        print(f"  Duration:      {result.elapsed_seconds:.2f}s")
    else:
        print(f"Training failed: {result.error_message}", file=sys.stderr)
        return 1

    return 0


def _cmd_runtime(args: argparse.Namespace, config: Any) -> int:
    """Start the production runtime runner.

    Parses CLI options, overrides config as needed, then starts the
    async runtime loop.
    """
    symbols: list[str] | None = None
    if args.symbols:
        symbols = [s.strip() for s in args.symbols.split(",")]

    interval = args.interval

    try:
        from alpha.runtime.runner import Runner

        async def _run() -> None:
            runner = Runner(
                config=config,
                symbols=symbols,
                interval_seconds=interval,
            )
            await runner.start()

        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            loop.run_until_complete(_run())
        except KeyboardInterrupt:
            pass
        finally:
            loop.close()

    except Exception as e:
        print(f"Runtime error: {e}", file=sys.stderr)
        if getattr(args, "verbose", False):
            import traceback
            traceback.print_exc()
        return 1

    return 0


def _cmd_telegram_test(args: argparse.Namespace, config: Any) -> int:
    from alpha.infrastructure.config.models import TelegramConfig
    from alpha.notifications.telegram import TelegramNotifier

    tg_config = config.notifications.telegram

    if not tg_config.bot_token or not tg_config.chat_id:
        print("Telegram is not configured.", file=sys.stderr)
        print("  Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID environment variables.", file=sys.stderr)
        return 1

    override = TelegramConfig(
        enabled=True,
        bot_token=tg_config.bot_token,
        chat_id=tg_config.chat_id,
    )
    notifier = TelegramNotifier(override)

    try:
        success = notifier.send_message("Project Alpha Telegram Test Successful")
        if success:
            print("Telegram test message sent successfully.")
            return 0
        print("Failed to send Telegram test message.", file=sys.stderr)
        return 1
    except Exception as e:
        print(f"Telegram error: {e}", file=sys.stderr)
        return 1


def _cmd_telegram_bot(config: Any) -> int:
    """Start the Telegram bot that listens for /start /stop commands."""
    import asyncio

    from alpha.notifications.telegram_bot import TelegramBot

    tg_config = config.notifications.telegram
    if not tg_config.bot_token or not tg_config.chat_id:
        print("Telegram is not configured.", file=sys.stderr)
        print("  Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID.", file=sys.stderr)
        return 1

    bot = TelegramBot(config)
    print("Starting Telegram bot... Send /start in Telegram to begin trading.")
    print("Press Ctrl+C to stop the bot.")

    try:
        asyncio.run(bot.run())
    except KeyboardInterrupt:
        print("\nBot stopped.")
    return 0


def _cmd_data(args: argparse.Namespace, config: Any) -> int:
    """Fetch or stream live market data through the configured provider."""
    from alpha.cli.bootstrap import _init_market_data

    provider = _init_market_data(config)
    if provider is None:
        print("No market data provider available.", file=sys.stderr)
        return 1

    if args.data_action == "quote":
        return _data_fetch_quote(provider, args)
    if args.data_action == "history":
        return _data_fetch_history(provider, args)
    if args.data_action == "stream":
        return _data_stream(provider, args)
    return 1


def _data_fetch_quote(provider: Any, args: argparse.Namespace) -> int:
    import asyncio

    async def _run() -> int:
        quote = await provider.get_latest_quote(args.symbol, args.exchange)
        if quote is None:
            print("No quote returned.", file=sys.stderr)
            return 1
        print(
            f"{args.symbol} @ {quote.mid_price:,.2f}  "
            f"bid={quote.bid_price:,.2f} ask={quote.ask_price:,.2f}  "
            f"{quote.timestamp.isoformat()}"
        )
        return 0

    return asyncio.run(_run())


def _data_fetch_history(provider: Any, args: argparse.Namespace) -> int:
    import asyncio

    from alpha.intelligence.market_data.models import TimeFrame
    from alpha.intelligence.market_data.provider import HistoricalCandleRequest

    async def _run() -> int:
        to_dt = datetime.datetime.now(datetime.timezone.utc)
        from_dt = to_dt - datetime.timedelta(days=args.days)
        request = HistoricalCandleRequest(
            instrument=args.symbol,
            interval=TimeFrame(args.interval),
            from_date=from_dt,
            to_date=to_dt,
        )
        candles = await provider.get_historical_candles(request)
        print(f"{len(candles)} candles for {args.symbol} ({args.interval})")
        rows = candles if not args.limit else candles[-args.limit:]
        for c in rows:
            print(
                f"{c.timestamp.isoformat()}  O={c.open:.2f} H={c.high:.2f} "
                f"L={c.low:.2f} C={c.close:.2f} V={c.volume}"
            )
        return 0

    return asyncio.run(_run())


def _data_stream(provider: Any, args: argparse.Namespace) -> int:
    import asyncio

    async def _run() -> int:
        count = 0
        try:
            async for tick in await provider.subscribe_ticks([args.symbol], args.exchange):
                print(
                    f"{tick.instrument}  {tick.price:,.2f}  "
                    f"qty={tick.quantity}  {tick.timestamp.isoformat()}"
                )
                count += 1
                if count >= args.count:
                    break
        except Exception as e:
            print(f"Tick stream failed: {e}", file=sys.stderr)
            return 1
        finally:
            try:
                await provider.unsubscribe_ticks([args.symbol], args.exchange)
            except Exception:
                pass
        return 0

    return asyncio.run(_run())


def _cmd_dashboard(args: argparse.Namespace) -> int:
    """Launch the Streamlit research dashboard."""
    import subprocess
    import sys

    dashboard_path = Path(__file__).resolve().parent.parent / "dashboard" / "app.py"
    if not dashboard_path.exists():
        print(f"Dashboard not found at {dashboard_path}", file=sys.stderr)
        return 1

    cmd = [
        sys.executable, "-m", "streamlit", "run",
        str(dashboard_path),
        "--server.port", str(args.port),
    ]
    print(f"Starting dashboard on http://localhost:{args.port} ...")
    try:
        proc = subprocess.run(cmd)
        return proc.returncode
    except KeyboardInterrupt:
        return 0
    except Exception as e:
        print(f"Failed to start dashboard: {e}", file=sys.stderr)
        return 1


def _cmd_validate(args: argparse.Namespace, config: Any) -> int:
    """Run historical validation pipeline."""
    from alpha.validation.data_cache import NiftyDataCache
    from alpha.validation.report_generator import generate_report
    from alpha.validation.validation import ValidationPipeline

    # Parse year ranges
    periods: list[tuple[str, str]] = []
    if args.years:
        for chunk in args.years.split():
            parts = chunk.split("-")
            if len(parts) == 2:
                periods.append((f"{parts[0]}-01-01", f"{parts[1]}-12-31"))
    if not periods:
        periods = [
            ("2018-01-01", "2022-12-31"),
            ("2023-01-01", "2026-12-31"),
        ]

    threshold_levels = args.threshold if args.threshold else [75.0, 80.0, 85.0, 90.0, 95.0]

    print(f"Loading historical data for {args.symbol}...")
    cache = NiftyDataCache(symbol=args.symbol)
    start = datetime.date.fromisoformat(periods[0][0])
    end = datetime.date.fromisoformat(periods[-1][1])
    candles = cache.load(start_date=start, end_date=end, force_refresh=args.refresh_data)
    print(f"Loaded {len(candles)} candles ({candles[0].timestamp.date()} to {candles[-1].timestamp.date()})")

    print("Running validation pipeline...")
    pipeline = ValidationPipeline(alpha_config=config, symbol=args.symbol)

    report = asyncio.run(pipeline.run(
        candles=candles,
        periods=periods,
        threshold_levels=threshold_levels,
    ))

    fmt = args.export or "markdown"
    content = generate_report(report, fmt=fmt)

    if args.output:
        from pathlib import Path as _Path
        out_path = _Path(args.output)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(content, encoding="utf-8")
        print(f"Report saved to {out_path}")
    else:
        print("\n" + content)

    print(f"\nRecommended threshold: {report.recommended_threshold:.0f}%")
    print(f"Reason: {report.recommended_reason}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
