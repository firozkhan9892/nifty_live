"""FastAPI dependency injection helpers."""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Request

from alpha.cli.bootstrap import BootstrapContext


def get_bootstrap_context(request: Request) -> BootstrapContext:
    """Extract BootstrapContext from app state."""
    return request.app.state.bootstrap_context


BootstrapDep = Annotated[BootstrapContext, Depends(get_bootstrap_context)]
