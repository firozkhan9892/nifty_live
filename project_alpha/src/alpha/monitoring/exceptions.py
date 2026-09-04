"""Monitoring-specific exceptions."""

from alpha.common.errors import MonitoringError


class HealthCheckError(MonitoringError):
    """A health check failed or raised an unexpected error."""
