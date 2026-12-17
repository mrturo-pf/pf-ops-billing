"""Review findings: interval arming, ``bigquery_done`` ID, unhashable thresholds.

Spec (IMP-056 recommendation, sections 4 and 5; owner-approved design change): the
minimum interval is armed when the email send is attempted (immediately before the
mailer is invoked), so a failed SMTP step and a successful run arm it; every failure
before the send (BigQuery, configuration, budget, rows) and every early rejection
leaves it unarmed, so a scheduler retry runs. The
``bigquery_done`` log line carries ``request_id``. A threshold ``period`` or
``severity`` that is a list or an object is ``config_invalid`` (500), never
``internal_error``.
"""

from __future__ import annotations

import io
import json
import logging
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from billing_support import (
    NOW_KNOWN,
    RID,
    Env,
    FakeClock,
    FakeMailer,
    FakeSmtpLoader,
    build_env,
    config_text,
    known_day_rows,
    make_row,
    reason,
    smtp_payload,
    tot,
)

INTERVAL = 600.0
LOGGER = "pf_ops_billing"
RID2 = "bbbbbbbb-cccc-4ddd-8eee-ffffffffffff"


class ExplodingRow(dict):  # type: ignore[type-arg]
    """A row whose access raises an error the service does not map."""

    def __getitem__(self, key: Any) -> Any:
        """Raise an unexpected error."""
        raise RuntimeError("boom")


def _advance_past_budget(env: Env) -> None:
    env.billing.on_call = lambda: env.clock.advance(seconds=61)


def _arm_check(env: Env, *, first_status: int, first_reason: str | None) -> None:
    """Run once, retry at once (429, no work), then retry after the interval."""
    first = env.post(headers={"X-Request-ID": RID})
    assert first.status_code == first_status, first.text
    if first_reason:
        assert reason(first) == first_reason
    assert len(env.billing.calls) == 1
    env.clock.advance(seconds=1)
    second = env.post(headers={"X-Request-ID": RID2})
    assert (second.status_code, reason(second)) == (429, "too_soon")
    assert len(env.billing.calls) == 1, "the retry queried again"
    env.clock.advance(seconds=INTERVAL + 1)
    env.mailer.error = None
    third = env.post(headers={"X-Request-ID": RID2})
    assert third.status_code == 200, third.text
    assert len(env.billing.calls) == 2


def test_failed_send_attempt_arms_the_interval() -> None:
    """The mail may have been delivered, so a failed SMTP step arms the interval."""
    env = build_env(interval=INTERVAL, mail_error=OSError("down"))
    _arm_check(env, first_status=503, first_reason="smtp_unavailable")
    assert len(env.mailer.sent) == 1, "only the run after the interval sent"


def test_successful_run_arms_the_interval() -> None:
    """A sent report blocks the next request for the interval."""
    env = build_env(interval=INTERVAL)
    _arm_check(env, first_status=200, first_reason=None)
    assert len(env.mailer.sent) == 2, "the 429 retry sent a second email"


def _heal_error(env: Env) -> None:
    env.billing.error = None


def _heal_rows(env: Env) -> None:
    env.billing.rows = known_day_rows()


def _heal_budget(env: Env) -> None:
    env.billing.on_call = None


def _budget_env() -> Env:
    env = build_env(interval=INTERVAL)
    _advance_past_budget(env)
    return env


# (case id, env builder, expected status, expected reason, heal step)
FAILED_BEFORE_SEND: list[
    tuple[str, Callable[[], Env], int, str, Callable[[Env], None]]
] = [
    (
        "export_unavailable",
        lambda: build_env(interval=INTERVAL, billing_error=RuntimeError("bq down")),
        503,
        "export_unavailable",
        _heal_error,
    ),
    (
        "export_schema_invalid",
        lambda: build_env(interval=INTERVAL, rows=[{"usage_day": None}]),
        500,
        "export_schema_invalid",
        _heal_rows,
    ),
    (
        "currency_mismatch",
        lambda: build_env(
            interval=INTERVAL,
            rows=[make_row(NOW_KNOWN.date(), "1.00", currency="USD")],
        ),
        500,
        "currency_mismatch",
        _heal_rows,
    ),
    (
        "work_budget_exceeded_before_send",
        _budget_env,
        503,
        "work_budget_exceeded",
        _heal_budget,
    ),
    (
        "internal_error_before_send",
        lambda: build_env(interval=INTERVAL, rows=[ExplodingRow()]),
        500,
        "internal_error",
        _heal_rows,
    ),
]


@pytest.mark.parametrize(
    ("make", "status", "code", "heal"),
    [case[1:] for case in FAILED_BEFORE_SEND],
    ids=[case[0] for case in FAILED_BEFORE_SEND],
)
def test_failure_before_the_send_does_not_arm_the_interval(
    make: Callable[[], Env], status: int, code: str, heal: Callable[[Env], None]
) -> None:
    """A transient failure before the email lets an immediate retry run again."""
    env = make()
    first = env.post(headers={"X-Request-ID": RID})
    assert (first.status_code, reason(first)) == (status, code)
    assert len(env.billing.calls) == 1
    env.assert_no_email()
    heal(env)
    env.clock.advance(seconds=1)
    second = env.post(headers={"X-Request-ID": RID2})
    assert second.status_code == 200, second.text
    assert len(env.billing.calls) == 2, "the retry did not query again"
    assert len(env.mailer.sent) == 1


def _fix_config(env: Env) -> None:
    env.config.error = None
    env.config.text = config_text()
    env.smtp.error = None
    env.smtp.text = json.dumps(smtp_payload())


def _arm_bad_config_invalid(env: Env) -> Any:
    env.config.text = "not json"
    return env.post(headers={"X-Request-ID": RID})


def _arm_bad_smtp_invalid(env: Env) -> Any:
    env.smtp.text = "not json"
    return env.post(headers={"X-Request-ID": RID})


def _arm_config_unreadable(env: Env) -> Any:
    env.config.error = RuntimeError("denied")
    return env.post(headers={"X-Request-ID": RID})


def _arm_config_missing(env: Env) -> Any:
    env.config.text = None
    return env.post(headers={"X-Request-ID": RID})


def _arm_smtp_missing(env: Env) -> Any:
    env.smtp.text = None
    return env.post(headers={"X-Request-ID": RID})


def _arm_body(env: Env) -> Any:
    return env.post(content=b'{"x":1}', headers={"X-Request-ID": RID})


def _arm_query_string(env: Env) -> Any:
    return env.client.post("/reports/daily?x=1", headers={"X-Request-ID": RID})


def _arm_bad_request_id(env: Env) -> Any:
    return env.post(headers={"X-Request-ID": "not-a-uuid"})


NOT_ARMING: list[tuple[str, Callable[[Env], Any], int]] = [
    ("config_invalid", _arm_bad_config_invalid, 500),
    ("config_invalid_smtp", _arm_bad_smtp_invalid, 500),
    ("config_unavailable_config_read_error", _arm_config_unreadable, 503),
    ("config_unavailable_smtp_secret_missing", _arm_smtp_missing, 503),
    ("config_invalid_config_text_none", _arm_config_missing, 500),
    ("body_not_allowed", _arm_body, 400),
    ("query_not_allowed", _arm_query_string, 400),
    ("request_id_malformed", _arm_bad_request_id, 400),
]


@pytest.mark.parametrize(
    ("rejecting", "status"),
    [case[1:] for case in NOT_ARMING],
    ids=[case[0] for case in NOT_ARMING],
)
def test_early_rejection_or_config_failure_does_not_arm_the_interval(
    rejecting: Callable[[Env], Any], status: int
) -> None:
    """A request that never reached the send leaves the next valid request free."""
    env = build_env(interval=INTERVAL)
    first = rejecting(env)
    assert first.status_code == status
    assert env.billing.calls == []
    _fix_config(env)
    env.clock.advance(seconds=1)
    second = env.post(headers={"X-Request-ID": RID2})
    assert second.status_code == 200, second.text
    assert len(env.billing.calls) == 1


# ---------------------------------------------------------------- bigquery_done


class _Job:
    total_bytes_billed = 10485760

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self._rows = rows

    def result(self, *, timeout: float) -> list[dict[str, Any]]:
        return self._rows


class _BqClient:
    def query(self, query: str, *, job_config: Any, timeout: float) -> _Job:
        return _Job(known_day_rows())


@pytest.fixture
def stream() -> Iterator[io.StringIO]:
    """Configure logging and redirect its single handler into a buffer."""
    from pf_ops_billing.logging_config import configure_logging

    configure_logging()
    handlers = [
        h
        for h in logging.getLogger(LOGGER).handlers
        if isinstance(h, logging.StreamHandler)
    ]
    assert len(handlers) == 1
    buffer = io.StringIO()
    previous = handlers[0].setStream(buffer)
    yield buffer
    handlers[0].setStream(previous)


def test_bigquery_done_log_line_carries_the_request_id(stream: io.StringIO) -> None:
    """The production BigQuery client logs ``bigquery_done`` with the request ID."""
    from fastapi.testclient import TestClient

    from pf_ops_billing.api import create_app
    from pf_ops_billing.bigquery_client import BigQueryClient

    clock = FakeClock(NOW_KNOWN)
    app = create_app(
        billing_client=BigQueryClient(client=_BqClient()),
        mailer=FakeMailer(None),
        clock=clock,
        config_loader=lambda *, timeout_seconds: config_text(),
        smtp_loader=FakeSmtpLoader(json.dumps(smtp_payload()), None),
    )
    client = TestClient(app, raise_server_exceptions=False)
    response = client.post("/reports/daily", headers={"X-Request-ID": RID})
    assert response.status_code == 200
    events = [json.loads(x) for x in stream.getvalue().splitlines() if x.strip()]
    done = [e for e in events if "bigquery_done" in e["message"]]
    assert done, "bigquery_done was not logged"
    assert done[0].get("request_id") == RID


# ------------------------------------------------- unhashable threshold members

UNHASHABLE = [[], ["daily"], {}, {"a": 1}]


@pytest.mark.parametrize("field", ["period", "severity"])
@pytest.mark.parametrize("bad", UNHASHABLE, ids=["list0", "list1", "obj0", "obj1"])
def test_unhashable_period_or_severity_is_config_invalid(field: str, bad: Any) -> None:
    """A list or object period or severity is ``config_invalid``, not a crash."""
    item = tot("daily", "warning", 100)
    item[field] = bad
    env = build_env(thresholds=[item])
    response = env.post(headers={"X-Request-ID": RID})
    assert (response.status_code, reason(response)) == (500, "config_invalid")
    env.assert_no_side_effects()
