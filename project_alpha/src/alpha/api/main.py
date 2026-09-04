"""FastAPI application factory.

Creates the ASGI application with middleware, routes, and lifespan events.
"""

from __future__ import annotations

import logging
from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from alpha.api.routes import (
    dashboard,
    health,
    performance,
    portfolio,
    risk,
    signals,
    status,
    trades,
)
from alpha.cli.bootstrap import BootstrapContext, initialize_application
from alpha.infrastructure.config.loader import load_config

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncGenerator[None, None]:
    """Initialize application components on startup."""
    config = load_config()
    ctx: BootstrapContext = initialize_application(config)
    app.state.bootstrap_context = ctx
    logger.info("API server started — bootstrap context initialized")
    yield
    logger.info("API server shutting down")


def create_app() -> FastAPI:
    """Create and configure the FastAPI application."""
    app = FastAPI(
        title="Project Alpha API",
        description="REST API for Project Alpha quantitative trading platform",
        version="1.0.0",
        lifespan=lifespan,
    )

    # CORS middleware — allow all origins for development
    app.add_middleware(
        CORSMiddleware,
        allow_origins=["*"],
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    # Include route modules
    app.include_router(status.router, prefix="/api/v1", tags=["status"])
    app.include_router(health.router, prefix="/api/v1", tags=["health"])
    app.include_router(dashboard.router, prefix="/api/v1", tags=["dashboard"])
    app.include_router(signals.router, prefix="/api/v1", tags=["signals"])
    app.include_router(portfolio.router, prefix="/api/v1", tags=["portfolio"])
    app.include_router(trades.router, prefix="/api/v1", tags=["trades"])
    app.include_router(performance.router, prefix="/api/v1", tags=["performance"])
    app.include_router(risk.router, prefix="/api/v1", tags=["risk"])

    return app
