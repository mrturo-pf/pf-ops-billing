"""One JSON line per log record on stderr, for Cloud Logging."""

from __future__ import annotations

import json
import logging

LOGGER = "pf_ops_billing"


class _JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        entry = {"severity": record.levelname, "message": record.getMessage()}
        request_id = getattr(record, "request_id", None)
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
