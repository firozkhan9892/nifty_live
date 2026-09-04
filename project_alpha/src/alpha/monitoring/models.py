"""Monitoring domain models.

Defines health status levels, component health snapshots, system-wide
health reports, alert severity levels, and monitoring events.
"""

from __future__ import annotations

import datetime
from enum import Enum
from typing import Any

from pydantic import BaseModel, Field

from alpha.common.events import BaseEvent
from alpha.common.utils import utc_now


class HealthStatus(str, Enum):
    """Status of a single component health check."""

    OK = "OK"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"
    DOWN = "DOWN"


class AlertSeverity(str, Enum):
    """Severity levels for monitoring events."""

    INFO = "INFO"
    WARNING = "WARNING"
    CRITICAL = "CRITICAL"


class ComponentHealth(BaseModel):
    """Health snapshot for a single system component."""

    component_name: str = Field(..., description="Component identifier")
    status: HealthStatus = Field(..., description="Current health status")
    message: str = Field(default="", description="Human-readable status description")
    last_check: datetime.datetime = Field(default_factory=utc_now, description="When the check ran")
    response_time_ms: float = Field(default=0.0, ge=0.0, description="Health check duration in milliseconds")
    metadata: dict[str, Any] = Field(default_factory=dict, description="Arbitrary health data")


class SystemHealthReport(BaseModel):
    """Aggregate health report for the entire system."""

    overall_status: HealthStatus = Field(..., description="Worst status across all components")
    components: list[ComponentHealth] = Field(default_factory=list, description="Per-component health")
    warning_count: int = Field(default=0, ge=0, description="Number of WARNING components")
    critical_count: int = Field(default=0, ge=0, description="Number of CRITICAL/DOWN components")
    total_components: int = Field(default=0, ge=0, description="Total components checked")
    generated_at: datetime.datetime = Field(default_factory=utc_now, description="Report generation time")


class MonitoringEvent(BaseEvent):
    """Published when a monitoring threshold is crossed.

    Flow: MonitoringService → Event Bus → TelegramNotifier, Logger
    """

    component_name: str = Field(..., description="Component that triggered the event")
    severity: AlertSeverity = Field(..., description="Event severity")
    message: str = Field(..., description="Human-readable event description")
    details: dict[str, Any] = Field(default_factory=dict, description="Additional event context")
