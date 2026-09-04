from __future__ import annotations

from alpha.common.utils import generate_uuid
from alpha.execution.broker import BrokerAdapter, BrokerFundsSnapshot
from alpha.execution.models import (
    Fill,
    OrderRequest,
    OrderResult,
    OrderStatus,
    OrderType,
)
from alpha.execution.reconciliation import BrokerPositionSnapshot
from alpha.portfolio.models import TradeSide


class PaperBrokerAdapter(BrokerAdapter):
    """Simulated broker for paper trading and testing.

    Features:
        - MARKET orders fill immediately at the request price (or market_price).
        - LIMIT orders fill at the limit price.
        - Configurable rejection for testing error paths.
        - Deterministic ID generation.
        - In-memory order tracking for status queries.
        - Simulated slippage.
        - A verifiable, finite paper funds snapshot (``get_funds``) that is
          adjusted on every fill; the cash balance is a paper-only stub and is
          never sourced from a live account.
    """

    def __init__(
        self,
        market_price: float = 0.0,
        reject_on_submit: bool = False,
        reject_reason: str = "",
        slippage_points: float = 0.0,
        initial_capital: float = 1_000_000.0,
    ) -> None:
        self._market_price = market_price
        self._reject_on_submit = reject_on_submit
        self._reject_reason = reject_reason or "Simulated rejection"
        self._slippage_points = slippage_points
        self._orders: dict[str, PaperBrokerAdapter._OrderRecord] = {}
        self._positions: dict[str, PaperBrokerAdapter._PositionRecord] = {}
        self._cash: float = float(initial_capital)
        self._healthy = True

    async def submit_order(self, request: OrderRequest) -> OrderResult:
        if not self._healthy:
            return OrderResult(
                client_order_id=request.client_order_id,
                status=OrderStatus.REJECTED,
                reject_reason="Broker not healthy",
            )

        if self._reject_on_submit:
            return OrderResult(
                client_order_id=request.client_order_id,
                status=OrderStatus.REJECTED,
                reject_reason=self._reject_reason,
            )

        broker_id = generate_uuid()[:12].upper()

        if request.order_type == OrderType.MARKET:
            fill_price = request.price if request.price > 0 else (self._market_price or 100.0)
            fill_price += (
                self._slippage_points if request.side.value == "BUY" else -self._slippage_points
            )
            fill_price = max(0.01, fill_price)

            fill = Fill(
                order_id=request.client_order_id,
                quantity=request.quantity,
                price=round(fill_price, 2),
            )

            result = OrderResult(
                client_order_id=request.client_order_id,
                broker_order_id=broker_id,
                status=OrderStatus.FILLED,
                filled_quantity=request.quantity,
                avg_fill_price=round(fill_price, 2),
                fills=[fill],
            )
        else:
            fill_price = request.price if request.price > 0 else (self._market_price or 100.0)
            fill_price = max(0.01, fill_price)

            fill = Fill(
                order_id=request.client_order_id,
                quantity=request.quantity,
                price=round(fill_price, 2),
            )

            result = OrderResult(
                client_order_id=request.client_order_id,
                broker_order_id=broker_id,
                status=OrderStatus.FILLED,
                filled_quantity=request.quantity,
                avg_fill_price=round(fill_price, 2),
                fills=[fill],
            )

        for fill in result.fills:
            self._apply_fill(request.instrument, request.side.value, fill.quantity, fill.price)

        self._orders[request.client_order_id] = PaperBrokerAdapter._OrderRecord(
            client_order_id=request.client_order_id,
            broker_order_id=broker_id,
        )
        return result

    async def cancel_order(self, client_order_id: str) -> bool:
        if client_order_id in self._orders:
            del self._orders[client_order_id]
            return True
        return False

    async def get_order_status(self, client_order_id: str) -> OrderResult | None:
        record = self._orders.get(client_order_id)
        if record is None:
            return None
        return OrderResult(
            client_order_id=client_order_id,
            broker_order_id=record.broker_order_id,
            status=OrderStatus.FILLED,
            filled_quantity=0,
        )

    async def health_check(self) -> bool:
        return self._healthy

    async def get_funds(self) -> BrokerFundsSnapshot | None:
        """Return a verifiable, finite paper funds snapshot.

        Cash is the simulated paper balance, reduced on BUY fills and increased
        on SELL fills. This is a paper-only stub (never sourced from a live
        account) consumed by the pre-trade gate for funds validation.
        """
        return BrokerFundsSnapshot(
            cash=self._cash,
            margin_available=self._cash,
            currency="INR",
        )

    async def get_positions(self) -> list[BrokerPositionSnapshot]:
        """Return the net open positions the simulated broker holds.

        Mirrors the local portfolio's position math (weighted-average entry
        price, quantity reduced in place) so paper-mode reconciliation always
        agrees with local state derived from the same fills.
        """
        return [
            BrokerPositionSnapshot(
                instrument=instrument,
                side=record.side,
                quantity=record.quantity,
                avg_entry_price=round(record.avg_entry_price, 2),
            )
            for instrument, record in sorted(self._positions.items())
            if record.quantity > 0
        ]

    def _apply_fill(self, instrument: str, side: str, quantity: int, price: float) -> None:
        """Track a fill in the simulated position book.

        ``side`` is the raw OrderSide value (``BUY``/``SELL``); a BUY grows a
        LONG (TradeSide.BUY) and a SELL grows a SHORT (TradeSide.SELL), using
        the same weighted-average rules as the local portfolio.
        """
        trade_side = TradeSide.BUY if side == "BUY" else TradeSide.SELL
        # Maintain a simulated cash balance for the paper funds stub.
        if trade_side == TradeSide.BUY:
            self._cash -= quantity * price
        else:
            self._cash += quantity * price
        record = self._positions.get(instrument)
        if record is None:
            self._positions[instrument] = PaperBrokerAdapter._PositionRecord(
                side=trade_side,
                quantity=quantity,
                avg_entry_price=round(price, 2),
            )
            return
        if record.side == trade_side:
            total_cost = record.avg_entry_price * record.quantity + price * quantity
            record.quantity += quantity
            record.avg_entry_price = round(total_cost / record.quantity, 2)
            return
        remaining = record.quantity - quantity
        if remaining < 0:
            record.side = trade_side
            record.quantity = abs(remaining)
            record.avg_entry_price = round(price, 2)
        else:
            record.quantity = remaining
            if record.quantity == 0:
                del self._positions[instrument]

    def has_pending_orders(self) -> bool:
        """Report whether any order outcome is still unknown.

        Paper orders fill immediately, so there are never pending orders.
        """
        return False

    def set_healthy(self, healthy: bool) -> None:
        self._healthy = healthy

    def set_market_price(self, price: float) -> None:
        self._market_price = price

    def set_rejection(self, enabled: bool, reason: str = "") -> None:
        self._reject_on_submit = enabled
        if reason:
            self._reject_reason = reason

    async def export_positions(self) -> list[BrokerPositionSnapshot]:
        """Return the net open positions the simulated broker holds.

        Mirrors the local portfolio's position math (weighted-average entry
        price, quantity reduced in place) so paper-mode reconciliation always
        agrees with local state derived from the same fills.
        """
        return [
            BrokerPositionSnapshot(
                instrument=instrument,
                side=record.side,
                quantity=record.quantity,
                avg_entry_price=round(record.avg_entry_price, 2),
            )
            for instrument, record in sorted(self._positions.items())
            if record.quantity > 0
        ]

    def restore_positions(self, positions: list[BrokerPositionSnapshot]) -> None:
        """Restore the broker's position book from a list of snapshots.

        Clears the current position book and rebuilds it from the given
        snapshots.  Used on process restart to recover state across a
        process restart.
        """
        self._positions.clear()
        for pos in positions:
            trade_side = (
                TradeSide.BUY if pos.side.value == "BUY" else TradeSide.SELL
            )
            record = self._positions.get(pos.instrument)
            if record is None:
                self._positions[pos.instrument] = self._PositionRecord(
                    side=trade_side,
                    quantity=pos.quantity,
                    avg_entry_price=pos.avg_entry_price,
                )
            else:
                if record.side == trade_side:
                    total_cost = record.avg_entry_price * record.quantity + pos.avg_entry_price * pos.quantity
                    record.quantity += pos.quantity
                    record.avg_entry_price = round(total_cost / record.quantity, 2)
                else:
                    remaining = record.quantity - pos.quantity
                    if remaining < 0:
                        record.side = trade_side
                        record.quantity = abs(remaining)
                        record.avg_entry_price = round(pos.avg_entry_price, 2)
                    else:
                        record.quantity = remaining
                        if record.quantity == 0:
                            del self._positions[pos.instrument]

    class _OrderRecord:
        def __init__(self, client_order_id: str, broker_order_id: str) -> None:
            self.client_order_id = client_order_id
            self.broker_order_id = broker_order_id

    class _PositionRecord:
        def __init__(self, side: TradeSide, quantity: int, avg_entry_price: float) -> None:
            self.side = side
            self.quantity = quantity
            self.avg_entry_price = avg_entry_price
