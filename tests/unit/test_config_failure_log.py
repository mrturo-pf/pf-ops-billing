"""A failed configuration read logs the HTTP status, never the response body."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "contract"))

from billing_support import build_env  # noqa: E402


class HttpFailure(Exception):
    """A stand-in for ``requests.HTTPError``: it carries a ``response``."""

    def __init__(self, status: int) -> None:
        """Attach a response with the status and a body that must not be logged."""
        super().__init__("secret-body")
        self.response = type("R", (), {"status_code": status})()


def _messages(caplog: pytest.LogCaptureFixture) -> str:
    return " ".join(r.getMessage() for r in caplog.records)


def test_http_status_is_logged(caplog: pytest.LogCaptureFixture) -> None:
    """A 403 from Parameter Manager shows as ``status=403``."""
    caplog.set_level(logging.INFO)
    response = build_env(config_error=HttpFailure(403)).post()
    assert response.status_code == 503
    text = _messages(caplog)
    assert "config_read_failed error_type=HttpFailure status=403" in text
    assert "secret-body" not in text


def test_non_http_error_logs_no_status(caplog: pytest.LogCaptureFixture) -> None:
    """An error without a response logs ``status=None``."""
    caplog.set_level(logging.INFO)
    build_env(config_error=RuntimeError("boom")).post()
    assert "status=None" in _messages(caplog)
