"""Service thresholds that match no export rows are counted in the log, not hidden."""

from __future__ import annotations

import logging
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "contract"))

from billing_support import (  # noqa: E402
    KNOWN_THRESHOLDS,
    SERVICE_A,
    build_env,
    svc,
    tot,
)


def _sent_line(caplog: pytest.LogCaptureFixture) -> str:
    return next(
        r.getMessage()
        for r in caplog.records
        if r.getMessage().startswith("report_sent")
    )


def test_known_thresholds_all_match(caplog: pytest.LogCaptureFixture) -> None:
    """Every service scope of the known dataset has rows."""
    caplog.set_level(logging.INFO)
    assert build_env().post().status_code == 200
    assert "unmatched_thresholds=0" in _sent_line(caplog)


def test_unknown_service_scope_is_counted_once(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A mistyped service ID counts once, whatever its ladder size."""
    caplog.set_level(logging.INFO)
    ghost = "FFFF-FFFF-FFFF"
    thresholds = [
        *KNOWN_THRESHOLDS,
        svc("weekly", ghost, "warning", 100),
        svc("monthly", ghost, "critical", 200),
        tot("weekly", "warning", 100),
    ]
    assert build_env(thresholds=thresholds).post().status_code == 200
    line = _sent_line(caplog)
    assert "unmatched_thresholds=1" in line
    assert ghost not in line and SERVICE_A not in line
