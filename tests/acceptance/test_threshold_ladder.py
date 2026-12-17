"""Acceptance: the threshold ladder (criterion 4), boundaries and highest-only."""

from __future__ import annotations

from datetime import date
from typing import Any

import pytest
from billing_support import (
    RID,
    SERVICE_A,
    SERVICE_B,
    SERVICE_C,
    amount_in,
    build_env,
    day_rows,
    html_of,
    make_row,
    svc,
    tot,
)

LADDER = [
    *[tot("monthly", "warning", a) for a in (2500, 5000, 7500)],
    *[tot("monthly", "critical", a) for a in (10000, 15000)],
]
Y = date(2026, 12, 16)


def counts(value: str, thresholds: list[dict[str, Any]] = LADDER) -> tuple[int, int]:
    """(alerts, critical_alerts) for a month whose only spend is ``value`` on Y."""
    env = build_env(rows=day_rows({Y: value}), thresholds=thresholds)
    response = env.post(headers={"X-Request-ID": RID})
    assert response.status_code == 200, response.text
    body = response.json()
    return body["alerts"], body["critical_alerts"]


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("0", (0, 0)),
        ("2499", (0, 0)),
        ("2499.49", (0, 0)),
        ("2499.5", (1, 0)),
        ("2500", (1, 0)),
        ("2501", (1, 0)),
        ("4999", (1, 0)),
        ("5000", (1, 0)),
        ("7499.49", (1, 0)),
        ("7500", (1, 0)),
        ("9999", (1, 0)),
        ("9999.49", (1, 0)),
        ("9999.5", (1, 1)),
        ("10000", (1, 1)),
        ("14999", (1, 1)),
        ("15000", (1, 1)),
        ("999999", (1, 1)),
    ],
)
def test_boundaries_and_highest_only(value: str, expected: tuple[int, int]) -> None:
    """Equal crosses (``>=``), one peso below does not; one alert per ladder."""
    assert counts(value) == expected


def test_only_the_highest_crossed_threshold_is_shown() -> None:
    """At 9999 the 7500 warning is listed; 5000 and 2500 are not."""
    env = build_env(rows=day_rows({Y: "9999"}), thresholds=LADDER)
    env.post(headers={"X-Request-ID": RID})
    page = html_of(env.mailer.sent[0].message)
    assert amount_in(page, 7500)
    assert not amount_in(page, 5000)
    assert not amount_in(page, 2500)
    assert not amount_in(page, 10000)


def test_no_cap_on_thresholds_in_evaluation() -> None:
    """A ladder of 250 thresholds evaluates and reports the highest one."""
    ladder = [tot("monthly", "warning", 1000 * i) for i in range(1, 250)]
    ladder.append(tot("monthly", "critical", 250000))
    assert counts("249500", ladder) == (1, 0)
    assert counts("250000", ladder) == (1, 1)


def test_one_alert_per_period_and_scope() -> None:
    """Each (period, scope) reports its own highest crossed threshold."""
    thresholds = [
        tot("monthly", "warning", 1000),
        tot("monthly", "warning", 1100),
        svc("monthly", SERVICE_A, "critical", 500),
        svc("monthly", SERVICE_A, "critical", 800),
        svc("monthly", SERVICE_B, "warning", 100),
        svc("monthly", SERVICE_B, "warning", 300),
        tot("weekly", "warning", 1100),
    ]
    rows = [
        make_row(Y, "800"),
        make_row(Y, "300", service_id=SERVICE_B, description="BigQuery"),
    ]
    env = build_env(rows=rows, thresholds=thresholds)
    body = env.post().json()
    assert body["services"] == 2
    assert (body["alerts"], body["critical_alerts"]) == (4, 1)


def test_a_service_scope_without_rows_is_not_crossed() -> None:
    """A scope for a service with no rows in the period is ignored."""
    thresholds = [
        tot("monthly", "warning", 1),
        svc("monthly", SERVICE_C, "critical", 1),
    ]
    assert counts("100", thresholds) == (1, 0)


def test_period_instances_are_independent() -> None:
    """Weekly and monthly are separate instances of the same total."""
    thresholds = [tot("weekly", "warning", 100), tot("monthly", "critical", 100)]
    assert counts("100", thresholds) == (2, 1)


def test_daily_applies_to_settled_day_and_yesterday() -> None:
    """With a settled day and a provisional yesterday both can alert."""
    rows = day_rows({date(2026, 12, 14): "500", Y: "600"})
    env = build_env(rows=rows, thresholds=[tot("daily", "warning", 500)])
    assert env.post().json()["alerts"] == 2


def test_provisional_daily_alert_is_labelled() -> None:
    """A daily alert on the provisional yesterday carries the label."""
    thresholds = [tot("daily", "warning", 500)]
    env = build_env(rows=day_rows({Y: "600"}), thresholds=thresholds)
    env.post()
    assert "provisional" in html_of(env.mailer.sent[0].message).lower()


def test_thresholds_apply_to_the_rounded_figure() -> None:
    """The email figure and the alert always agree (2499.49 shows as 2499)."""
    env = build_env(rows=day_rows({Y: "2499.49"}), thresholds=LADDER)
    env.post()
    page = html_of(env.mailer.sent[0].message)
    assert amount_in(page, 2499)
    assert not amount_in(page, 2500)
