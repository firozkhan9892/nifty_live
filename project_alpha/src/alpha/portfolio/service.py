from __future__ import annotations

from collections.abc import Callable

from alpha.common.events import PositionEvent, PositionSide
from alpha.common.events import PositionStatus as EventPositionStatus
from alpha.common.utils import utc_now
from alpha.infrastructure.config.models import AlphaConfig
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.infrastructure.logging.audit import AuditLogger
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.portfolio.models import (
    Portfolio,
    PortfolioSnapshot,
    Position,
    PositionStatus,
    Trade,
    TradeSide,
)

logger = get_logger(__name__)

_SIDE_TO_POSITION_SIDE = {
    TradeSide.BUY: PositionSide.LONG,
    TradeSide.SELL: PositionSide.SHORT,
}


class PortfolioService:
    """Manages portfolio state, positions, P&L tracking, and event publishing.

    Typical usage::

        service = PortfolioService(event_bus=bus, audit=audit, config=config)
        service.process_trade(trade)  # creates/updates position, publishes PositionEvent
        service.mark_to_market("NIFTY", 19600.0)
        snapshot = service.snapshot()
    """

    def __init__(
        self,
        event_bus: EventBus,
        audit_logger: AuditLogger,
        config: AlphaConfig,
        portfolio: Portfolio | None = None,
        run_id: str = "",
        request_id: str = "",
        on_change: Callable[[], None] | None = None,
    ) -> None:
        self._event_bus = event_bus
        self._audit = audit_logger
        self._config = config
        self._portfolio = portfolio or Portfolio()
        self._run_id = run_id
        self._request_id = request_id
        self._on_change = on_change

    @property
    def portfolio(self) -> Portfolio:
        return self._portfolio

    # ------------------------------------------------------------------
    # Trade processing
    # ------------------------------------------------------------------

    def process_trade(self, trade: Trade) -> Position:
        """Record a trade, update position, publish PositionEvent, write audit.

        Args:
            trade: The executed trade.

        Returns:
            The updated (or newly created) Position.
        """
        position = self._portfolio.get_instrument_position(trade.instrument)
        is_new = position is None

        if is_new:
            position = Position(
                instrument=trade.instrument,
                side=trade.side,
                strategy_id=trade.strategy_id,
            )
            self._portfolio.add_position(position)

        assert position is not None
        position.add_trade(trade)

        self._portfolio.cash -= trade.turnover if trade.side == TradeSide.BUY else -trade.turnover
        self._portfolio.cash = max(0.0, round(self._portfolio.cash, 2))

        self._publish_position_event(position)
        self._audit_position_change(position, trade, is_new=is_new)

        if self._on_change is not None:
            self._on_change()

        logger.info(
            "Trade processed",
            instrument=trade.instrument,
            side=trade.side.value,
            quantity=trade.quantity,
            price=trade.price,
            position_qty=position.quantity,
            realized_pnl=position.realized_pnl,
            run_id=self._run_id,
            request_id=self._request_id,
        )
        return position

    # ------------------------------------------------------------------
    # Reconciliation correction
    # ------------------------------------------------------------------

    def reconcile_to_broker(
        self,
        instrument: str,
        side: TradeSide,
        quantity: int,
        avg_entry_price: float,
    ) -> None:
        """Correct the local position to match the broker's authoritative view.

        Used by broker-vs-local position reconciliation: the broker is treated
        as the source of truth.  A non-positive ``quantity`` clears the local
        position (broker has none); a positive ``quantity`` sets/creates it.
        Every correction is audited (``position_reconciled``) and the
        ``on_change`` callback fires so safety-persistence picks it up.

        This deliberately bypasses ``process_trade`` (no synthetic trade / P&L
        event) — it is a state correction, not a new execution.
        """
        position = self._portfolio.get_instrument_position(instrument)
        if quantity <= 0:
            if position is not None:
                position.quantity = 0
                position.status = PositionStatus.CLOSED
                position.closed_at = utc_now()
            self._audit.record(
                event_type="position_reconciled",
                request_id=self._request_id,
                instrument=instrument,
                side=side.value,
                corrected_quantity=0,
                corrected_avg_entry_price=round(avg_entry_price, 2),
                run_id=self._run_id,
            )
            if self._on_change is not None:
                self._on_change()
            return

        if position is None:
            position = Position(instrument=instrument, side=side)
            self._portfolio.add_position(position)
        position.side = side
        position.quantity = quantity
        position.avg_entry_price = round(avg_entry_price, 2)
        position.status = PositionStatus.OPEN if quantity > 0 else PositionStatus.CLOSED

        self._audit.record(
            event_type="position_reconciled",
            request_id=self._request_id,
            instrument=instrument,
            side=side.value,
            corrected_quantity=quantity,
            corrected_avg_entry_price=round(avg_entry_price, 2),
            run_id=self._run_id,
        )
        self._publish_position_event(position)
        if self._on_change is not None:
            self._on_change()

    # ------------------------------------------------------------------
    # Mark-to-market
    # ------------------------------------------------------------------

    def mark_to_market(self, instrument: str, price: float) -> Position | None:
        """Update current price for an open position and publish event.

        Args:
            instrument: Instrument symbol.
            price: Latest market price.

        Returns:
            Updated Position if found, else None.
        """
        position = self._portfolio.get_instrument_position(instrument)
        if position is None:
            logger.warning(
                "MTM skipped: no open position",
                instrument=instrument,
                run_id=self._run_id,
            )
            return None

        old_upnl = position.unrealized_pnl
        position.mark_to_market(price)
        new_upnl = position.unrealized_pnl

        self._publish_position_event(position)

        logger.info(
            "MTM updated",
            instrument=instrument,
            price=price,
            unrealized_pnl_old=old_upnl,
            unrealized_pnl_new=new_upnl,
            run_id=self._run_id,
            request_id=self._request_id,
        )

        if self._on_change is not None:
            self._on_change()

        return position

    # ------------------------------------------------------------------
    # Snapshot
    # ------------------------------------------------------------------

    def snapshot(self) -> PortfolioSnapshot:
        """Return a point-in-time snapshot of the portfolio."""
        return PortfolioSnapshot.from_portfolio(self._portfolio)

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _publish_position_event(self, position: Position) -> None:
        event = PositionEvent(
            instrument=position.instrument,
            side=_SIDE_TO_POSITION_SIDE.get(position.side, PositionSide.LONG),
            quantity=position.quantity,
            entry_price=position.avg_entry_price,
            current_price=position.current_price,
            realized_pnl=position.realized_pnl,
            unrealized_pnl=position.unrealized_pnl,
            status=(
                EventPositionStatus.OPEN
                if position.status == PositionStatus.OPEN
                else EventPositionStatus.CLOSED
            ),
            strategy_id=position.strategy_id,
            run_id=self._run_id,
            request_id=self._request_id,
        )
        self._event_bus.publish(event)

    def _audit_position_change(self, position: Position, trade: Trade, is_new: bool) -> None:
        event_type = "position_opened" if is_new else "position_modified"
        if position.status == PositionStatus.CLOSED:
            event_type = "position_closed"

        self._audit.record(
            event_type=event_type,
            request_id=self._request_id,
            position_id=position.position_id,
            instrument=position.instrument,
            side=position.side.value,
            trade_id=trade.trade_id,
            trade_quantity=trade.quantity,
            trade_price=trade.price,
            position_quantity=position.quantity,
            avg_entry_price=position.avg_entry_price,
            realized_pnl=position.realized_pnl,
            strategy_id=position.strategy_id,
        )
