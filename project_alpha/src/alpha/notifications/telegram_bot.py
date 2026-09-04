"""Telegram bot that listens for commands and controls the trading runtime.

Commands:
    /start     - Welcome message with available commands
    /stop      - Stop the trading runtime
    /status    - Bot status (running, mode, last scan, symbols, telegram)
    /next      - Latest market analysis for all symbols
    /watchlist - Current watchlist with latest status
    /help      - Show all available commands
    /report    - Performance report (30d)
"""

from __future__ import annotations

import asyncio
import datetime as _dt
import json
import logging
import urllib.parse
import urllib.request
from typing import Any

from alpha._version import __version__
from alpha.common.utils import utc_now
from alpha.infrastructure.config.models import AlphaConfig
from alpha.intelligence.market_data.exceptions import ProviderConnectionError
from alpha.intelligence.market_data.session import MarketSession
from alpha.runtime.market_data_gate import MarketDataGate

logger = logging.getLogger(__name__)

_API_BASE = "https://api.telegram.org/bot{token}"
_POLL_TIMEOUT = 30

# 15-minute NIFTY signal-quality monitor: 09:30/09:45/.../15:30 IST (25 slots)
# during NSE regular hours.  The first slot never fires before market open.
_MONITOR_FIRST_SLOT = _dt.time(9, 30)
_MONITOR_LAST_SLOT = _dt.time(15, 30)
_MONITOR_INTERVAL = _dt.timedelta(minutes=15)


def _next_monitor_slot(
    now: _dt.datetime,
    session: MarketSession | None = None,
) -> _dt.datetime | None:
    """Return the next 15-minute monitor slot (aware UTC), or None.

    Slots fall on the :00/:15/:30/:45 IST boundaries inside 09:30–15:30 (inclusive).
    ``now`` is treated as UTC unless it carries timezone info.  Never returns a
    slot before the trading day's 09:30 IST open, never fires after 15:30 IST,
    and skips weekends/holidays via ``MarketSession``.  This makes the loop
    restart-safe: a bot restarted at 10:31 computes 11:00 next, so missed slots
    are never replayed and an already-fired slot is never re-sent.
    """
    session = session or MarketSession()
    now_ist = MarketSession._to_ist(now)

    start = now_ist.replace(second=0, microsecond=0)
    snapped_minute = (now_ist.minute // 15) * 15
    candidate = start.replace(minute=snapped_minute)
    if candidate < now_ist:
        candidate += _MONITOR_INTERVAL
    if candidate < _dt.datetime.combine(candidate.date(), _MONITOR_FIRST_SLOT, candidate.tzinfo):
        candidate = _dt.datetime.combine(
            candidate.date(), _MONITOR_FIRST_SLOT, candidate.tzinfo
        )
    elif candidate.time() > _MONITOR_LAST_SLOT:
        candidate = _dt.datetime.combine(
            candidate.date() + _dt.timedelta(days=1),
            _MONITOR_FIRST_SLOT,
            candidate.tzinfo,
        )

    for _ in range(735):
        if session.is_trading_day(candidate.date()):
            return candidate.astimezone(_dt.timezone.utc)
        candidate = _dt.datetime.combine(
            candidate.date() + _dt.timedelta(days=1),
            _MONITOR_FIRST_SLOT,
            candidate.tzinfo,
        )
    return None


def _monitor_in_window(
    now: _dt.datetime,
    session: MarketSession | None = None,
) -> bool:
    """True when *now* falls inside the 09:15–15:30 IST monitor window
    (inclusive end) on a trading day."""
    session = session or MarketSession()
    now_ist = MarketSession._to_ist(now)
    return (
        session.is_trading_day(now_ist.date())
        and session.REGULAR_START <= now_ist.time() <= session.REGULAR_END
    )


def _monitor_unavailable_message(symbol: str, reason: str) -> str:
    """Fail-closed message when fresh market data is unavailable."""
    display = symbol.replace("NIFTY", "Nifty").replace("BANKNIFTY", "BankNifty")
    return (
        f"\u26a0\ufe0f {display} \u2014 MARKET DATA UNAVAILABLE\n"
        f"{reason}\n"
        "Decision: NO TRADE"
    )


def _format_signal_quality_message(
    symbol: str,
    price: float,
    signal_action: str | None,
    signal_confidence: float | None,
    indicators: dict[str, Any],
    mode: str,
    min_signal_confidence: float,
    sl: float | None,
    target: float | None,
    reason: str = "",
) -> str:
    """Build the 15-minute NIFTY signal-quality message (paper decision)."""
    from alpha.runtime.runner import _htf_label, _volume_label

    display = symbol.replace("NIFTY", "Nifty").replace("BANKNIFTY", "BankNifty")
    mode_label = "Paper" if mode in ("paper", "development") else "Live"

    confidence_pct = 0
    if signal_confidence is not None:
        confidence_pct = (
            round(signal_confidence * 100)
            if signal_confidence <= 1.0
            else round(signal_confidence)
        )

    if signal_action:
        signal_label = "BUY" if signal_action in ("BUY", "buy", "BULLISH") else "SELL"
        decision = (
            "NO TRADE"
            if confidence_pct < min_signal_confidence
            else "TRADE"
        )
    else:
        signal_label = "NO SIGNAL"
        decision = "NO TRADE"

    adx_val = indicators.get("ADX")
    adx_str = f"{adx_val:.1f}" if adx_val is not None else "--"
    vol_short = _volume_label(indicators.get("Vol_Ratio"))[0]
    htf_label = _htf_label(indicators)

    lines = [
        f"\U0001f6a8 {display} Signal Quality",
        "",
    ]
    if signal_action:
        lines.append(f"Signal: {signal_label} @ {price:,.2f}")
    else:
        lines.append(f"Signal: {signal_label}")
    lines.append("")
    lines.extend([
        f"Confidence: {confidence_pct}% (Min {min_signal_confidence:.0f}%)",
        f"Decision: {decision} ({mode_label})",
        "",
    ])
    if signal_action:
        lines.append(f"SL: {sl:,.2f}" if sl is not None else "SL: --")
        lines.append(f"Target: {target:,.2f}" if target is not None else "Target: --")
        lines.append("")
    lines.extend([
        f"ADX: {adx_str} | Vol: {vol_short} | 1H: {htf_label}",
        "",
    ])
    if reason:
        lines.append(f"Reason: {reason}")
    return "\n".join(lines)


def _next_freshness_status(
    candles: list[Any],
    config: AlphaConfig,
    *,
    now: _dt.datetime | None = None,
    session: MarketSession | None = None,
) -> tuple[str | None, str]:
    """Fail-closed freshness/session gate for the /next data path (P0-13).

    Returns ``(block_reason, market_status)``.  ``block_reason`` is ``None``
    only when the market is currently open AND the latest candle passes the
    configured candle-freshness policy (``candle_freshness_seconds``).

    Reuses ``MarketDataGate`` for candle validation and ``MarketSession`` for
    market-state validation, so /next applies the same freshness policy and
    fail-closed behaviour as the autonomous runner.
    """
    session = session or MarketSession()
    now = now or utc_now()

    try:
        market_open = session.is_market_open(now)
        pre_market = session.is_pre_market(now)
        post_market = session.is_post_market(now)
    except Exception:
        return "unknown market session state; cannot establish safety", "UNKNOWN"

    if market_open:
        status = "OPEN"
    elif pre_market:
        status = "PRE-MARKET"
    elif post_market:
        status = "POST-MARKET"
    else:
        status = "CLOSED"

    if not market_open:
        return f"Market {status.lower()} / latest market data is stale", status

    result = MarketDataGate(config).evaluate(candles, now=now)
    if result.blocked:
        return result.reason, status
    return None, status


def _next_blocked_message(
    symbol: str,
    reason: str,
    status: str,
    *,
    last_candle_time: _dt.datetime | None = None,
    now: _dt.datetime | None = None,
    session: MarketSession | None = None,
) -> str:
    """Build a fail-closed NO TRADE /next message for stale or closed markets."""
    display_name = symbol.replace("NIFTY", "Nifty").replace("BANKNIFTY", "BankNifty")
    lines = [
        f"\U0001f4ca {display_name} Market Update",
        f"Market: {status}",
        "",
        "Decision: NO TRADE",
        "",
        f"Reason: {reason}",
    ]
    if last_candle_time is not None:
        ist = last_candle_time + _dt.timedelta(hours=5, minutes=30)
        lines.append(f"Last valid candle: {ist:%H:%M} IST")
    if status != "OPEN":
        session = session or MarketSession()
        next_open = session.next_market_open(now or utc_now())
        if next_open is not None:
            ist = next_open + _dt.timedelta(hours=5, minutes=30)
            lines.append(f"Next session: {ist:%Y-%m-%d %H:%M} IST")
    return "\n".join(lines)


class TelegramBot:
    """Long-polling Telegram bot that controls the trading runtime.

    The bot reuses the shared ``BootstrapContext`` created by
    ``initialize_application`` so the component graph is only built once.
    """

    def __init__(self, config: AlphaConfig, ctx: Any = None) -> None:
        self._config = config
        self._tg = config.notifications.telegram
        self._token = self._tg.bot_token
        self._chat_id = self._tg.chat_id
        self._running = False
        self._monitor_task: asyncio.Task[None] | None = None
        self._offset = 0
        self._last_scan_time: Any = None
        self._start_time: Any = None
        self._last_signals: dict[str, dict[str, Any]] = {}
        if ctx is None:
            from alpha.cli.bootstrap import initialize_application

            ctx = initialize_application(config)
        self._ctx: Any = ctx

    @property
    def is_running(self) -> bool:
        return self._running

    def _api(self, method: str) -> str:
        return _API_BASE.format(token=self._token) + f"/{method}"

    def _call(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = self._api(method)
        if params:
            data = urllib.parse.urlencode(params).encode()
            req = urllib.request.Request(url, data=data, method="POST")
            req.add_header("Content-Type", "application/x-www-form-urlencoded")
        else:
            req = urllib.request.Request(url)

        with urllib.request.urlopen(req, timeout=_POLL_TIMEOUT + 5) as resp:
            return json.loads(resp.read().decode())  # type: ignore[no-any-return]

    def _send(self, text: str) -> bool:
        try:
            result = self._call("sendMessage", {
                "chat_id": self._chat_id,
                "text": text,
                "disable_web_page_preview": True,
            })
            return result.get("ok", False)
        except Exception:
            logger.exception("Failed to send Telegram message")
            return False

    def _get_updates(self) -> list[dict[str, Any]]:
        try:
            result = self._call("getUpdates", {
                "offset": self._offset,
                "timeout": _POLL_TIMEOUT,
            })
            if result.get("ok"):
                return result.get("result", [])  # type: ignore[no-any-return]
        except Exception:
            logger.exception("getUpdates failed")
        return []

    async def _handle_start(self) -> None:
        if self._running:
            self._send("Project Alpha is already running.")
            return

        self._running = True
        self._send(
            f"\U0001f916 Project Alpha v{__version__}\n"
            "\n"
            "Trading started.\n"
            "\n"
            "Use /help to see all commands."
        )

        monitor = self._monitor_task
        if monitor is None or monitor.done():
            self._monitor_task = asyncio.create_task(self._run_signal_monitor())

    async def _handle_stop(self) -> None:
        if not self._running:
            self._send("Bot is not running.")
            return

        self._running = False
        if self._monitor_task and not self._monitor_task.done():
            self._monitor_task.cancel()
            try:
                await self._monitor_task
            except asyncio.CancelledError:
                pass
        self._monitor_task = None
        self._send("Bot stopped.")

    def _handle_status(self) -> None:
        self._send(self._format_status())

    def _format_status(self) -> str:
        """Build the premium /status message."""
        from alpha.intelligence.market_data.session import MarketSession

        sep = "\u2501" * 20
        running = self._running

        # Runtime
        runtime_emoji = "\U0001f7e2" if running else "\U0001f534"
        runtime_status = "Running" if running else "Stopped"

        # Broker
        mode = self._config.execution.mode
        live_ok = mode == "live" and self._config.angel_one.enable_live_trading
        if live_ok:
            broker_line = "Angel One: Connected"
        elif mode == "paper":
            broker_line = "Angel One: Paper Mode"
        else:
            broker_line = "Angel One: Not Connected"

        # Telegram
        tg_ok = self._tg.enabled and bool(self._tg.bot_token) and bool(self._tg.chat_id)
        tg_line = "Connected" if tg_ok else "Disabled"

        # Market
        session = MarketSession()
        market_open = session.is_market_open()
        market_status = "Open" if market_open else "Closed"
        exchange = self._config.angel_one.exchange or "NSE"

        # Watchlist
        symbols = self._config.runtime.symbols
        watch_list = "\n".join(symbols) if symbols else "(none)"

        # Trading Mode
        mode_label = "Live Trading" if mode == "live" else "Paper Trading"

        # Last scan / next scan
        if self._last_scan_time:
            ist = self._last_scan_time + _dt.timedelta(hours=5, minutes=30)
            last_scan = ist.strftime("%Y-%m-%d %H:%M:%S IST")
            interval = self._config.runtime.interval_seconds
            next_scan = self._last_scan_time + _dt.timedelta(seconds=interval)
            next_ist = next_scan + _dt.timedelta(hours=5, minutes=30)
            remaining = (next_scan - _dt.datetime.utcnow()).total_seconds()
            if remaining > 0:
                minutes, seconds = divmod(int(remaining), 60)
                next_scan_str = f"in {minutes}m {seconds:02d}s ({next_ist.strftime('%H:%M:%S')})"
            else:
                next_scan_str = next_ist.strftime("%Y-%m-%d %H:%M:%S IST")
        else:
            last_scan = "Never"
            next_scan_str = "Run /next to scan"

        cpu, memory = self._system_health()
        uptime = self._format_uptime()

        lines = [
            f"\U0001f916 Project Alpha v{__version__}",
            "",
            sep,
            "",
            f"{runtime_emoji} Runtime",
            f"Status: {runtime_status}",
            "",
            "\U0001f4e1 Broker",
            broker_line,
            "",
            "\U0001f4ac Telegram",
            f"Status: {tg_line}",
            "",
            "\U0001f4c8 Market",
            f"Status: {market_status}",
            f"Exchange: {exchange}",
            "",
            "\U0001f4ca Watchlist",
            watch_list,
            "",
            "\U0001f3af Trading Mode",
            mode_label,
            "",
            "\U0001f4cc Last Scan",
            last_scan,
            "",
            "\u23f1 Next Scan",
            next_scan_str,
            "",
            sep,
            "",
            "System Health",
            f"CPU Usage: {cpu}",
            f"Memory Usage: {memory}",
            f"Uptime: {uptime}",
            "",
            sep,
            "",
            "Project Alpha is running normally."
            if running
            else "Project Alpha is idle. Send /start to begin.",
        ]
        return "\n".join(lines)

    def _system_health(self) -> tuple[str, str]:
        """Return (cpu, memory) usage strings, or 'Not Available' when unavailable."""
        try:
            import psutil

            cpu = f"{psutil.cpu_percent(interval=0.1):.1f}%"
            memory = f"{psutil.virtual_memory().percent:.1f}%"
            return cpu, memory
        except Exception:
            return "Not Available", "Not Available"

    def _format_uptime(self) -> str:
        """Return a human-readable uptime string for the polling loop."""
        if not self._start_time:
            return "--"

        delta = _dt.datetime.utcnow() - self._start_time
        total = int(delta.total_seconds())
        hours, remainder = divmod(total, 3600)
        minutes, seconds = divmod(remainder, 60)
        if hours:
            return f"{hours}h {minutes}m {seconds}s"
        return f"{minutes}m {seconds}s"

    async def _handle_report(self) -> None:
        """Generate and send a performance report."""
        import datetime as _dt

        from alpha.analytics.engine import PerformanceEngine
        from alpha.analytics.storage import TradeStorage

        storage = TradeStorage()
        now = _dt.datetime.utcnow()
        start = now - _dt.timedelta(days=30)
        trades = storage.list_trades(start=start)

        if not trades:
            self._send("No trade records found. Start trading to generate data.")
            return

        engine = PerformanceEngine()
        report = engine.compute(trades)
        cs = report.confidence_stats

        lines = [
            "\U0001f4ca Performance Report (30d)",
            "",
            f"Trades: {report.executed_trades} | Win Rate: {report.win_rate}%",
            f"Total P&L: {report.total_pnl:,.2f} | PF: {report.profit_factor}",
            f"Avg Confidence: {cs.average}% | Sharpe: {report.sharpe_ratio}",
        ]

        if report.grade_distribution:
            grade_parts = [
                f"{g.label}({g.count})"
                for g in report.grade_distribution
                if g.count > 0
            ]
            if grade_parts:
                lines.append(f"Grades: {' | '.join(grade_parts)}")

        if report.strategy_performance:
            lines.append("")
            for s in report.strategy_performance:
                lines.append(
                    f"{s.strategy_id}: {s.trades} trades, "
                    f"{s.win_rate}% win, P&L {s.total_pnl:,.2f}"
                )

        self._send("\n".join(lines))

    async def _handle_next(self) -> None:
        """Run one cycle for all symbols and always send market snapshot."""
        import datetime as _dt

        from alpha.intelligence.signals.service import SignalService
        from alpha.runtime.runner import _create_strategies

        ctx = self._ctx

        strategies = _create_strategies(self._config)
        if strategies:
            ctx.signal_service = SignalService(
                strategies=strategies,
                event_bus=ctx.event_bus,
                audit_logger=ctx.audit_logger,
                min_confidence=self._config.signals.effective_min_confidence(
                    self._config.execution.mode
                ),
                dedup_cooldown_minutes=self._config.signals.dedup_cooldown_minutes,
            )

        now = _dt.datetime.utcnow()
        self._last_scan_time = now

        for symbol in self._config.runtime.symbols:
            try:
                msg = await self._build_market_message(symbol, ctx)
                self._send(msg)
            except Exception as e:
                self._send(f"Error for {symbol}: {e}")

    async def _handle_watchlist(self) -> None:
        """Return only tracked symbols with signals, confidence, and scores."""
        lines = [
            "\U0001f4d1 Watchlist",
            "",
        ]

        if not self._last_signals:
            lines.append("No data yet. Use /next to scan.")
        else:
            for symbol, info in self._last_signals.items():
                signal = info.get("signal")
                confidence = info.get("confidence")
                market_score = info.get("market_score", 0)

                signal_str = signal if signal else "NO SIGNAL"
                conf_str = f"{confidence}%" if confidence else "0%"

                lines.append(symbol)
                lines.append(
                    f"  Signal: {signal_str} | Confidence: {conf_str} | Score: {market_score}%"
                )
                lines.append("")

        self._send("\n".join(lines))

    async def _build_market_message(self, symbol: str, ctx: Any) -> str:
        """Build a market snapshot message for a symbol (always sent)."""
        from alpha.common.utils import utc_now
        from alpha.intelligence.market_data.models import TimeFrame
        from alpha.intelligence.market_data.provider import HistoricalCandleRequest
        from alpha.runtime.runner import (
            _compute_market_snapshot,
            _compute_sl_target,
            format_market_update,
        )

        provider = ctx.market_data_provider
        if provider is None:
            return f"Market data not available for {symbol}"

        to_dt = utc_now()
        from_dt = to_dt - __import__("datetime").timedelta(days=7)

        request = HistoricalCandleRequest(
            instrument=symbol,
            interval=TimeFrame.M5,
            from_date=from_dt,
            to_date=to_dt,
        )
        try:
            candles = await provider.get_historical_candles(request)
        except ProviderConnectionError as exc:
            logger.error("Market data unavailable for /next: %s (%s)", str(exc), symbol)
            return (
                f"\u26a0\ufe0f {symbol} \u2014 MARKET DATA UNAVAILABLE\n"
                f"Live candle fetch failed: {exc}\n"
                "Decision: NO TRADE"
            )
        if not candles:
            return f"Market data not available for {symbol}"

        # P0-13: fail closed on stale / previous-session / invalid market data.
        block_reason, market_status = _next_freshness_status(candles, self._config)
        if block_reason is not None:
            last_ts = candles[-1].timestamp if candles else None
            return _next_blocked_message(
                symbol, block_reason, market_status, last_candle_time=last_ts
            )

        price = candles[-1].close
        indicators = _compute_market_snapshot(candles, self._config)

        # Generate signals
        signal_action = None
        signal_confidence = None
        confidence_adjustments: list[str] = []
        if ctx.signal_service:
            signals = await ctx.signal_service.evaluate(
                candles=candles,
                instrument=symbol,
                timeframe="5m",
            )
            if signals:
                sig = signals[0]
                signal_action = (
                    sig.action.value if hasattr(sig.action, "value") else str(sig.action)
                )
                signal_confidence = sig.confidence
                confidence_adjustments = sig.metadata.get("confidence_adjustments", [])

        # Compute SL/Target
        sl_val, target_val, target2_val = None, None, None
        atr_val = indicators.get("ATR", 0)
        if atr_val and signal_action:
            sq = self._config.signal_quality
            sl_val, target_val, target2_val = _compute_sl_target(
                price, atr_val, signal_action,
                sl_multiplier=sq.sl_atr_multiplier,
                target_rr_ratio=sq.target_rr_ratio,
            )

        # Store for /watchlist
        conf_pct = None
        if signal_confidence is not None:
            conf_pct = (
                round(signal_confidence * 100)
                if signal_confidence <= 1.0
                else round(signal_confidence)
            )
        self._last_signals[symbol] = {
            "price": price,
            "signal": signal_action,
            "confidence": conf_pct,
            "market_score": indicators.get("Market_Score", 0),
        }

        msg = format_market_update(
            symbol=symbol,
            market_status=market_status,
            price=price,
            signal_action=signal_action,
            signal_confidence=signal_confidence,
            indicators=indicators,
            mode=self._config.execution.mode,
            min_signal_confidence=self._config.signals.effective_min_confidence(
                self._config.execution.mode
            ),
            sl=sl_val,
            target=target_val,
            target2=target2_val,
            confidence_adjustments=confidence_adjustments,
        )
        return msg

    async def _build_signal_quality_message(self, symbol: str, ctx: Any) -> str:
        """Build the 15-minute NIFTY signal-quality message (paper decision)."""
        from alpha.common.utils import utc_now
        from alpha.intelligence.market_data.models import TimeFrame
        from alpha.intelligence.market_data.provider import HistoricalCandleRequest
        from alpha.runtime.runner import (
            _build_reason_bullets,
            _compute_market_snapshot,
            _compute_sl_target,
            _is_trend_confirmed,
        )

        provider = ctx.market_data_provider
        if provider is None:
            return _monitor_unavailable_message(
                symbol, "Market data provider unavailable."
            )

        to_dt = utc_now()
        from_dt = to_dt - _dt.timedelta(days=7)
        request = HistoricalCandleRequest(
            instrument=symbol,
            interval=TimeFrame.M5,
            from_date=from_dt,
            to_date=to_dt,
        )
        try:
            candles = await provider.get_historical_candles(request)
        except ProviderConnectionError as exc:
            logger.error("Market data unavailable for %s: %s", symbol, exc)
            return _monitor_unavailable_message(
                symbol, f"Live candle fetch failed: {exc}"
            )
        if not candles:
            return _monitor_unavailable_message(symbol, "No candle data available.")

        # Fail closed on stale / previous-session data (same policy as /next).
        gate = MarketDataGate(self._config)
        gate_result = gate.evaluate(candles)
        if gate_result.blocked:
            return _monitor_unavailable_message(
                symbol, gate_result.reason.capitalize() + "."
            )

        last = candles[-1]

        min_conf = self._config.signals.effective_min_confidence(
            self._config.execution.mode
        )

        indicators = _compute_market_snapshot(candles, self._config)
        price = last.close

        signal_action = None
        signal_confidence = None
        if ctx.signal_service:
            signals = await ctx.signal_service.evaluate(
                candles=candles,
                instrument=symbol,
                timeframe="5m",
            )
            if signals:
                sig = signals[0]
                signal_action = (
                    sig.action.value if hasattr(sig.action, "value") else str(sig.action)
                )
                signal_confidence = sig.confidence

        sl_val = target_val = None
        atr_val = indicators.get("ATR", 0)
        if atr_val and signal_action:
            sq = self._config.signal_quality
            sl_val, target_val, _ = _compute_sl_target(
                price,
                atr_val,
                signal_action,
                sl_multiplier=sq.sl_atr_multiplier,
                target_rr_ratio=sq.target_rr_ratio,
            )

        reason = ""
        if signal_action:
            if (signal_confidence is not None) and (
                (signal_confidence * 100 if signal_confidence <= 1.0 else signal_confidence)
                < min_conf
            ):
                reason = (
                    f"Confidence below {min_conf:.0f}% PAPER threshold."
                )
            elif not _is_trend_confirmed(signal_action, indicators):
                reason = "Trend not confirmed."
            else:
                reason = ", ".join(_build_reason_bullets(signal_action, indicators))
        else:
            reason = "No triggering signal from enabled strategies."

        return _format_signal_quality_message(
            symbol=symbol,
            price=price,
            signal_action=signal_action,
            signal_confidence=signal_confidence,
            indicators=indicators,
            mode=self._config.execution.mode,
            min_signal_confidence=min_conf,
            sl=sl_val,
            target=target_val,
            reason=reason,
        )

    async def _run_signal_monitor(self) -> None:
        """Send one NIFTY signal-quality message every 15 minutes during
        NSE regular hours (09:30–15:30 IST), piggybacked on this bot's own
        event loop — no second bot or polling process."""
        session = MarketSession()
        last_sent_slot: str | None = None
        while self._running:
            try:
                next_slot_utc = _next_monitor_slot(utc_now(), session)
            except (TypeError, ValueError, OverflowError):
                logger.exception("Monitor slot computation failed")
                await asyncio.sleep(30)
                continue
            if next_slot_utc is None:
                await asyncio.sleep(60)
                continue

            delay = (next_slot_utc - utc_now()).total_seconds()
            if delay > 0:
                try:
                    await asyncio.sleep(delay)
                except asyncio.CancelledError:
                    return

            # Double-check the window: never fire outside 09:15–15:30 IST.
            now = utc_now()
            if not _monitor_in_window(now, session):
                continue

            slot_key = next_slot_utc.strftime("%Y-%m-%d %H:%M")
            if last_sent_slot == slot_key:
                continue  # already sent this slot in-process

            try:
                msg = await self._build_signal_quality_message("NIFTY", self._ctx)
            except Exception:
                logger.exception("Signal-quality message build failed")
                msg = _monitor_unavailable_message(
                    "NIFTY", "Signal evaluation failed."
                )

            if msg and self._running:
                self._send(msg)
                last_sent_slot = slot_key

    def _format_help(self) -> str:
        """Build the premium /help message."""
        return (
            f"\U0001f916 Project Alpha Commands\n"
            "\n"
            "\n"
            "/start       \u25b6 Start trading\n"
            "/next        \u25b6 Latest market analysis\n"
            "/status      \u25b6 System status\n"
            "/watchlist   \u25b6 Watchlist overview\n"
            "/report      \u25b6 Performance report\n"
            "/help        \u25b6 Show this help\n"
            "\n"
            "\n"
            f"Version: {__version__}"
        )

    async def run(self) -> None:
        """Start polling for Telegram commands.

        The blocking Telegram ``getUpdates`` long-poll is offloaded to a
        worker thread (``asyncio.to_thread``) so the event loop stays free.
        This lets the 15-minute signal-monitor task (``_monitor_task``) run on
        the same loop and fire on its :00/:15/:30/:45 IST slots instead of being
        starved by the synchronous HTTP poll.
        """
        if not self._token or not self._chat_id:
            print("Telegram not configured. Set TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID.")
            return

        self._start_time = _dt.datetime.utcnow()
        self._send("Bot online. Send /start to begin trading.")
        logger.info("Telegram bot started, polling for commands")

        while True:
            # Non-blocking poll: run the blocking urllib getUpdates call in a
            # worker thread so the monitor task on this loop is never starved.
            updates = await asyncio.to_thread(self._get_updates)
            for update in updates:
                self._offset = update.get("update_id", 0) + 1
                message = update.get("message", {})
                text = message.get("text", "").strip().lower()
                chat_id = str(message.get("chat", {}).get("id", ""))

                # Only respond to configured chat
                if chat_id != self._chat_id:
                    continue

                await self._dispatch(text)

    async def _dispatch(self, text: str) -> None:
        """Route a command string to its handler.

        Kept as a separate method so the routing table is testable
        without polling the Telegram API.
        """
        command = text.strip().lower()
        if command == "/start":
            await self._handle_start()
        elif command == "/stop":
            await self._handle_stop()
        elif command == "/status":
            self._handle_status()
        elif command == "/next":
            await self._handle_next()
        elif command == "/watchlist":
            await self._handle_watchlist()
        elif command == "/help":
            self._send(self._format_help())
        elif command == "/report":
            await self._handle_report()
