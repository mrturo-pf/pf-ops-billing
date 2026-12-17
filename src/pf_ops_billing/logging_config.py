"""One JSON line per log record on stderr, for Cloud Logging."""

from __future__ import annotations

import json
import logging
from contextvars import ContextVar

LOGGER = "pf_ops_billing"

# The effective request ID, so deep callers (the BigQuery client) log it too.
current_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {"severity": record.levelname, "message": record.getMessage()}
        request_id = getattr(record, "request_id", None) or current_request_id.get()
        if request_id:
            entry["request_id"] = request_id
        return json.dumps(entry)


def configure_logging() -> None:
    """Attach one INFO stream handler to the service logger (idempotent)."""
    logger = logging.getLogger(LOGGER)
    if any(isinstance(h, logging.StreamHandler) for h in logger.handlers):
        return
    handler = logging.StreamHandler()
    handler.setFormatter(_JsonFormatter())
    logger.addHandler(handler)
    logger.setLevel(logging.INFO)
