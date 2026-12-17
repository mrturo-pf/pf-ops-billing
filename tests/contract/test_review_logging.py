"""Review finding 1: logs reach a real stream handler, as JSON, with the request ID.

Assumed interface: ``pf_ops_billing.logging_config.configure_logging()`` is idempotent
and installs exactly one JSON-line ``logging.StreamHandler`` at INFO on the
``pf_ops_billing`` logger (fields ``severity``, ``message`` and, when present,
``request_id``). ``pf_ops_billing.api`` calls it when it builds the production
``app``; ``create_app`` does not. No ``caplog``: the output is read from the
handler's own stream.
"""

from __future__ import annotations

import io
import json
import logging
import subprocess
import sys
from collections.abc import Iterator
from typing import Any

import pytest
from billing_support import (
    PASSWORD,
    RECIPIENT,
    RID,
    SENDER,
    TABLE,
    build_env,
)

LOGGER = "pf_ops_billing"
RID2 = "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"
# Figures and thresholds of the known-day dataset that must never be logged.
FORBIDDEN = (
    RECIPIENT,
    SENDER,
    PASSWORD,
    "smtp.example.test",
    TABLE,
    "3701",
    "5751",
    "7191",
    "4701",
    "3001",
    "1801",
    "99999",
    "9000",
    "7000",
    "5000",
    "3700",
    "4000",
)


def stream_handlers() -> list[logging.StreamHandler[Any]]:
    """Return the stream handlers installed on the service logger."""
    handlers = logging.getLogger(LOGGER).handlers
    return [h for h in handlers if isinstance(h, logging.StreamHandler)]


@pytest.fixture
def stream() -> Iterator[io.StringIO]:
    """Configure logging, then redirect its single handler into a buffer."""
    from pf_ops_billing.logging_config import configure_logging

    configure_logging()
    handlers = stream_handlers()
    assert len(handlers) == 1
    buffer = io.StringIO()
    previous = handlers[0].setStream(buffer)
    yield buffer
    handlers[0].setStream(previous)


def records(buffer: io.StringIO) -> list[dict[str, Any]]:
    """Parse every emitted line as one JSON object."""
    lines = [line for line in buffer.getvalue().splitlines() if line.strip()]
    return [json.loads(line) for line in lines]


def test_configure_logging_is_idempotent() -> None:
    """Repeated calls keep exactly one stream handler at INFO."""
    from pf_ops_billing.logging_config import configure_logging

    configure_logging()
    before = len(logging.getLogger(LOGGER).handlers)
    configure_logging()
    configure_logging()
    logger = logging.getLogger(LOGGER)
    assert len(logger.handlers) == before
    assert len(stream_handlers()) == 1
    assert logger.isEnabledFor(logging.INFO)
    assert stream_handlers()[0].level <= logging.INFO


def test_requests_emit_json_lines_with_the_request_id(stream: io.StringIO) -> None:
    """INFO events from a run and a rejection reach the stream with ``request_id``."""
    env = build_env()
    assert env.post(headers={"X-Request-ID": RID}).status_code == 200
    bad = env.client.post("/reports/daily?x=1", headers={"X-Request-ID": RID2})
    assert bad.status_code == 400
    events = records(stream)
    assert events, "nothing reached the stream handler"
    for event in events:
        assert {"severity", "message"} <= set(event)
        assert event["severity"] == "INFO"
    sent = [e for e in events if "report_sent" in e["message"]]
    rejected = [e for e in events if "query_not_allowed" in e["message"]]
    assert sent and sent[0]["request_id"] == RID
    assert rejected and rejected[0]["request_id"] == RID2


def test_log_lines_carry_no_amount_recipient_or_threshold(
    stream: io.StringIO,
) -> None:
    """The rendered output never contains money, addresses, secrets or thresholds."""
    from billing_support import KNOWN_THRESHOLDS

    env = build_env(thresholds=KNOWN_THRESHOLDS)
    assert env.post(headers={"X-Request-ID": RID}).status_code == 200
    assert env.post(headers={"X-Request-ID": RID2}).status_code == 429
    output = stream.getvalue()
    assert "report_sent" in output
    for secret in FORBIDDEN:
        assert secret not in output, secret


def test_create_app_does_not_configure_logging(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Only the production ``app`` build configures logging, never ``create_app``."""
    from pf_ops_billing import api, logging_config

    calls: list[int] = []

    def spy() -> None:
        calls.append(1)

    monkeypatch.setattr(logging_config, "configure_logging", spy)
    monkeypatch.setattr(api, "configure_logging", spy, raising=False)
    build_env()
    assert calls == []


def run_production_app(code: str) -> subprocess.CompletedProcess[str]:
    """Run ``code`` in a fresh interpreter that imports the production app."""
    return subprocess.run(  # noqa: S603 - fixed argv, test code only
        [sys.executable, "-c", code],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )


def test_importing_the_production_app_installs_one_stream_handler() -> None:
    """``api.py`` configures logging when it builds ``app``."""
    result = run_production_app(
        "import logging\n"
        "import pf_ops_billing.api\n"
        f"hs = [h for h in logging.getLogger('{LOGGER}').handlers"
        " if isinstance(h, logging.StreamHandler)]\n"
        "print(len(hs))\n"
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip().splitlines()[-1] == "1"


def test_production_app_logs_a_rejected_request_as_json() -> None:
    """The real app, with no test logging fixture, renders ``request_id`` as JSON."""
    result = run_production_app(
        "from fastapi.testclient import TestClient\n"
        "import pf_ops_billing.api as api\n"
        "client = TestClient(api.app)\n"
        f"r = client.post('/reports/daily?x=1', headers={{'X-Request-ID': '{RID}'}})\n"
        "assert r.status_code == 400\n"
    )
    assert result.returncode == 0, result.stderr
    lines = [
        line
        for line in (result.stdout + result.stderr).splitlines()
        if line.startswith("{")
    ]
    events = [json.loads(line) for line in lines]
    rejected = [e for e in events if "query_not_allowed" in e.get("message", "")]
    assert rejected, result.stdout + result.stderr
    assert rejected[0]["request_id"] == RID
    assert rejected[0]["severity"] == "INFO"
