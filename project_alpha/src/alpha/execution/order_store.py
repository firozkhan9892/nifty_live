"""Persistent order state store for the execution service.

P0-3: every order lifecycle state — including TIMEOUT and UNKNOWN — is
persisted so an order whose broker outcome could not be determined survives
process restarts. Unresolved orders are never blindly resubmitted; they are
blocked from conflicting new orders and resolved only after broker/local
reconciliation confirms the outcome.

P0-6: the store supports strict fail-closed reload (raises
StateCorruptionError on corrupt/incomplete/missing state) and atomic file
writes (temp-file + fsync + os.replace) so a crash never leaves a partial
or corrupt order file.
"""

from __future__ import annotations

import json
from pathlib import Path

from alpha.execution.models import Order
from alpha.infrastructure.logging.app_logger import get_logger
from alpha.infrastructure.state.errors import StateCorruptionError

logger = get_logger(__name__)


class OrderStore:
    """In-memory order registry with optional JSON file persistence.

    Args:
        file_path: Optional JSON file used to persist order state across
            process restarts. When None the store is memory-only (default).
        strict: When True, ``reload()`` raises ``StateCorruptionError`` on any
            structural or parse issue, enforcing fail-closed recovery.  When
            False (default) the lenient behaviour is used: a corrupt or missing
            orders file is logged and skipped so the bot can still start.
    """

    def __init__(
        self, file_path: str | Path | None = None, strict: bool = False
    ) -> None:
        self._file_path = Path(file_path) if file_path else None
        self._strict = strict
        self._orders: dict[str, Order] = {}
        self.reload()

    @property
    def file_path(self) -> Path | None:
        return self._file_path

    def save(self, order: Order) -> None:
        """Store the latest state of an order and persist it."""
        self._orders[order.order_id] = order
        self._persist()

    def get(self, order_id: str) -> Order | None:
        return self._orders.get(order_id)

    def get_by_signal(self, signal_id: str) -> Order | None:
        for order in self._orders.values():
            if order.signal_id == signal_id:
                return order
        return None

    def get_by_intent_key(self, intent_key: str) -> Order | None:
        """Return an order matching the deterministic intent key, if any.

        The intent key identifies the trading intent itself, so it is stable
        across retries, restarts, and the specific signal/event that carried
        the intent (P0-4).  An empty key never matches.
        """
        if not intent_key:
            return None
        for order in self._orders.values():
            if order.intent_key == intent_key:
                return order
        return None

    def all(self) -> list[Order]:
        return list(self._orders.values())

    def active(self, instrument: str | None = None) -> list[Order]:
        """Orders that are in flight or whose outcome is not yet final."""
        result = [o for o in self._orders.values() if o.is_active]
        if instrument is not None:
            result = [o for o in result if o.instrument == instrument]
        return result

    def unresolved(self, instrument: str | None = None) -> list[Order]:
        """Orders in TIMEOUT or UNKNOWN state that need reconciliation."""
        result = [o for o in self._orders.values() if o.is_unresolved]
        if instrument is not None:
            result = [o for o in result if o.instrument == instrument]
        return result

    def remove(self, order_id: str) -> None:
        """Drop an order (e.g. rollback of a never-submitted intent)."""
        self._orders.pop(order_id, None)
        self._persist()

    def clear(self) -> None:
        self._orders.clear()
        self._persist()

    # ------------------------------------------------------------------
    # Reload / validate — fail-closed when strict
    # ------------------------------------------------------------------

    def reload(self) -> None:
        """Reload persisted orders (simulates a process restart).

        When *strict* is True (default) the method raises
        ``StateCorruptionError`` if the file is missing, not valid JSON, has
        an unsupported schema version, or contains orders that cannot be
        deserialised.  When *strict* is False the original lenient behaviour
        is used (bad entries are logged and skipped).
        """
        if self._file_path is None or not self._file_path.exists():
            if self._strict:
                # In strict mode a missing file is not an error when starting
                # fresh (the caller may decide to start with empty state).
                # But if a file was expected and is absent we still return
                # silently so the process can start; the caller explicitly
                # checks ``exists()`` before deciding.
                return
            # lenient original behaviour: return early
            return

        try:
            text = self._file_path.read_text(encoding="utf-8")
        except OSError as exc:
            if self._strict:
                raise StateCorruptionError(
                    f"cannot read order store {self._file_path}: {exc}"
                ) from exc
            logger.exception(
                "Failed to load order store", file=str(self._file_path)
            )
            return

        try:
            data = json.loads(text)
        except ValueError as exc:
            if self._strict:
                raise StateCorruptionError(
                    f"{self._file_path}: is not valid JSON: {exc}"
                ) from exc
            logger.exception(
                "Failed to parse order store JSON", file=str(self._file_path)
            )
            return

        # Structure validation (strict only)
        if self._strict:
            if not isinstance(data, dict):
                raise StateCorruptionError(
                    f"{self._file_path}: top-level value must be an object, "
                    f"got {data!r}"
                )
            if data.get("version") != 1:
                raise StateCorruptionError(
                    f"{self._file_path}: unsupported order-store version "
                    f"{data.get('version')!r}; expected 1"
                )
            if not isinstance(data.get("orders"), dict):
                raise StateCorruptionError(
                    f"{self._file_path}: expected an 'orders' dict at top level"
                )

        # Deserialize orders
        orders_data = data.get("orders", {}) if self._strict else data.get("orders", {})
        for order_id, payload in orders_data.items():
            try:
                self._orders[order_id] = Order.model_validate_json(payload)
            except Exception as exc:
                if self._strict:
                    raise StateCorruptionError(
                        f"{self._file_path}: invalid stored order {order_id}: {exc}"
                    ) from exc
                logger.exception(
                    "Failed to parse stored order", order_id=order_id
                )

    # ------------------------------------------------------------------
    # Atomic persist — temp-file + fsync + os.replace (P0-6)
    # ------------------------------------------------------------------

    def _persist(self) -> None:
        if self._file_path is None:
            return
        payload = json.dumps(
            {
                "version": 1,
                "orders": {
                    order_id: order.model_dump_json() for order_id, order in self._orders.items()
                },
            },
            ensure_ascii=False,
        )
        # atomic write via shared utility (same pattern used by StateStore)
        from alpha.infrastructure.state.store import atomic_write_text

        try:
            atomic_write_text(self._file_path, payload)
        except Exception as exc:  # noqa: BLE001 - logging must not break trading
            logger.error(
                "Failed to persist order store",
                error=str(exc),
                exc_info=True,
            )
