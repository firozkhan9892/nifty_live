from __future__ import annotations

import abc
from dataclasses import dataclass

from alpha.execution.models import OrderRequest, OrderResult
from alpha.execution.reconciliation import BrokerPositionSnapshot


@dataclass(frozen=True)
class BrokerFundsSnapshot:
    """Verifiable funds/margin snapshot returned by a broker adapter.

    ``None`` from :meth:`BrokerAdapter.get_funds` means "cannot verify funds"
    and must be treated as fail-closed (block new orders).
    """

    cash: float
    margin_available: float
    currency: str = "INR"


class BrokerAdapter(abc.ABC):
    """Abstract interface for broker connectivity.

    All broker implementations must implement the four abstract methods.
    ``get_positions`` has a fail-closed default (None = no independent feed).
    The interface is designed to be implementation-agnostic so the
    same execution service works for paper, live, and backtest modes.
    """

    @abc.abstractmethod
    async def submit_order(self, request: OrderRequest) -> OrderResult:
        """Submit an order to the broker.

        Args:
            request: The validated order request.

        Returns:
            OrderResult with broker response (fills, status, etc.).
        """

    @abc.abstractmethod
    async def cancel_order(self, client_order_id: str) -> bool:
        """Cancel an open order.

        Args:
            client_order_id: Our internal order ID.

        Returns:
            True if cancellation succeeded, False otherwise.
        """

    @abc.abstractmethod
    async def get_order_status(self, client_order_id: str) -> OrderResult | None:
        """Query the current status of an order from the broker.

        Args:
            client_order_id: Our internal order ID.

        Returns:
            OrderResult if the order exists, None otherwise.
        """

    @abc.abstractmethod
    async def health_check(self) -> bool:
        """Check connectivity to the broker.

        Returns:
            True if the broker is reachable and operational.
        """

    async def get_positions(self) -> list[BrokerPositionSnapshot] | None:
        """Return the broker's authoritative open positions (P0-5).

        Implementations with an independent position feed return the current
        open positions as :class:`BrokerPositionSnapshot` entries. The default
        returns None, which callers must treat as "cannot verify" and fail
        closed (block new orders).

        Returns:
            List of open positions, or None when no independent position feed
            is available.
        """
        return None

    async def get_funds(self) -> BrokerFundsSnapshot | None:
        """Return the broker's authoritative funds/margin snapshot.

        Brokers that can retrieve account funds override this to return a
        :class:`BrokerFundsSnapshot`. The default returns None, meaning the
        broker cannot verify funds — callers MUST treat this as fail-closed
        (block new orders) unless an independent funds source is available.

        Returns:
            A funds snapshot, or None when unavailable.
        """
        return None

    async def close(self) -> None:
        """Release broker connectivity resources.

        Best-effort and idempotent: safe to call multiple times and safe when
        the broker was never connected. The default implementation is a no-op.
        Implementations that hold live sessions (e.g. an authenticated broker
        session) should log out / close cleanly and never raise on a broken or
        already-closed connection.
        """
        return None
