"""The calls of one step share its budget instead of each taking the full timeout."""

from __future__ import annotations

import base64
from datetime import date
from typing import Any

import pytest

from pf_ops_billing import deadline
from pf_ops_billing.bigquery_client import BigQueryClient
from pf_ops_billing.parameter_manager import ParameterManagerReader

LISTING = {
    "parameterVersions": [{"name": "p/v1", "createTime": "2026-12-01T00:00:00Z"}]
}


class Clock:
    """A settable monotonic clock."""

    def __init__(self) -> None:
        """Start at zero."""
        self.now = 0.0

    def __call__(self) -> float:
        """Return the current instant."""
        return self.now


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> Clock:
    """Replace the deadline module's monotonic clock."""
    fake = Clock()
    monkeypatch.setattr(deadline.time, "monotonic", fake)
    return fake


class Reply:
    """A fake HTTP response."""

    def __init__(self, body: dict[str, Any]) -> None:
        """Hold the body."""
        self.body = body

    def raise_for_status(self) -> None:
        """Accept every reply."""

    def json(self) -> dict[str, Any]:
        """Return the body."""
        return self.body


class Session:
    """A session whose first call takes ``spend`` seconds of the fake clock."""

    def __init__(self, clock: Clock, spend: float) -> None:
        """Keep the clock and the time each call consumes."""
        self.clock = clock
        self.spend = spend
        self.timeouts: list[float] = []

    def get(self, url: str, timeout: float) -> Reply:
        """Record the timeout, consume time, and serve the listing or the payload."""
        self.timeouts.append(timeout)
        self.clock.now += self.spend
        if url.endswith("/versions"):
            return Reply(LISTING)
        return Reply({"payload": {"data": base64.b64encode(b"{}").decode()}})


def test_second_http_call_gets_only_the_time_left(clock: Clock) -> None:
    """The version read receives the budget minus what the listing used."""
    session = Session(clock, spend=4)
    assert ParameterManagerReader(session, "p")(timeout_seconds=10) == "{}"
    assert session.timeouts == [10, 6]


def test_exhausted_budget_stops_before_the_second_http_call(clock: Clock) -> None:
    """No call starts once the budget is gone."""
    session = Session(clock, spend=10)
    with pytest.raises(TimeoutError):
        ParameterManagerReader(session, "p")(timeout_seconds=10)
    assert session.timeouts == [10]


class Job:
    """A fake query job that records the result timeout."""

    total_bytes_billed = 1

    def __init__(self, clock: Clock, spend: float) -> None:
        """Keep the clock and the time the query consumed."""
        self.clock = clock
        self.spend = spend
        self.result_timeout: float | None = None

    def result(self, timeout: float) -> list[Any]:
        """Record the timeout."""
        self.result_timeout = timeout
        return []


class Client:
    """A fake BigQuery client whose ``query`` consumes time."""

    def __init__(self, clock: Clock, spend: float) -> None:
        """Keep the clock and the time the query consumes."""
        self.clock = clock
        self.spend = spend
        self.job = Job(clock, spend)

    def query(self, query: str, job_config: Any, timeout: float) -> Job:
        """Consume time and return the job."""
        self.clock.now += self.spend
        return self.job


def test_result_gets_only_the_time_left(clock: Clock) -> None:
    """``result`` receives the budget minus the time ``query`` used."""
    client = Client(clock, spend=12)
    BigQueryClient(client).run_query(
        "q",
        parameters={"d": date(2026, 12, 1)},
        maximum_bytes_billed=1,
        timeout_seconds=30,
    )
    assert client.job.result_timeout == 18


def test_exhausted_budget_stops_before_result(clock: Clock) -> None:
    """No result wait starts once the budget is gone."""
    client = Client(clock, spend=30)
    with pytest.raises(TimeoutError):
        BigQueryClient(client).run_query(
            "q", parameters={}, maximum_bytes_billed=1, timeout_seconds=30
        )
    assert client.job.result_timeout is None
