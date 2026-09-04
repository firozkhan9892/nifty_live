"""Simple in-memory event bus with typed pub/sub.

Implements the Event Bus from the Sprint 1 architecture.
Components communicate through events, not direct imports.

Supports:
    - Subscribe by event type (class-based filtering)
    - Multiple subscribers per event type
    - Synchronous and async subscriber callbacks
    - Unsubscribe support
    - Error isolation (one subscriber failure does not affect others)

Usage:
    bus = EventBus()

    def on_signal(event: SignalEvent) -> None:
        print(f"Signal received: {event.action}")

    bus.subscribe(SignalEvent, on_signal)
    bus.publish(signal_event)
"""

from __future__ import annotations

import inspect
import logging
from collections.abc import Awaitable, Callable
from typing import Any

from alpha.common.errors import MessagingError
from alpha.common.events import BaseEvent

logger = logging.getLogger(__name__)

# Type alias for subscriber callbacks
SubscriberFn = Callable[[BaseEvent], Any]
AsyncSubscriberFn = Callable[[BaseEvent], "Awaitable[Any]"]


class EventBus:
    """In-memory publish/subscribe event bus.

    Thread-safe for single-threaded async usage. Subscribers are called
    in the order they were registered.
    """

    def __init__(self) -> None:
        self._subscribers: dict[type[BaseEvent], list[SubscriberFn]] = {}
        self._async_subscribers: dict[type[BaseEvent], list[AsyncSubscriberFn]] = {}

    def subscribe(
        self,
        event_type: type[BaseEvent],
        callback: SubscriberFn | AsyncSubscriberFn,
    ) -> None:
        """Register a callback for a specific event type.

        Args:
            event_type: The event class to subscribe to (e.g. SignalEvent).
            callback: Function to call when the event is published.
                      Can be sync or async.

        Raises:
            MessagingError: If the callback is not callable.
        """
        if not callable(callback):
            raise MessagingError("Subscriber callback must be callable")

        if inspect.iscoroutinefunction(callback):
            self._async_subscribers.setdefault(event_type, []).append(callback)
        else:
            self._subscribers.setdefault(event_type, []).append(callback)

    def unsubscribe(
        self,
        event_type: type[BaseEvent],
        callback: SubscriberFn | AsyncSubscriberFn,
    ) -> None:
        """Remove a previously registered callback.

        Raises:
            MessagingError: If the callback was not registered.
        """
        if inspect.iscoroutinefunction(callback):
            handlers = self._async_subscribers.get(event_type, [])
            if callback in handlers:
                handlers.remove(callback)
            else:
                raise MessagingError(f"Async callback {callback.__name__} not found for {event_type.__name__}")
        else:
            handlers = self._subscribers.get(event_type, [])
            if callback in handlers:
                handlers.remove(callback)
            else:
                raise MessagingError(f"Callback {callback.__name__} not found for {event_type.__name__}")

    def publish(self, event: BaseEvent) -> None:
        """Publish an event to all registered subscribers.

        Sync subscribers are called immediately in registration order.
        If a subscriber raises an exception, it is logged but other
        subscribers are still called (error isolation).

        Args:
            event: The event instance to publish.
        """
        event_type = type(event)

        # Call sync subscribers
        for callback in self._subscribers.get(event_type, []):
            try:
                callback(event)
            except Exception:
                logger.exception(
                    "Subscriber failed",
                    extra={
                        "event_type": event_type.__name__,
                        "callback": getattr(callback, "__name__", str(callback)),
                        "event_id": event.event_id,
                    },
                )

    async def publish_async(self, event: BaseEvent) -> None:
        """Publish an event to all registered async subscribers.

        Sync subscribers are still called synchronously first,
        then async subscribers are awaited.
        """
        event_type = type(event)

        # Sync first
        self.publish(event)

        # Then async
        for callback in self._async_subscribers.get(event_type, []):
            try:
                await callback(event)
            except Exception:
                logger.exception(
                    "Async subscriber failed",
                    extra={
                        "event_type": event_type.__name__,
                        "callback": getattr(callback, "__name__", str(callback)),
                        "event_id": event.event_id,
                    },
                )

    def subscriber_count(self, event_type: type[BaseEvent] | None = None) -> int:
        """Return the number of registered subscribers.

        Args:
            event_type: If provided, count only subscribers for this type.

        Returns:
            Total subscriber count.
        """
        if event_type is not None:
            sync = len(self._subscribers.get(event_type, []))
            async_ = len(self._async_subscribers.get(event_type, []))
            return sync + async_

        total = 0
        for subs in self._subscribers.values():
            total += len(subs)
        for subs in self._async_subscribers.values():
            total += len(subs)
        return total

    def clear(self) -> None:
        """Remove all subscribers. Useful for testing and reset."""
        self._subscribers.clear()
        self._async_subscribers.clear()
