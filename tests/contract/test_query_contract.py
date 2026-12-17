"""Contract: the BigQuery query, export failures, timeouts and the minimum interval."""

from __future__ import annotations

import logging
import re
from datetime import UTC, date, datetime
from typing import Any

import pytest
from billing_support import (
    GiB,
    RID,
    build_env,
    config_text,
    day_rows,
    known_day_rows,
    make_row,
    reason,
)


def query_of(env: Any) -> str:
    """Run the route once and return the single query text."""
    assert env.post().status_code == 200
    assert len(env.billing.calls) == 1
    return env.billing.calls[0]["query"]


def test_one_query_per_run_with_bounded_bytes_and_timeout() -> None:
    """One query, 1 GiB cap, 30 s timeout."""
    env = build_env()
    query_of(env)
    call = env.billing.calls[0]
    assert call["maximum_bytes_billed"] == GiB
    assert call["timeout_seconds"] == 30


def test_credits_use_a_correlated_subquery_cast_to_numeric() -> None:
    """Net cost casts per row and sums credits in a correlated subquery."""
    q = query_of(build_env())
    assert re.search(r"CAST\(\s*cost\s+AS\s+NUMERIC\s*\)", q, re.I)
    assert re.search(
        r"(IFNULL|COALESCE)\s*\(\s*\(\s*SELECT\s+SUM\(\s*CAST\(\s*\w+\.amount"
        r"\s+AS\s+NUMERIC\s*\)\s*\)\s+FROM\s+UNNEST\(\s*credits\s*\)",
        q,
        re.I,
    )


def test_query_never_joins_unnest_or_sums_floats() -> None:
    """No ``JOIN UNNEST``, no comma join, no uncast sum, a single UNNEST."""
    q = query_of(build_env())
    assert not re.search(r"JOIN\s+UNNEST", q, re.I)
    assert not re.search(r",\s*UNNEST\s*\(", q, re.I)
    assert not re.search(r"SUM\(\s*cost", q, re.I)
    assert len(re.findall(r"UNNEST\s*\(", q, re.I)) == 1


def test_query_filters_dates_and_partition_and_groups() -> None:
    """Santiago usage day, partition filter, bound parameters, no ``SELECT *``."""
    q = query_of(build_env())
    assert re.search(r"DATE\(\s*usage_start_time\s*,\s*['\"]America/Santiago['\"]", q)
    assert re.search(r"WHERE[\s\S]*_PARTITIONTIME", q, re.I)
    assert re.search(r"GROUP\s+BY", q, re.I)
    assert "@window_start" in q and "@window_end" in q
    assert "export_time" in q and "currency" in q
    assert "service.id" in q and "service.description" in q
    assert not re.search(r"SELECT\s+\*", q, re.I)
    assert "2026-12" not in q  # dates are bound parameters, never interpolated


def test_window_is_month_start_for_the_known_day() -> None:
    """Window start is min(month start, ISO Monday, R-8); end is R (exclusive)."""
    env = build_env()
    query_of(env)
    params = env.billing.calls[0]["parameters"]
    assert params["window_start"] == date(2026, 12, 1)
    assert params["window_end"] == date(2026, 12, 17)


def test_window_start_is_the_earliest_of_the_three_bounds() -> None:
    """On 2026-10-02: month start Oct 1, Monday Sep 28 and R-8 Sep 24 give Sep 24."""
    env = build_env(
        rows=day_rows({date(2026, 10, 1): "10"}),
        now=datetime(2026, 10, 2, 12, 0, tzinfo=UTC),
    )
    query_of(env)
    assert env.billing.calls[0]["parameters"]["window_start"] == date(2026, 9, 24)
    assert env.billing.calls[0]["parameters"]["window_end"] == date(2026, 10, 2)


def test_window_start_uses_the_previous_month_on_the_first() -> None:
    """On 2026-12-01 Y is Nov 30: the month starts Nov 1 (earliest bound)."""
    env = build_env(
        rows=day_rows({date(2026, 11, 30): "10"}),
        now=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
    )
    query_of(env)
    assert env.billing.calls[0]["parameters"]["window_start"] == date(2026, 11, 1)


# --- export failures --------------------------------------------------------


def test_non_clp_row_fails_closed() -> None:
    """A single non-CLP row is 500 ``currency_mismatch`` and no email."""
    rows = known_day_rows() + [make_row(date(2026, 12, 12), "5", currency="USD")]
    env = build_env(rows=rows)
    response = env.post()
    assert response.status_code == 500
    assert reason(response) == "currency_mismatch"
    env.assert_no_email()


@pytest.mark.parametrize("currency", ["USD", "clp", "", None, "CLP "])
def test_only_exact_clp_is_accepted(currency: Any) -> None:
    """Any other currency value is a mismatch."""
    env = build_env(rows=[make_row(date(2026, 12, 16), "5", currency=currency)])
    response = env.post()
    assert response.status_code == 500
    assert reason(response) in {"currency_mismatch", "export_schema_invalid"}
    env.assert_no_email()


def broken(mutation: str) -> list[dict[str, Any]]:
    """Build a one-row export with one defect."""
    row = make_row(date(2026, 12, 16), "5")
    if mutation == "missing_service_id":
        del row["service_id"]
    elif mutation == "missing_net_cost":
        del row["net_cost"]
    elif mutation == "float_net_cost":
        row["net_cost"] = 5.5
    elif mutation == "string_net_cost":
        row["net_cost"] = "5.5"
    elif mutation == "usage_day_string":
        row["usage_day"] = "2026-12-16"
    elif mutation == "naive_export_time":
        row["last_export_time"] = datetime(2026, 12, 17, 2, 0)
    elif mutation == "missing_export_time":
        del row["last_export_time"]
    return [row]


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_service_id",
        "missing_net_cost",
        "float_net_cost",
        "string_net_cost",
        "usage_day_string",
        "naive_export_time",
        "missing_export_time",
    ],
)
def test_unexpected_row_shape_is_a_schema_error(mutation: str) -> None:
    """Rows that break the assumed export schema are 500 ``export_schema_invalid``."""
    env = build_env(rows=broken(mutation))
    response = env.post()
    assert response.status_code == 500
    assert reason(response) == "export_schema_invalid"
    env.assert_no_email()


def test_query_failure_is_export_unavailable() -> None:
    """A client that raises (including the byte cap) is 503 ``export_unavailable``."""
    env = build_env(billing_error=RuntimeError("bytes over limit"))
    response = env.post()
    assert response.status_code == 503
    assert reason(response) == "export_unavailable"
    env.assert_no_email()


# --- timeouts and work budget ----------------------------------------------


def test_step_timeouts_are_parameter_10_query_30_smtp_20() -> None:
    """Each collaborator sees its own timeout."""
    env = build_env()
    assert env.post().status_code == 200
    assert env.config.timeouts == [10]
    assert env.billing.calls[0]["timeout_seconds"] == 30
    assert env.mailer.sent[0].timeout_seconds == 20


def test_remaining_budget_caps_the_later_timeouts() -> None:
    """With a 60 s work budget, a slow step shrinks the next timeouts."""
    env = build_env()
    env.config.on_call = lambda: env.clock.advance(seconds=55)
    assert env.post().status_code == 200
    assert 0 < env.billing.calls[0]["timeout_seconds"] <= 5
    assert 0 < env.mailer.sent[0].timeout_seconds <= 5


def test_slow_query_shrinks_the_smtp_timeout() -> None:
    """After a 45 s query only 15 s remain for the mail."""
    env = build_env()
    env.billing.on_call = lambda: env.clock.advance(seconds=45)
    assert env.post().status_code == 200
    assert 0 < env.mailer.sent[0].timeout_seconds <= 15


def test_exhausted_budget_sends_no_email() -> None:
    """When the budget is spent before the mail step, no mail is attempted."""
    env = build_env()
    env.billing.on_call = lambda: env.clock.advance(seconds=61)
    response = env.post()
    assert 500 <= response.status_code < 600
    assert isinstance(reason(response), str)
    env.assert_no_email()


# --- minimum interval -------------------------------------------------------


def test_second_call_inside_the_interval_is_too_soon() -> None:
    """Default 10 minutes: 9m59s later is 429 ``too_soon`` with no query, no mail."""
    env = build_env()
    assert env.post().status_code == 200
    queries, mails = len(env.billing.calls), len(env.mailer.sent)
    env.clock.advance(minutes=9, seconds=59)
    response = env.post(headers={"X-Request-ID": RID})
    assert response.status_code == 429
    assert reason(response) == "too_soon"
    assert response.headers["X-Request-ID"] == RID
    assert (len(env.billing.calls), len(env.mailer.sent)) == (queries, mails)


def test_call_after_the_interval_runs_again() -> None:
    """Exactly 10 minutes later the run works."""
    env = build_env()
    assert env.post().status_code == 200
    env.clock.advance(minutes=10)
    assert env.post().status_code == 200
    assert len(env.mailer.sent) == 2


def test_interval_comes_from_settings() -> None:
    """``min_interval_seconds`` overrides the default."""
    env = build_env(interval=60)
    assert env.post().status_code == 200
    env.clock.advance(seconds=59)
    assert env.post().status_code == 429
    env.clock.advance(seconds=1)
    assert env.post().status_code == 200


def test_too_soon_does_not_extend_the_interval() -> None:
    """A rejected call does not restart the interval."""
    env = build_env()
    assert env.post().status_code == 200
    env.clock.advance(minutes=6)
    assert env.post().status_code == 429
    env.clock.advance(minutes=4)
    assert env.post().status_code == 200


def test_failed_runs_do_not_start_the_interval() -> None:
    """A run that did no work (config error) does not block the next one."""
    env = build_env(config="{")
    assert env.post().status_code == 500
    env.config.text = None
    assert env.post().status_code == 500
    env.config.text = config_text()
    assert env.post().status_code == 200


def test_bad_requests_do_not_start_the_interval() -> None:
    """A rejected body does not start the interval."""
    env = build_env()
    assert env.post(content=b"[]").status_code == 400
    assert env.post().status_code == 200


def test_too_soon_is_counted_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    """The rejection is logged with its reason code."""
    env = build_env()
    env.post()
    caplog.clear()
    caplog.set_level(logging.DEBUG)
    env.post()
    assert any("too_soon" in repr(r.__dict__) for r in caplog.records)
