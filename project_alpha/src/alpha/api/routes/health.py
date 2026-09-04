"""Health endpoint — returns system health report."""

from __future__ import annotations

from fastapi import APIRouter

from alpha.api.deps import BootstrapDep

router = APIRouter()


@router.get("/health")
async def get_health(ctx: BootstrapDep) -> dict:
    """Return system health report from monitoring service.

    Returns:
        SystemHealthReport with overall status and per-component health.
    """
    if ctx.monitoring is None:
        return {
            "overall_status": "UNKNOWN",
            "components": [],
            "warning_count": 0,
            "critical_count": 0,
            "total_components": 0,
            "message": "Monitoring service not initialized",
        }

    report = await ctx.monitoring.collect_health_report()
    return report.model_dump(mode="json")
