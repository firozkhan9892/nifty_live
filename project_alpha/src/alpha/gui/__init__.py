"""Project Alpha GUI — Setup Wizard for Version 1.0.

This package must not import ``setup_wizard.main`` eagerly: doing so
puts the module in ``sys.modules`` ahead of ``python -m`` execution and
breaks startup. Use a lazy ``__getattr__`` so ``from alpha.gui import
SetupWizardApp`` still works without a top-level import.
"""

from __future__ import annotations

__all__ = ["SetupWizardApp"]


def __getattr__(name: str):
    if name == "SetupWizardApp":
        from .setup_wizard.main import SetupWizardApp

        return SetupWizardApp
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
