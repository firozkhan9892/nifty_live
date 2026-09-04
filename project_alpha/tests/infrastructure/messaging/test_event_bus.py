"""Tests for the in-memory event bus."""

from __future__ import annotations

import pytest

from alpha.common.errors import MessagingError
from alpha.common.events import (
    BaseEvent,
    RiskDecision,
    RiskDecisionEvent,
    SignalAction,
    SignalEvent,
)
from alpha.infrastructure.messaging.event_bus import EventBus


class TestEventBus:
    """EventBus core functionality."""

    def setup_method(self) -> None:
        self.bus = EventBus()

    def test_subscribe_and_publish(self) -> None:
        received: list[BaseEvent] = []

        def callback(event: BaseEvent) -> None:
            received.append(event)

        event = SignalEvent(strategy_id="test", instrument="NIFTY", action=SignalAction.BUY, confidence=0.5, quantity=10)
        self.bus.subscribe(SignalEvent, callback)
        self.bus.publish(event)

        assert len(received) == 1
        assert received[0].event_id == event.event_id

    def test_multiple_subscribers(self) -> None:
        count = 0

        def cb1(event: BaseEvent) -> None:
            nonlocal count
            count += 1

        def cb2(event: BaseEvent) -> None:
            nonlocal count
            count += 1

        event = SignalEvent(strategy_id="test", instrument="NIFTY", action=SignalAction.BUY, confidence=0.5, quantity=10)
        self.bus.subscribe(SignalEvent, cb1)
        self.bus.subscribe(SignalEvent, cb2)
        self.bus.publish(event)

        assert count == 2

    def test_unsubscribe(self) -> None:
        count = 0

        def callback(event: BaseEvent) -> None:
            nonlocal count
            count += 1

        event = SignalEvent(strategy_id="test", instrument="NIFTY", action=SignalAction.BUY, confidence=0.5, quantity=10)
        self.bus.subscribe(SignalEvent, callback)
        self.bus.publish(event)
        assert count == 1

        self.bus.unsubscribe(SignalEvent, callback)
        self.bus.publish(event)
        assert count == 1  # Should not increase

    def test_unsubscribe_nonexistent_raises_error(self) -> None:
        def callback(event: BaseEvent) -> None:
            pass

        with pytest.raises(MessagingError):
            self.bus.unsubscribe(SignalEvent, callback)

    def test_subscribe_to_wrong_type_does_not_receive(self) -> None:
        received: list[BaseEvent] = []

        def callback(event: BaseEvent) -> None:
            received.append(event)

        signal_event = SignalEvent(strategy_id="test", instrument="NIFTY", action=SignalAction.BUY, confidence=0.5, quantity=10)
        risk_event = RiskDecisionEvent(signal_id="s1", decision=RiskDecision.APPROVED, approved_quantity=10, reason="ok")

        self.bus.subscribe(RiskDecisionEvent, callback)
        self.bus.publish(signal_event)  # Should not trigger callback
        self.bus.publish(risk_event)  # Should trigger callback

        assert len(received) == 1
        assert isinstance(received[0], RiskDecisionEvent)

    def test_subscriber_error_isolation(self) -> None:
        """One subscriber's exception should not affect others."""
        count = 0

        def failing_callback(event: BaseEvent) -> None:
            raise ValueError("Intentional failure")

        def working_callback(event: BaseEvent) -> None:
            nonlocal count
            count += 1

        event = SignalEvent(strategy_id="test", instrument="NIFTY", action=SignalAction.BUY, confidence=0.5, quantity=10)
        self.bus.subscribe(SignalEvent, failing_callback)
        self.bus.subscribe(SignalEvent, working_callback)
        self.bus.publish(event)

        assert count == 1  # Working callback should still execute

    def test_subscriber_count(self) -> None:
        def callback(event: BaseEvent) -> None:
            pass

        assert self.bus.subscriber_count() == 0
        self.bus.subscribe(SignalEvent, callback)
        assert self.bus.subscriber_count() == 1
        assert self.bus.subscriber_count(SignalEvent) == 1
        assert self.bus.subscriber_count(RiskDecisionEvent) == 0

    def test_clear_removes_all_subscribers(self) -> None:
        count = 0

        def callback(event: BaseEvent) -> None:
            nonlocal count
            count += 1

        event = SignalEvent(strategy_id="test", instrument="NIFTY", action=SignalAction.BUY, confidence=0.5, quantity=10)
        self.bus.subscribe(SignalEvent, callback)
        self.bus.clear()
        self.bus.publish(event)

        assert count == 0

    def test_invalid_callback_raises_error(self) -> None:
        with pytest.raises(MessagingError):
            self.bus.subscribe(SignalEvent, "not_callable")  # type: ignore[arg-type]

    def test_publish_to_no_subscribers_does_not_error(self) -> None:
        event = SignalEvent(strategy_id="test", instrument="NIFTY", action=SignalAction.BUY, confidence=0.5, quantity=10)
        self.bus.publish(event)  # Should not raise


@pytest.mark.asyncio
class TestAsyncEventBus:
    """EventBus async subscriber support."""

    def setup_method(self) -> None:
        self.bus = EventBus()

    async def test_async_subscriber(self) -> None:
        received: list[BaseEvent] = []

        async def async_callback(event: BaseEvent) -> None:
            received.append(event)

        event = SignalEvent(strategy_id="test", instrument="NIFTY", action=SignalAction.BUY, confidence=0.5, quantity=10)
        self.bus.subscribe(SignalEvent, async_callback)
        await self.bus.publish_async(event)

        assert len(received) == 1

    async def test_mixed_sync_and_async(self) -> None:
        sync_count = 0
        async_count = 0

        def sync_cb(event: BaseEvent) -> None:
            nonlocal sync_count
            sync_count += 1

        async def async_cb(event: BaseEvent) -> None:
            nonlocal async_count
            async_count += 1

        event = SignalEvent(strategy_id="test", instrument="NIFTY", action=SignalAction.BUY, confidence=0.5, quantity=10)
        self.bus.subscribe(SignalEvent, sync_cb)
        self.bus.subscribe(SignalEvent, async_cb)
        await self.bus.publish_async(event)

        assert sync_count == 1
        assert async_count == 1

    async def test_async_subscriber_error_isolation(self) -> None:
        count = 0

        async def failing_cb(event: BaseEvent) -> None:
            raise ValueError("Async failure")

        async def working_cb(event: BaseEvent) -> None:
            nonlocal count
            count += 1

        event = SignalEvent(strategy_id="test", instrument="NIFTY", action=SignalAction.BUY, confidence=0.5, quantity=10)
        self.bus.subscribe(SignalEvent, failing_cb)
        self.bus.subscribe(SignalEvent, working_cb)
        await self.bus.publish_async(event)

        assert count == 1
