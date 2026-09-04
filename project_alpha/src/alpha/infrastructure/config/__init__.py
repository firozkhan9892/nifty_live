"""Configuration loading and management for Project Alpha.

Usage:
    from alpha.infrastructure.config import load_config, AlphaConfig

    config = load_config()
    print(config.system.mode)
"""

from alpha.infrastructure.config.loader import load_config
from alpha.infrastructure.config.models import AlphaConfig

__all__ = ["load_config", "AlphaConfig"]
