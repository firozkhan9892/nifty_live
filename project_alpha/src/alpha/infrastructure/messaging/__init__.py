"""In-memory event bus for inter-component communication.

Provides:
    - Publish/subscribe with typed event filtering
    - Synchronous and asynchronous subscribers
    - Request/response pattern for query-based interactions
"""

from alpha.infrastructure.messaging.event_bus import EventBus

__all__ = ["EventBus"]
