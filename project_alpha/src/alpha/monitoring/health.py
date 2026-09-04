"""Health check implementations for system components.

Each health check is a callable that returns a ComponentHealth snapshot.
Checks are designed to be fast and non-blocking.

``broker_health`` and ``market_data_health`` are *async* because they delegate
to broker/provider ``health_check()`` coroutines.  The remaining helpers are
sync and can be called from any context.
"""

from __future__ import annotations

import abc
import time
from collections.abc import Callable
from typing import Any

from alpha.common.errors import BrokerError
from alpha.execution.broker import BrokerAdapter
from alpha.infrastructure.messaging.event_bus import EventBus
from alpha.monitoring.models import ComponentHealth, HealthStatus

# Type alias for a health check callable
HealthCheckFn = Callable[[], ComponentHealth]


class HealthCheck(abc.ABC):
    """Abstract base for a system health check."""

    @abc.abstractmethod
    def check(self) -> ComponentHealth:
        """Run the health check and return the result."""


def _measure(check_fn: Callable[[], ComponentHealth]) -> ComponentHealth:
    """Run a health check and measure its response time.

    Args:
        check_fn: The health check function to run.

    Returns:
        ComponentHealth with response_time_ms populated.
    """
    start = time.perf_counter()
    try:
        result = check_fn()
    except Exception as exc:
        elapsed = (time.perf_counter() - start) * 1000
        return ComponentHealth(
            component_name=getattr(check_fn, "__name__", "unknown"),
            status=HealthStatus.CRITICAL,
            message=f"Health check raised: {exc}",
            response_time_ms=round(elapsed, 2),
            metadata={"error": str(exc)},
        )
    elapsed = (time.perf_counter() - start) * 1000
    result.response_time_ms = round(elapsed, 2)
    return result


def event_bus_health(event_bus: EventBus) -> ComponentHealth:
    """Check the event bus is operational.

    Args:
        event_bus: The system event bus.

    Returns:
        ComponentHealth with subscriber count in metadata.
    """
    try:
        count = event_bus.subscriber_count()
        return ComponentHealth(
            component_name="event_bus",
            status=HealthStatus.OK,
            message=f"{count} subscribers registered",
            metadata={"subscriber_count": count},
        )
    except Exception as exc:
        return ComponentHealth(
            component_name="event_bus",
            status=HealthStatus.CRITICAL,
            message=f"Event bus check failed: {exc}",
            metadata={"error": str(exc)},
        )


async def broker_health(broker: BrokerAdapter | None) -> ComponentHealth:
    """Check broker adapter connectivity.

    Args:
        broker: The broker adapter instance (may be None if not configured).

    Returns:
        ComponentHealth reflecting broker status.
    """
    if broker is None:
        return ComponentHealth(
            component_name="broker",
            status=HealthStatus.WARNING,
            message="No broker adapter configured",
        )
    if not (hasattr(broker, "health_check") and callable(broker.health_check)):
        return ComponentHealth(
            component_name="broker",
            status=HealthStatus.WARNING,
            message=f"Broker object has no health_check method: {type(broker).__name__}",
        )
    try:
        is_healthy = await broker.health_check()
        if is_healthy:
            return ComponentHealth(
                component_name="broker",
                status=HealthStatus.OK,
                message="Broker reachable",
            )
        return ComponentHealth(
            component_name="broker",
            status=HealthStatus.CRITICAL,
            message="Broker health check returned unhealthy",
        )
    except BrokerError:
        return ComponentHealth(
            component_name="broker",
            status=HealthStatus.CRITICAL,
            message="Broker connection failed",
        )
    except Exception as exc:
        return ComponentHealth(
            component_name="broker",
            status=HealthStatus.CRITICAL,
            message=f"Broker health check error: {exc}",
            metadata={"error": str(exc)},
        )


def audit_logger_health(audit_logger: Any) -> ComponentHealth:
    """Check the audit logger is accessible.

    Args:
        audit_logger: The audit logger instance (may be None).

    Returns:
        ComponentHealth indicating audit logger status.
    """
    if audit_logger is None:
        return ComponentHealth(
            component_name="audit_logger",
            status=HealthStatus.WARNING,
            message="No audit logger configured",
        )
    try:
        if hasattr(audit_logger, "is_healthy") and callable(audit_logger.is_healthy):
            healthy = audit_logger.is_healthy()
            if healthy:
                return ComponentHealth(
                    component_name="audit_logger",
                    status=HealthStatus.OK,
                    message="Audit logger operational",
                )
            return ComponentHealth(
                component_name="audit_logger",
                status=HealthStatus.CRITICAL,
                message="Audit logger reported unhealthy",
            )
        return ComponentHealth(
            component_name="audit_logger",
            status=HealthStatus.OK,
            message="Audit logger present",
        )
    except Exception as exc:
        return ComponentHealth(
            component_name="audit_logger",
            status=HealthStatus.CRITICAL,
            message=f"Audit logger check failed: {exc}",
            metadata={"error": str(exc)},
        )


async def market_data_health(provider: Any) -> ComponentHealth:
    """Check market data provider health.

    Args:
        provider: Market data provider instance (may be None).

    Returns:
        ComponentHealth reflecting provider status.
    """
    if provider is None:
        return ComponentHealth(
            component_name="market_data",
            status=HealthStatus.WARNING,
            message="No market data provider configured",
        )
    try:
        if hasattr(provider, "health_check") and callable(provider.health_check):
            result = await provider.health_check()
            if result:
                return ComponentHealth(
                    component_name="market_data",
                    status=HealthStatus.OK,
                    message="Market data provider reachable",
                )
            return ComponentHealth(
                component_name="market_data",
                status=HealthStatus.CRITICAL,
                message="Market data provider unhealthy",
            )
        return ComponentHealth(
            component_name="market_data",
            status=HealthStatus.OK,
            message="Market data provider present (no health_check method)",
        )
    except Exception as exc:
        return ComponentHealth(
            component_name="market_data",
            status=HealthStatus.CRITICAL,
            message=f"Market data check failed: {exc}",
            metadata={"error": str(exc)},
        )


def market_feed_health(feed: Any) -> ComponentHealth:
    """Check the real-time market data feed state.

    Reads the feed's serialisable state (no blocking I/O).  A healthy feed is
    connected, not stale, and backed by a provider in an ``ok`` state.

    Args:
        feed: A :class:`RealtimeFeed` (may be None).

    Returns:
        ComponentHealth reflecting feed status with latency/quality metadata.
    """
    if feed is None:
        return ComponentHealth(
            component_name="market_feed",
            status=HealthStatus.WARNING,
            message="No real-time market feed configured",
        )
    try:
        state = feed.state
        stale = bool(state.stale)
        connected = bool(state.connected)
        provider_health = getattr(state, "provider_health", "unknown")

        metadata = {
            "provider": state.provider_name,
            "current_provider": state.current_provider,
            "session_state": state.session_state,
            "connected": connected,
            "stale": stale,
            "reconnect_count": state.reconnect_count,
            "last_ws_error": state.last_ws_error,
        }
        latency = state.latency
        if latency is not None:
            metadata["feed_latency_ms"] = latency.feed_latency_ms
            metadata["processing_latency_ms"] = latency.processing_latency_ms
            metadata["p95_feed_latency_ms"] = latency.p95_feed_latency_ms
        quality = state.quality
        if quality is not None:
            metadata.update(quality.summary())

        if provider_health == "unsupported":
            return ComponentHealth(
                component_name="market_feed",
                status=HealthStatus.WARNING,
                message=f"Provider {state.provider_name} does not support streaming",
                metadata=metadata,
            )
        if stale or not connected or provider_health == "down":
            return ComponentHealth(
                component_name="market_feed",
                status=HealthStatus.CRITICAL,
                message=(
                    "Market feed stale or disconnected"
                    if not stale
                    else "Market feed data is stale"
                ),
                metadata=metadata,
            )
        return ComponentHealth(
            component_name="market_feed",
            status=HealthStatus.OK,
            message="Market feed healthy",
            metadata=metadata,
        )
    except Exception as exc:
        return ComponentHealth(
            component_name="market_feed",
            status=HealthStatus.CRITICAL,
            message=f"Market feed check failed: {exc}",
            metadata={"error": str(exc)},
        )


def config_health(config: Any) -> ComponentHealth:
    """Check the system configuration is loaded.

    Args:
        config: The application config object.

    Returns:
        ComponentHealth indicating config status.
    """
    if config is None:
        return ComponentHealth(
            component_name="config",
            status=HealthStatus.CRITICAL,
            message="No configuration loaded",
        )
    try:
        mode = getattr(config, "system", None)
        if mode is not None:
            mode_val = getattr(mode, "mode", "unknown")
            return ComponentHealth(
                component_name="config",
                status=HealthStatus.OK,
                message=f"Configuration loaded (mode={mode_val})",
                metadata={"mode": mode_val},
            )
        return ComponentHealth(
            component_name="config",
            status=HealthStatus.OK,
            message="Configuration present",
        )
    except Exception as exc:
        return ComponentHealth(
            component_name="config",
            status=HealthStatus.CRITICAL,
            message=f"Config check failed: {exc}",
            metadata={"error": str(exc)},
        )


def ml_pipeline_health(pipeline: Any) -> ComponentHealth:
    """Check the ML pipeline is configured (optional).

    Args:
        pipeline: ML pipeline instance (may be None or not exist).

    Returns:
        ComponentHealth reflecting ML pipeline status.
    """
    if pipeline is None:
        return ComponentHealth(
            component_name="ml_pipeline",
            status=HealthStatus.OK,
            message="ML pipeline not configured (optional)",
        )
    try:
        if hasattr(pipeline, "config") and pipeline.config is not None:
            cfg = pipeline.config
            enabled = getattr(cfg, "enabled", False)
            model_type = getattr(cfg, "model_type", "unknown")
            return ComponentHealth(
                component_name="ml_pipeline",
                status=HealthStatus.OK,
                message=f"ML pipeline configured (enabled={enabled}, model={model_type})",
                metadata={"enabled": enabled, "model_type": model_type},
            )
        return ComponentHealth(
            component_name="ml_pipeline",
            status=HealthStatus.WARNING,
            message="ML pipeline object present but no config found",
        )
    except Exception as exc:
        return ComponentHealth(
            component_name="ml_pipeline",
            status=HealthStatus.CRITICAL,
            message=f"ML pipeline check failed: {exc}",
            metadata={"error": str(exc)},
        )
