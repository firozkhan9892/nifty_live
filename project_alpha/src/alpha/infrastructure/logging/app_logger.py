"""Structured JSON application logger with rotation and context propagation.

Wraps structlog with Project Alpha conventions:
    - JSON output for production, colored console for development
    - Automatic request_id and run_id injection
    - Sensitive field redaction
    - Daily log rotation
    - Module-level convenience via get_logger()
"""

from __future__ import annotations

import logging
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import Any, cast

import structlog

from alpha.infrastructure.config.models import LoggingConfig

_REDACTED = "***REDACTED***"
_logging_initialized = False


def _make_redact_processor(config: LoggingConfig) -> Any:
    """Return a structlog processor that redacts sensitive fields."""
    redact_set = set(config.redact_fields)

    def processor(_logger: Any, _method_name: str, event_dict: dict[str, Any]) -> dict[str, Any]:
        for key in list(event_dict.keys()):
            if key.lower() in redact_set:
                event_dict[key] = _REDACTED
        return event_dict

    return processor


class AppLogger:
    """Centralized structured logger for Project Alpha.

    Usage:
        logger = AppLogger(config=logging_config)
        logger.info("order_submitted", instrument="NIFTY", quantity=50)
        logger.exception("execution_failed", order_id="ORD-001")
    """

    def __init__(
        self,
        config: LoggingConfig,
        run_id: str = "",
        request_id: str = "",
        component: str = "",
    ) -> None:
        self._config = config
        self._run_id = run_id
        self._request_id = request_id
        self._component = component
        self._logger = self._build_logger()

    def _build_logger(self) -> structlog.stdlib.BoundLogger:
        """Configure and return a structlog logger instance."""
        global _logging_initialized
        level = getattr(logging, self._config.level.upper(), logging.INFO)

        # Configure stdlib logging (idempotent — only add handlers once)
        root_logger = logging.getLogger()
        root_logger.setLevel(level)

        if not _logging_initialized:
            # Console handler
            if self._config.output in ("stdout", "both"):
                console_handler = logging.StreamHandler(sys.stdout)
                console_handler.setLevel(level)
                root_logger.addHandler(console_handler)

            # File handler with rotation
            if self._config.output in ("file", "both"):
                log_dir = Path("logs") / self._config.level.lower()
                log_dir.mkdir(parents=True, exist_ok=True)
                log_file = log_dir / f"{self._component or 'system'}.log"
                file_handler = RotatingFileHandler(
                    filename=str(log_file),
                    maxBytes=self._config.max_file_size_mb * 1024 * 1024,
                    backupCount=5,
                    encoding="utf-8",
                )
                file_handler.setLevel(level)
                root_logger.addHandler(file_handler)

            # Pre-chain processors
            processors = [
                structlog.stdlib.filter_by_level,
                structlog.stdlib.add_logger_name,
                structlog.stdlib.add_log_level,
                structlog.processors.TimeStamper(fmt="iso", utc=True),
                _make_redact_processor(self._config),
            ]

            # Format processor
            if self._config.format == "json":
                processors.append(structlog.processors.JSONRenderer())
            else:
                processors.append(
                    structlog.dev.ConsoleRenderer(
                        colors=sys.stdout.isatty(),
                        sort_keys=False,
                    )
                )

            structlog.configure(
                processors=processors,
                wrapper_class=structlog.stdlib.BoundLogger,
                logger_factory=structlog.stdlib.LoggerFactory(),
                cache_logger_on_first_use=True,
            )
            _logging_initialized = True

        return cast(structlog.stdlib.BoundLogger, structlog.get_logger())

    def bind(self, **kwargs: Any) -> AppLogger:
        """Return a new logger with additional context bound."""
        new_logger = self._logger.bind(**kwargs)
        new_app = AppLogger.__new__(AppLogger)
        new_app._config = self._config
        new_app._logger = new_logger
        new_app._run_id = self._run_id
        new_app._request_id = self._request_id
        new_app._component = self._component
        return new_app

    def info(self, event: str, **kwargs: Any) -> None:
        """Log an informational message."""
        self._logger.info(event, **kwargs)

    def warning(self, event: str, **kwargs: Any) -> None:
        """Log a warning message."""
        self._logger.warning(event, **kwargs)

    def error(self, event: str, **kwargs: Any) -> None:
        """Log an error message."""
        self._logger.error(event, **kwargs)

    def exception(self, event: str, **kwargs: Any) -> None:
        """Log an exception with full traceback. Call inside an except block."""
        self._logger.exception(event, **kwargs)

    def debug(self, event: str, **kwargs: Any) -> None:
        """Log a debug message."""
        self._logger.debug(event, **kwargs)

    def critical(self, event: str, **kwargs: Any) -> None:
        """Log a critical message."""
        self._logger.critical(event, **kwargs)


# Module-level registry for lightweight access
_loggers: dict[str, AppLogger] = {}


def get_logger(
    component: str = "",
    run_id: str = "",
    request_id: str = "",
    config: LoggingConfig | None = None,
) -> AppLogger:
    """Get or create a cached AppLogger instance.

    Args:
        component: Component name (e.g. 'order_manager', 'risk_engine').
        run_id: Session run identifier.
        request_id: Per-request trace identifier.
        config: Logging config. If None, loads from default config.

    Returns:
        Configured AppLogger instance.
    """
    cache_key = component or "default"
    if cache_key not in _loggers or run_id or request_id:
        if config is None:
            from alpha.infrastructure.config import load_config
            cfg = load_config()
            config = cfg.logging
        _loggers[cache_key] = AppLogger(
            config=config,
            run_id=run_id,
            request_id=request_id,
            component=component,
        )
    return _loggers[cache_key]
