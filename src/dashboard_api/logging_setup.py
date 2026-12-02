"""Logging configuration. Called once, from the application entry point (main.py).

Modules never configure logging themselves; they only call ``logging.getLogger(__name__)``.
"""

import json
import logging
import logging.config
from datetime import UTC, datetime

# Attributes every LogRecord has; anything else was passed through ``extra=`` and is added to JSON output.
_STANDARD_ATTRS = set(logging.LogRecord("", 0, "", 0, "", None, None).__dict__) | {"message", "asctime"}


class JsonFormatter(logging.Formatter):
    """Formats each record as one JSON object per line, for log collectors."""

    def format(self, record: logging.LogRecord) -> str:
        """Render a record as JSON.

        Args:
            record: The log record.

        Returns:
            A single-line JSON string with time, level, logger, message, extra fields and any exception.
        """
        payload: dict[str, object] = {
            "time": datetime.fromtimestamp(record.created, UTC).isoformat(timespec="milliseconds"),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        payload.update({k: v for k, v in record.__dict__.items() if k not in _STANDARD_ATTRS})
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level: str, fmt: str) -> None:
    """Configure the root logger and quieten noisy libraries.

    Args:
        level: Root log level name, e.g. ``INFO``.
        fmt: ``json`` or ``plain``.
    """
    formatter = (
        {"()": JsonFormatter}
        if fmt == "json"
        else {"format": "%(asctime)s %(levelname)-8s %(name)s: %(message)s", "datefmt": "%Y-%m-%dT%H:%M:%S"}
    )
    logging.config.dictConfig(
        {
            "version": 1,
            "disable_existing_loggers": False,
            "formatters": {"default": formatter},
            "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "default"}},
            "root": {"level": level, "handlers": ["console"]},
            "loggers": {
                # The connector logs every request at INFO; keep only its warnings.
                "databricks": {"level": "WARNING"},
                "urllib3": {"level": "WARNING"},
                # Request lines are logged by our own middleware without query strings (they can hold names).
                "uvicorn.access": {"level": "WARNING"},
            },
        }
    )
