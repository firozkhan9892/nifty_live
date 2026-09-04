from __future__ import annotations

import abc
import datetime
import math
from dataclasses import dataclass, field
from typing import Any

from alpha.common.events import SignalEvent
from alpha.infrastructure.config.models import RiskConfig
from alpha.portfolio.models import Portfolio, PositionStatus


@dataclass
class RiskVerdict:
    """Result of a single risk rule check."""

    rule_name: str
    approved: bool
    reason: str = ""
    approved_quantity: int | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def pass_(cls, rule_name: str) -> RiskVerdict:
        return cls(rule_name=rule_name, approved=True)

    @classmethod
    def fail(cls, rule_name: str, reason: str, approved_quantity: int | None = None) -> RiskVerdict:
        return cls(
            rule_name=rule_name,
            approved=False,
            reason=reason,
            approved_quantity=approved_quantity,
        )


class RiskRule(abc.ABC):
    """Abstract base for a single risk rule."""

    @abc.abstractmethod
    def check(self, signal: SignalEvent, portfolio: Portfolio) -> RiskVerdict:
        ...


class MaxPositionSizeRule(RiskRule):
    """Reject if signal quantity exceeds maximum position size."""

    def __init__(self, config: RiskConfig) -> None:
        self._max_lots = config.max_position_size_lots

    def check(self, signal: SignalEvent, portfolio: Portfolio) -> RiskVerdict:
        if signal.quantity > self._max_lots:
            return RiskVerdict.fail(
                "max_position_size",
                f"Signal quantity {signal.quantity} exceeds max {self._max_lots} lots",
                approved_quantity=self._max_lots,
            )
        return RiskVerdict.pass_("max_position_size")


class MaxOpenPositionsRule(RiskRule):
    """Reject if adding this position would exceed max open positions."""

    def __init__(self, config: RiskConfig) -> None:
        self._max_open = config.max_open_positions

    def check(self, signal: SignalEvent, portfolio: Portfolio) -> RiskVerdict:
        open_count = len(portfolio.active_positions)
        existing = portfolio.get_instrument_position(signal.instrument)
        if existing is None and open_count >= self._max_open:
            return RiskVerdict.fail(
                "max_open_positions",
                f"Open positions {open_count} >= max {self._max_open}; cannot open new position",
            )
        return RiskVerdict.pass_("max_open_positions")


class MaxExposureRule(RiskRule):
    """Reject if position would cause portfolio exposure to exceed max."""

    def __init__(self, config: RiskConfig) -> None:
        self._max_exposure_pct = config.max_portfolio_exposure_pct

    def check(self, signal: SignalEvent, portfolio: Portfolio) -> RiskVerdict:
        price_estimate = signal.metadata.get("current_price", 0.0)
        if price_estimate <= 0:
            return RiskVerdict.pass_("max_exposure")

        new_exposure = signal.quantity * price_estimate
        current_exposure = portfolio.total_exposure
        total = current_exposure + new_exposure
        max_allowed = portfolio.initial_capital * (self._max_exposure_pct / 100.0)
        if total > max_allowed:
            return RiskVerdict.fail(
                "max_exposure",
                f"Total exposure {total:.0f} would exceed max {max_allowed:.0f}",
            )
        return RiskVerdict.pass_("max_exposure")


class MaxDailyLossRule(RiskRule):
    """Reject if daily realized loss exceeds the configured threshold."""

    def __init__(self, config: RiskConfig) -> None:
        self._max_daily_loss_pct = config.max_daily_loss_pct
        self._daily_realized_pnl: float = 0.0
        self._current_date: datetime.date | None = datetime.datetime.now(
            datetime.timezone.utc
        ).date()

    def check(
        self, signal: SignalEvent, portfolio: Portfolio, now: datetime.datetime | None = None
    ) -> RiskVerdict:
        current_time = now or datetime.datetime.now(datetime.timezone.utc)
        today = current_time.date()
        if self._current_date != today:
            self._daily_realized_pnl = 0.0
            self._current_date = today

        daily_loss_limit = portfolio.initial_capital * (self._max_daily_loss_pct / 100.0)
        projected_loss = self._daily_realized_pnl
        if projected_loss <= -daily_loss_limit:
            return RiskVerdict.fail(
                "max_daily_loss",
                f"Daily realized loss {projected_loss:.0f} <= -{daily_loss_limit:.0f} limit",
            )
        return RiskVerdict.pass_("max_daily_loss")

    @property
    def daily_realized_pnl(self) -> float:
        """Current daily realized P&L (read-only, for the execution gate)."""
        return self._daily_realized_pnl

    @property
    def daily_date(self) -> datetime.date | None:
        """Date when the daily P&L counter was last reset."""
        return self._current_date

    def restore(self, daily_pnl: float, date: datetime.date | None) -> None:
        """Restore daily P&L counter and date across a process restart.

        If *date* is ``None`` or different from ``today`` the counter is
        reset to zero (new day).  Otherwise the persisted value is retained
        so that a restart mid‑day does not lose daily-loss tracking.
        """
        today = datetime.datetime.now(datetime.timezone.utc).date()
        if date is None or date != today:
            self._daily_realized_pnl = 0.0
            self._current_date = today
        else:
            self._daily_realized_pnl = daily_pnl
            self._current_date = date

    def record_realized_pnl(self, pnl: float) -> None:
        self._daily_realized_pnl += pnl


class MaxDrawdownRule(RiskRule):
    """Reject if portfolio drawdown exceeds configured threshold."""

    def __init__(self, config: RiskConfig) -> None:
        self._max_drawdown_pct = config.max_drawdown_pct
        self._peak_value: float = 0.0

    def check(self, signal: SignalEvent, portfolio: Portfolio) -> RiskVerdict:
        current_value = portfolio.total_value
        if current_value > self._peak_value:
            self._peak_value = current_value
        if self._peak_value > 0:
            drawdown_pct = ((self._peak_value - current_value) / self._peak_value) * 100
            if drawdown_pct > self._max_drawdown_pct:
                return RiskVerdict.fail(
                    "max_drawdown",
                    f"Drawdown {drawdown_pct:.1f}% exceeds max {self._max_drawdown_pct}%",
                )
        return RiskVerdict.pass_("max_drawdown")

    @property
    def peak_value(self) -> float:
        """Peak portfolio total_value observed, for persistence / restart."""
        return self._peak_value

    def restore(self, peak_value: float) -> None:
        """Restore the drawdown peak value across a process restart."""
        self._peak_value = peak_value


class PerTradeRiskRule(RiskRule):
    """Reject if risk per trade exceeds configured percentage of capital."""

    def __init__(self, config: RiskConfig) -> None:
        self._per_trade_risk_pct = config.per_trade_risk_pct

    def check(self, signal: SignalEvent, portfolio: Portfolio) -> RiskVerdict:
        stop_loss = signal.metadata.get("stop_loss", 0.0)
        current_price = signal.metadata.get("current_price", 0.0)
        if stop_loss <= 0 or current_price <= 0:
            return RiskVerdict.pass_("per_trade_risk")
        risk_per_unit = abs(current_price - stop_loss)
        total_risk = risk_per_unit * signal.quantity
        max_risk = portfolio.initial_capital * (self._per_trade_risk_pct / 100.0)
        if total_risk > max_risk:
            max_qty = int(max_risk / risk_per_unit) if risk_per_unit > 0 else 0
            return RiskVerdict.fail(
                "per_trade_risk",
                f"Trade risk {total_risk:.0f} exceeds max {max_risk:.0f}",
                approved_quantity=max_qty,
            )
        return RiskVerdict.pass_("per_trade_risk")


class CooldownRule(RiskRule):
    """Reject if within cooldown period after a losing trade."""

    def __init__(self, config: RiskConfig) -> None:
        self._cooldown_minutes = config.cooldown_minutes
        self._last_loss_time: datetime.datetime | None = None

    def check(
        self, signal: SignalEvent, portfolio: Portfolio, now: datetime.datetime | None = None
    ) -> RiskVerdict:
        if self._last_loss_time is None:
            return RiskVerdict.pass_("cooldown")
        current_time = now or datetime.datetime.now(datetime.timezone.utc)
        elapsed = (current_time - self._last_loss_time).total_seconds() / 60
        if elapsed < self._cooldown_minutes:
            remaining = int(self._cooldown_minutes - elapsed)
            return RiskVerdict.fail(
                "cooldown",
                f"Cooldown active; {remaining} minutes remaining after loss",
            )
        return RiskVerdict.pass_("cooldown")

    @property
    def last_loss_time(self) -> datetime.datetime | None:
        """Timestamp of the most recent losing trade, for persistence / restart."""
        return self._last_loss_time

    def restore(self, last_loss_time: datetime.datetime | None) -> None:
        """Restore the cooldown-loss timestamp across a process restart."""
        self._last_loss_time = last_loss_time

    def record_loss(self, timestamp: datetime.datetime | None = None) -> None:
        self._last_loss_time = timestamp or datetime.datetime.now(datetime.timezone.utc)


class KillSwitchDomain:
    """Independent kill-switch domains that can be tripped/recovered separately."""

    MANUAL = "manual"
    BROKER = "broker"
    MARKET_DATA = "market_data"
    RISK = "risk"
    STRATEGY = "strategy"
    DAILY_LOSS = "daily_loss"

    KNOWN: frozenset[str] = frozenset(
        {MANUAL, BROKER, MARKET_DATA, RISK, STRATEGY, DAILY_LOSS}
    )


class KillSwitchRule(RiskRule):
    """Reject all signals while any kill-switch domain is active.

    Each domain trips independently so a data outage does not, e.g., mask a
    broker fault and vice versa. ``is_active`` remains true while any domain
    is tripped, preserving the existing whole-switch semantics for callers.
    """

    def __init__(self) -> None:
        self._switches: dict[str, str] = {}
        self._active: bool = False
        self._reason: str = ""

    @property
    def is_active(self) -> bool:
        return bool(self._switches)

    @property
    def reason(self) -> str:
        """Human-readable reason if the kill switch is active, for persistence."""
        return self._reason

    @property
    def active_domains(self) -> set[str]:
        """Set of currently tripped kill-switch domains."""
        return set(self._switches)

    @property
    def switches(self) -> dict[str, str]:
        """Mapping of tripped domain -> reason (for persistence / alerting)."""
        return dict(self._switches)

    def restore(
        self,
        active: bool,
        reason: str = "",
        switches: dict[str, str] | None = None,
    ) -> None:
        """Restore the kill-switch state across a process restart."""
        if switches:
            self._switches = dict(switches)
        elif active:
            self._switches = {KillSwitchDomain.MANUAL: reason or "Restored active switch"}
        else:
            self._switches = {}
        self._sync()

    def activate(self, reason: str = "Manual kill switch") -> None:
        self._switches[KillSwitchDomain.MANUAL] = reason
        self._sync()

    def activate_domain(self, domain: str, reason: str) -> None:
        """Trip a single kill-switch domain, leaving other domains untouched."""
        self._switches[domain] = reason
        self._sync()

    def deactivate(self, domain: str | None = None) -> None:
        """Clear one kill-switch domain, or all domains when ``None``."""
        if domain is None:
            self._switches = {}
        else:
            self._switches.pop(domain, None)
        self._sync()

    def _sync(self) -> None:
        self._active = bool(self._switches)
        if self._switches:
            self._reason = "; ".join(f"{k}: {v}" for k, v in self._switches.items())
        else:
            self._reason = ""

    def check(self, signal: SignalEvent, portfolio: Portfolio) -> RiskVerdict:
        if self._switches:
            return RiskVerdict.fail("kill_switch", f"Kill switch active: {self._reason}")
        return RiskVerdict.pass_("kill_switch")


class MaxTradesPerDayRule(RiskRule):
    """Reject once the number of closed trades today reaches the daily cap.

    Tracks closed trades via :meth:`record_trade` (invoked by the risk engine as
    trade results are reported). The counter is fail-closed: on first use of a
    new UTC day the day's tally resets to zero.
    """

    def __init__(self, config: RiskConfig) -> None:
        self._max = config.max_trades_per_day
        self._trades_today: int = 0
        self._current_date: datetime.date | None = None

    def check(self, signal: SignalEvent, portfolio: Portfolio) -> RiskVerdict:
        if self._trades_today >= self._max:
            return RiskVerdict.fail(
                "max_trades_per_day",
                f"daily trade cap {self._max} reached "
                f"({self._trades_today} closed trades today)",
            )
        return RiskVerdict.pass_("max_trades_per_day")

    def record_trade(self, timestamp: datetime.datetime | None = None) -> None:
        now = timestamp or datetime.datetime.now(datetime.timezone.utc)
        day = now.date()
        if self._current_date is None or day != self._current_date:
            self._current_date = day
            self._trades_today = 0
        self._trades_today += 1

    @property
    def trade_count(self) -> int:
        return self._trades_today

    @property
    def current_date(self) -> datetime.date | None:
        return self._current_date

    def restore(self, current_date: datetime.date | None, trades_today: int) -> None:
        """Rehydrate daily trade tally across a process restart."""
        self._current_date = current_date
        self._trades_today = trades_today


class ConsecutiveLossRule(RiskRule):
    """Fail-closed consecutive-loss breaker.

    After ``consecutive_loss_reduction`` consecutive losing trades (the existing
    ``RiskConfig.consecutive_loss_reduction`` field), trading is rejected until a
    winning trade resets the streak. A breakeven trade (PnL == 0) does not count
    as a loss and resets the streak.
    """

    def __init__(self, config: RiskConfig) -> None:
        self._threshold = config.consecutive_loss_reduction
        self._consecutive_losses: int = 0

    def check(self, signal: SignalEvent, portfolio: Portfolio) -> RiskVerdict:
        if self._consecutive_losses >= self._threshold:
            return RiskVerdict.fail(
                "consecutive_loss",
                f"consecutive loss streak {self._consecutive_losses} "
                f">= {self._threshold}; trading paused",
            )
        return RiskVerdict.pass_("consecutive_loss")

    def record_trade_result(self, realized_pnl: float) -> None:
        if realized_pnl < 0:
            self._consecutive_losses += 1
        else:
            self._consecutive_losses = 0

    @property
    def consecutive_losses(self) -> int:
        return self._consecutive_losses

    def restore(self, consecutive_losses: int) -> None:
        self._consecutive_losses = consecutive_losses


class PerStrategyLimitRule(RiskRule):
    """Reject if opening a position would exceed the per-strategy open-position cap.

    Uses :meth:`Portfolio.get_strategy_positions` filtered to OPEN positions so
    closed trades never inflate the count.
    """

    def __init__(self, config: RiskConfig) -> None:
        self._max_open = config.per_strategy_max_open_positions

    def check(self, signal: SignalEvent, portfolio: Portfolio) -> RiskVerdict:
        if not signal.strategy_id:
            return RiskVerdict.pass_("per_strategy_limit")
        open_count = sum(
            1
            for p in portfolio.get_strategy_positions(signal.strategy_id)
            if p.status == PositionStatus.OPEN
        )
        if open_count >= self._max_open:
            return RiskVerdict.fail(
                "per_strategy_limit",
                f"per-strategy open positions: strategy {signal.strategy_id} "
                f"has {open_count} >= {self._max_open}",
            )
        return RiskVerdict.pass_("per_strategy_limit")


class _CircuitBreakerBaseline:
    """Session-open baseline for one instrument (P0-#11 circuit breaker)."""

    __slots__ = ("session_date", "open_price")

    def __init__(self, session_date: datetime.date, open_price: float) -> None:
        self.session_date = session_date
        self.open_price = open_price


_IST = datetime.timezone(datetime.timedelta(hours=5, minutes=30))


class CircuitBreakerRule(RiskRule):
    """Reject signals when a symbol drops >= ``circuit_breaker_drop_pct`` below its session open.

    The session-open baseline is supplied by the runtime from the intraday
    candles it already fetches (via ``set_session_open``). Once tripped the
    detector latches: every later check rejects even if price recovers, until a
    new session baseline is armed. The engine additionally latches the
    ``MARKET_DATA`` kill switch so trading halts and can only resume with the
    deliberate recovery token. With no baseline (backtests, pre-arm) the rule
    passes; with a baseline it fails closed whenever the drop cannot be
    verified (missing/invalid price or stale session date).
    """

    def __init__(self, config: RiskConfig) -> None:
        self._drop_pct = config.circuit_breaker_drop_pct
        self._baselines: dict[str, _CircuitBreakerBaseline] = {}
        self._tripped: bool = False
        self._tripped_reason: str = ""
        self._tripped_session: datetime.date | None = None

    @property
    def tripped(self) -> bool:
        """True once the breaker has tripped for the current session."""
        return self._tripped

    @property
    def tripped_reason(self) -> str:
        """Reason recorded when the breaker tripped (for persistence)."""
        return self._tripped_reason

    @property
    def tripped_session(self) -> datetime.date | None:
        """Session date on which the breaker tripped (for persistence)."""
        return self._tripped_session

    @staticmethod
    def _session_date_for(now: datetime.datetime) -> datetime.date:
        aware = now if now.tzinfo is not None else now.replace(tzinfo=datetime.timezone.utc)
        return aware.astimezone(_IST).date()

    def _current_session_date(self) -> datetime.date:
        return self._session_date_for(datetime.datetime.now(datetime.timezone.utc))

    def set_session_open(
        self,
        instrument: str,
        session_date: datetime.date,
        open_price: float,
    ) -> None:
        """Arm (or refresh) the session-open baseline for one instrument.

        A baseline for a different session than any current trip re-arms the
        detector for the new session.
        """
        self._baselines[instrument] = _CircuitBreakerBaseline(session_date, open_price)
        if self._tripped_session != session_date:
            self._tripped = False
            self._tripped_reason = ""
            self._tripped_session = None

    def restore(
        self,
        tripped: bool,
        reason: str,
        session_date: datetime.date | None,
    ) -> None:
        """Restore the tripped state across a process restart.

        Only a trip for the *current* session is retained; a trip from an older
        session re-arms the detector (safety is still held by the kill switch,
        which the engine re-latches on ``load_state``).
        """
        if tripped and session_date is not None and session_date == self._current_session_date():
            self._tripped = True
            stored = reason or "circuit breaker breach"
            if "circuit breaker" not in stored:
                stored = f"circuit breaker: {stored}"
            self._tripped_reason = stored
            self._tripped_session = session_date
        else:
            self._tripped = False
            self._tripped_reason = ""
            self._tripped_session = None

    def check(
        self,
        signal: SignalEvent,
        portfolio: Portfolio,
        now: datetime.datetime | None = None,
    ) -> RiskVerdict:
        if self._tripped:
            return RiskVerdict.fail(
                "circuit_breaker",
                f"{self._tripped_reason}",
            )

        baseline = self._baselines.get(signal.instrument)
        if baseline is None:
            # Not armed (backtest, pre-market, or uninstrumented symbol): pass.
            return RiskVerdict.pass_("circuit_breaker")

        if not math.isfinite(baseline.open_price) or baseline.open_price <= 0:
            return RiskVerdict.fail(
                "circuit_breaker",
                "circuit breaker: invalid session open baseline",
            )

        current = now or datetime.datetime.now(datetime.timezone.utc)
        if baseline.session_date != self._session_date_for(current):
            return RiskVerdict.fail(
                "circuit_breaker",
                "circuit breaker: session open baseline is stale",
            )

        current_price = signal.metadata.get("current_price")
        if current_price is None or not isinstance(current_price, (int, float)):
            return RiskVerdict.fail(
                "circuit_breaker",
                "circuit breaker: current price unavailable — cannot verify drop",
            )

        # Fail-closed: NaN/infinity would otherwise slip past ``<= 0`` and make
        # the drop comparison false, silently approving a trade.
        if not math.isfinite(current_price) or current_price <= 0:
            return RiskVerdict.fail(
                "circuit_breaker",
                "circuit breaker: invalid price data — cannot verify drop",
            )

        drop_pct = (baseline.open_price - current_price) / baseline.open_price * 100.0
        if drop_pct >= self._drop_pct:
            self._tripped = True
            self._tripped_reason = (
                f"circuit breaker breach: price dropped {drop_pct:.2f}% below session open "
                f"{baseline.open_price:.2f} (threshold {self._drop_pct}%)"
            )
            self._tripped_session = baseline.session_date
            return RiskVerdict.fail("circuit_breaker", self._tripped_reason)
        return RiskVerdict.pass_("circuit_breaker")
