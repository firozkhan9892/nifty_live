"""Tests for the persistent order store (P0-3)."""

import json

import pytest

from alpha.execution.models import Order, OrderSide, OrderStatus, OrderType
from alpha.execution.order_store import OrderStore
from alpha.infrastructure.state.errors import StateCorruptionError


def _order(
    status: OrderStatus = OrderStatus.CREATED,
    signal_id: str = "sig-001",
    intent_key: str = "",
) -> Order:
    order = Order(
        signal_id=signal_id,
        instrument="NIFTY",
        side=OrderSide.BUY,
        order_type=OrderType.MARKET,
        quantity=10,
        intent_key=intent_key,
    )
    if status != OrderStatus.CREATED:
        order.transition(OrderStatus.SUBMITTED)
        if status == OrderStatus.UNKNOWN:
            order.mark_unknown("ambiguous response")
        elif status == OrderStatus.TIMEOUT:
            order.mark_timeout("timed out")
        else:
            order.status = status
    return order


class TestOrderStore:
    def test_save_and_get(self):
        store = OrderStore()
        order = _order()
        store.save(order)
        assert store.get(order.order_id) is order

    def test_get_by_signal(self):
        store = OrderStore()
        store.save(_order(signal_id="sig-A"))
        store.save(_order(signal_id="sig-B"))
        assert store.get_by_signal("sig-B") is not None
        assert store.get_by_signal("sig-B").signal_id == "sig-B"
        assert store.get_by_signal("sig-NOPE") is None

    def test_get_by_intent_key(self):
        store = OrderStore()
        buy = _order(signal_id="sig-A", intent_key="trend_v1|NIFTY|BUY|MARKET")
        sell = _order(signal_id="sig-B", intent_key="trend_v1|NIFTY|SELL|MARKET")
        store.save(buy)
        store.save(sell)
        assert store.get_by_intent_key("trend_v1|NIFTY|BUY|MARKET").signal_id == "sig-A"
        assert store.get_by_intent_key("trend_v1|NIFTY|SELL|MARKET").signal_id == "sig-B"
        assert store.get_by_intent_key("trend_v1|BANKNIFTY|BUY|MARKET") is None
        assert store.get_by_intent_key("") is None

    def test_intent_key_survives_restart(self, tmp_path):
        store_file = tmp_path / "orders.json"
        store1 = OrderStore(store_file)
        order = _order(
            OrderStatus.UNKNOWN,
            signal_id="sig-A",
            intent_key="trend_v1|NIFTY|BUY|MARKET",
        )
        store1.save(order)
        store2 = OrderStore(store_file)
        reloaded = store2.get_by_intent_key("trend_v1|NIFTY|BUY|MARKET")
        assert reloaded is not None
        assert reloaded.signal_id == "sig-A"

    def test_active_and_unresolved(self):
        store = OrderStore()
        intent = _order(OrderStatus.CREATED, "sig-1")
        unknown = _order(OrderStatus.UNKNOWN, "sig-2")
        filled = _order(OrderStatus.FILLED, "sig-3")
        store.save(intent)
        store.save(unknown)
        store.save(filled)
        assert [o.signal_id for o in store.active()] == ["sig-2"]
        assert [o.signal_id for o in store.unresolved()] == ["sig-2"]
        assert [o.signal_id for o in store.unresolved(instrument="NIFTY")] == ["sig-2"]
        assert [o.signal_id for o in store.unresolved(instrument="BANKNIFTY")] == []

    def test_remove(self):
        store = OrderStore()
        order = _order()
        store.save(order)
        store.remove(order.order_id)
        assert store.get(order.order_id) is None

    def test_clear(self):
        store = OrderStore()
        store.save(_order())
        store.save(_order(signal_id="sig-2"))
        store.clear()
        assert store.all() == []


class TestOrderStorePersistence:
    def test_restart_reloads_unknown_order(self, tmp_path):
        store_file = tmp_path / "orders.json"
        store1 = OrderStore(store_file)
        unknown = _order(OrderStatus.UNKNOWN, "sig-unknown")
        store1.save(unknown)
        assert store1.get(unknown.order_id) is not None

        # Simulate a process restart: a fresh store over the same file.
        store2 = OrderStore(store_file)
        reloaded = store2.get(unknown.order_id)
        assert reloaded is not None
        assert reloaded.status == OrderStatus.UNKNOWN
        assert reloaded.is_unresolved
        assert reloaded.signal_id == "sig-unknown"

    def test_restart_reloads_filled_order(self, tmp_path):
        store_file = tmp_path / "orders.json"
        store1 = OrderStore(store_file)
        filled = _order(OrderStatus.FILLED, "sig-filled")
        store1.save(filled)

        store2 = OrderStore(store_file)
        reloaded = store2.get(filled.order_id)
        assert reloaded is not None
        assert reloaded.status == OrderStatus.FILLED
        assert reloaded.is_complete

    def test_reload_after_external_write(self, tmp_path):
        store_file = tmp_path / "orders.json"
        store1 = OrderStore(store_file)
        order = _order(OrderStatus.UNKNOWN, "sig-A")
        store1.save(order)

        # Another process instance writes a new order to the same file.
        store2 = OrderStore(store_file)
        other = _order(OrderStatus.REJECTED, "sig-B")
        store2.save(other)

        store1.reload()
        assert store1.get(order.order_id) is not None
        assert store1.get(other.order_id) is not None

    def test_memory_only_store_does_not_write_files(self):
        store = OrderStore()
        store.save(_order(OrderStatus.UNKNOWN))
        assert store.file_path is None

    def test_corrupt_file_does_not_crash(self, tmp_path):
        store_file = tmp_path / "orders.json"
        store_file.write_text("{not valid json", encoding="utf-8")
        store = OrderStore(store_file)
        assert store.all() == []


def _write_payload(tmp_path, payload):
    """Write a raw JSON payload to a fresh orders file."""
    store_file = tmp_path / "orders.json"
    store_file.write_text(json.dumps(payload), encoding="utf-8")
    return store_file


class TestOrderStoreStrictReload:
    """P0-6: strict fail-closed reload raises StateCorruptionError on any
    corrupt/invalid/incomplete persisted state so recovery never silently
    drops unresolved orders."""

    def test_strict_invalid_json_raises(self, tmp_path):
        store_file = tmp_path / "orders.json"
        store_file.write_text("{not valid json", encoding="utf-8")
        with pytest.raises(StateCorruptionError, match="not valid JSON"):
            OrderStore(store_file, strict=True)

    def test_strict_wrong_schema_version_raises(self, tmp_path):
        store_file = _write_payload(tmp_path, {"version": 2, "orders": {}})
        with pytest.raises(StateCorruptionError, match="unsupported order-store version"):
            OrderStore(store_file, strict=True)

    def test_strict_non_object_top_level_raises(self, tmp_path):
        store_file = _write_payload(tmp_path, [1, 2, 3])
        with pytest.raises(StateCorruptionError, match="top-level value must be an object"):
            OrderStore(store_file, strict=True)

    def test_strict_missing_orders_dict_raises(self, tmp_path):
        store_file = _write_payload(tmp_path, {"version": 1})
        with pytest.raises(StateCorruptionError, match="expected an 'orders' dict"):
            OrderStore(store_file, strict=True)

    def test_strict_corrupt_order_payload_raises(self, tmp_path):
        store_file = _write_payload(
            tmp_path, {"version": 1, "orders": {"ord-1": "{not an order json"}}
        )
        with pytest.raises(StateCorruptionError, match="invalid stored order"):
            OrderStore(store_file, strict=True)

    def test_strict_state_that_was_written_by_store_reloads_ok(self, tmp_path):
        store1 = OrderStore(tmp_path / "orders.json")
        unknown = _order(OrderStatus.UNKNOWN, "sig-u", intent_key="trend_v1|NIFTY|BUY|MARKET")
        store1.save(unknown)

        store2 = OrderStore(tmp_path / "orders.json", strict=True)
        reloaded = store2.get(unknown.order_id)
        assert reloaded is not None
        assert reloaded.status == OrderStatus.UNKNOWN
        assert reloaded.is_unresolved

    def test_lenient_keeps_healthy_orders_when_one_is_corrupt(self, tmp_path):
        store1 = OrderStore(tmp_path / "orders.json")
        good = _order(OrderStatus.UNKNOWN, "sig-good")
        store1.save(good)
        data = json.loads((tmp_path / "orders.json").read_text(encoding="utf-8"))
        data["orders"]["ord-corrupt"] = "{bad payload"
        (tmp_path / "orders.json").write_text(
            json.dumps(data), encoding="utf-8"
        )

        store2 = OrderStore(tmp_path / "orders.json")
        assert store2.get(good.order_id) is not None
        assert store2.get("ord-corrupt") is None

    def test_remove_persists_across_restart(self, tmp_path):
        store_file = tmp_path / "orders.json"
        store1 = OrderStore(store_file)
        order = _order(OrderStatus.UNKNOWN, "sig-rm")
        store1.save(order)
        store1.remove(order.order_id)

        store2 = OrderStore(store_file, strict=True)
        assert store2.get(order.order_id) is None
        assert store2.unresolved() == []

    def test_clear_persists_across_restart(self, tmp_path):
        store_file = tmp_path / "orders.json"
        store1 = OrderStore(store_file)
        store1.save(_order(OrderStatus.UNKNOWN, "sig-a"))
        store1.clear()

        store2 = OrderStore(store_file, strict=True)
        assert store2.all() == []
        assert store2.unresolved() == []

    def test_strict_missing_file_starts_fresh(self, tmp_path):
        store_file = tmp_path / "no/orders.json"
        store = OrderStore(store_file, strict=True)
        assert store.all() == []
