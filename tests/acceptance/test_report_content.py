"""Acceptance: report content, money rules, labels and the settled-day rule."""

from __future__ import annotations

import html
import re
from datetime import UTC, date, datetime, timedelta
from typing import Any

import pytest
from billing_support import (
    KNOWN_THRESHOLDS,
    NOW_KNOWN,
    RID,
    SERVICE_A,
    SERVICE_B,
    W_KNOWN,
    amount_in,
    build_env,
    day_rows,
    html_of,
    known_day_rows,
    make_row,
    reason,
    svc,
    text_of,
    tot,
)

D = date


def run(env: Any) -> dict[str, Any]:
    """POST and return the JSON of a 200."""
    response = env.post(headers={"X-Request-ID": RID})
    assert response.status_code == 200, response.text
    return response.json()


# --- the known-day dataset (criterion 1) ------------------------------------


def test_known_day_response_is_exactly_counts_and_flags() -> None:
    """The documented counters for the known-day dataset."""
    env = build_env(thresholds=KNOWN_THRESHOLDS)
    assert run(env) == {
        "status": "sent",
        "report_date": "2026-12-17",
        "services": 2,
        "alerts": 4,
        "critical_alerts": 2,
        "missing_days": 1,
        "provisional_days": 2,
        "export_stale": 0,
    }
    assert len(env.mailer.sent) == 1


@pytest.mark.parametrize(
    "pesos",
    [
        3701,  # yesterday total
        3001,  # yesterday, Cloud Run (3000.50 rounds half up)
        700,  # yesterday, BigQuery
        1801,  # settled day total (1800.60)
        1500,  # settled day, Cloud Run
        300,  # settled day, BigQuery
        5751,  # week to date total
        4701,  # week to date, Cloud Run
        1050,  # week to date, BigQuery
        7191,  # month to date total
        5901,  # month to date, Cloud Run
        1290,  # month to date, BigQuery
    ],
)
def test_known_day_figures_are_whole_pesos(pesos: int) -> None:
    """Every period and service total appears as a rounded whole-peso figure."""
    env = build_env(thresholds=KNOWN_THRESHOLDS)
    run(env)
    assert amount_in(html_of(env.mailer.sent[0].message), pesos)


def test_known_day_html_never_shows_unrounded_amounts() -> None:
    """No decimals leak into the display."""
    env = build_env(thresholds=KNOWN_THRESHOLDS)
    run(env)
    page = html_of(env.mailer.sent[0].message)
    for raw in ("3000.5", "5900.9", "7191.35", "1800.6", "4700.9", "5751.35"):
        assert raw not in page


def test_known_day_labels_and_service_ids() -> None:
    """Provisional label, missing-day count, caveat, service names and IDs."""
    env = build_env(thresholds=KNOWN_THRESHOLDS)
    run(env)
    page = html_of(env.mailer.sent[0].message)
    low = page.lower()
    assert "provisional" in low
    assert "may change until the invoice closes" in low
    assert re.search(r"\b1 of 16 days missing\b", page)
    for name in ("Cloud Run", "BigQuery", SERVICE_A, SERVICE_B):
        assert name in page
    assert "missing (not yet exported)" not in low


def test_alert_section_lists_only_the_highest_crossed_threshold() -> None:
    """Lower crossed thresholds are neither listed nor counted."""
    env = build_env(thresholds=KNOWN_THRESHOLDS)
    run(env)
    page = html_of(env.mailer.sent[0].message)
    assert amount_in(page, 7000) and amount_in(page, 3700) and amount_in(page, 400)
    for hidden in (5000, 3000, 4000):
        assert not amount_in(page, hidden)


def test_plain_text_alternative_has_the_same_figures() -> None:
    """The plain-text part shows the month-to-date total."""
    env = build_env(thresholds=KNOWN_THRESHOLDS)
    run(env)
    assert amount_in(text_of(env.mailer.sent[0].message), 7191)


def test_critical_alert_prefixes_the_subject() -> None:
    """The known dataset has critical alerts."""
    env = build_env(thresholds=KNOWN_THRESHOLDS)
    run(env)
    assert env.mailer.sent[0].message["Subject"].startswith("[critical] [PF] ")


# --- rounding and money -----------------------------------------------------


def test_round_half_up_not_bankers() -> None:
    """2500.5 shows as 2501 and crosses a threshold of 2501."""
    env = build_env(
        rows=day_rows({D(2026, 12, 16): "2500.5"}),
        thresholds=[tot("monthly", "warning", 2501)],
    )
    body = run(env)
    assert body["alerts"] == 1
    assert amount_in(html_of(env.mailer.sent[0].message), 2501)


def test_figures_round_once_from_the_exact_sum() -> None:
    """Two days of 1249.745 sum to 2499.49 (not 1250 + 1250)."""
    rows = day_rows({D(2026, 12, 15): "1249.745", D(2026, 12, 16): "1249.745"})
    env = build_env(rows=rows, thresholds=[tot("monthly", "warning", 2500)])
    assert run(env)["alerts"] == 0
    assert amount_in(html_of(env.mailer.sent[0].message), 2499)


def test_exact_sum_just_above_the_half_peso_crosses() -> None:
    """Two days of 1249.755 sum to 2499.51, which rounds to 2500."""
    rows = day_rows({D(2026, 12, 15): "1249.755", D(2026, 12, 16): "1249.755"})
    env = build_env(rows=rows, thresholds=[tot("monthly", "warning", 2500)])
    assert run(env)["alerts"] == 1


def test_several_rows_of_one_service_and_day_are_summed() -> None:
    """Rows for the same service and day add up before rounding."""
    rows = [
        make_row(D(2026, 12, 16), "1000.25"),
        make_row(D(2026, 12, 16), "1000.25"),
        make_row(D(2026, 12, 16), "500.25"),
    ]
    env = build_env(rows=rows, thresholds=[tot("daily", "warning", 2501)])
    assert run(env)["alerts"] == 1


def test_negative_net_from_credits_is_kept() -> None:
    """Credits can make a service net negative; the total uses the net."""
    rows = [
        make_row(D(2026, 12, 16), "-100"),
        make_row(D(2026, 12, 16), "1500", service_id=SERVICE_B, description="BigQuery"),
    ]
    env = build_env(rows=rows, thresholds=[tot("daily", "warning", 1400)])
    assert run(env)["alerts"] == 1
    assert amount_in(html_of(env.mailer.sent[0].message), 1400)


# --- missing and provisional days (criterion 7) -----------------------------


def test_missing_yesterday_is_labelled_and_counted_not_zero() -> None:
    """With no rows for Y the report says missing and counts it."""
    rows = day_rows({D(2026, 12, d): "100" for d in range(1, 16)})
    env = build_env(rows=rows, thresholds=[tot("daily", "warning", 1)])
    body = run(env)
    page = html_of(env.mailer.sent[0].message).lower()
    assert "missing (not yet exported)" in page
    assert body["missing_days"] == 1
    assert body["provisional_days"] == 1
    assert body["alerts"] == 1  # only the settled day (100 >= 1); Y is not a zero alert


def test_no_settled_day_label_and_no_daily_alert_for_it() -> None:
    """Only Y exists: the settled-day figure is labelled, not shown as zero."""
    env = build_env(
        rows=day_rows({D(2026, 12, 16): "100"}),
        thresholds=[tot("daily", "warning", 1)],
    )
    body = run(env)
    page = html_of(env.mailer.sent[0].message).lower()
    assert "no settled day in the last 7 days" in page
    assert body["alerts"] == 1  # yesterday (provisional) only


def test_settled_day_exists_means_no_label() -> None:
    """The known dataset has a settled day, so the label is absent."""
    env = build_env()
    run(env)
    page = html_of(env.mailer.sent[0].message).lower()
    assert "no settled day" not in page


# --- settled-day rule, option C ---------------------------------------------

DAILY_5000 = [tot("daily", "warning", 5000)]


def settled_alerts(amounts: dict[date, str], watermark: datetime) -> int:
    """Alert count with a daily threshold of 5000 and the given watermark."""
    env = build_env(rows=day_rows(amounts, watermark), thresholds=DAILY_5000)
    return run(env)["alerts"]


def test_watermark_exactly_24h_after_the_day_ends_settles_it() -> None:
    """D = R-2 settles when W >= end of D + 24 h (equal counts)."""
    amounts = {D(2026, 12, 14): "4000", D(2026, 12, 15): "9000", D(2026, 12, 16): "100"}
    assert settled_alerts(amounts, datetime(2026, 12, 17, 3, 0, tzinfo=UTC)) == 1


def test_watermark_one_second_short_does_not_settle_the_day() -> None:
    """One second earlier, the previous day is the settled one."""
    amounts = {D(2026, 12, 14): "4000", D(2026, 12, 15): "9000", D(2026, 12, 16): "100"}
    early = datetime(2026, 12, 17, 2, 59, 59, tzinfo=UTC)
    assert settled_alerts(amounts, early) == 0


def test_yesterday_is_never_settled() -> None:
    """Y is provisional even with a very recent watermark."""
    env = build_env(
        rows=day_rows({D(2026, 12, 16): "9000"}, NOW_KNOWN),
        thresholds=DAILY_5000,
    )
    run(env)
    assert (
        "no settled day in the last 7 days"
        in html_of(env.mailer.sent[0].message).lower()
    )


def test_absent_day_is_skipped_even_when_the_watermark_is_high() -> None:
    """Backfill: R-2 has no rows, so the latest present settled day is used."""
    amounts = {D(2026, 12, 14): "9000", D(2026, 12, 16): "100"}
    assert settled_alerts(amounts, W_KNOWN) == 1


def test_window_lower_bound_is_r_minus_8_inclusive() -> None:
    """Dec 9 (R-8) can be the settled day."""
    assert settled_alerts({D(2026, 12, 9): "9000", D(2026, 12, 16): "1"}, W_KNOWN) == 1


def test_older_than_r_minus_8_is_not_a_settled_day() -> None:
    """Dec 8 (R-9) is outside the window: the label appears."""
    env = build_env(
        rows=day_rows({D(2026, 12, 8): "9000", D(2026, 12, 16): "1"}),
        thresholds=DAILY_5000,
    )
    assert run(env)["alerts"] == 0
    assert (
        "no settled day in the last 7 days"
        in html_of(env.mailer.sent[0].message).lower()
    )


def test_day_after_a_dst_start_uses_24_elapsed_hours() -> None:
    """Sep 5 ends at the 2026-09-06 DST jump; settling needs 24 elapsed hours."""
    now = datetime(2026, 9, 9, 12, 0, tzinfo=UTC)
    amounts = {D(2026, 9, 5): "9000", D(2026, 9, 8): "1"}

    def alerts(watermark: datetime) -> int:
        rows = day_rows(amounts, watermark)
        return run(build_env(rows=rows, thresholds=DAILY_5000, now=now))["alerts"]

    assert alerts(datetime(2026, 9, 7, 3, 59, 59, tzinfo=UTC)) == 0
    assert alerts(datetime(2026, 9, 7, 4, 0, 0, tzinfo=UTC)) == 1


# --- report date and periods ------------------------------------------------


@pytest.mark.parametrize(
    ("now", "report_date"),
    [
        (datetime(2026, 12, 17, 2, 59, 59, tzinfo=UTC), "2026-12-16"),
        (datetime(2026, 12, 17, 3, 0, 0, tzinfo=UTC), "2026-12-17"),
        (datetime(2026, 6, 17, 3, 59, 59, tzinfo=UTC), "2026-06-16"),
        (datetime(2026, 6, 17, 4, 0, 0, tzinfo=UTC), "2026-06-17"),
    ],
)
def test_report_date_is_the_santiago_date(now: datetime, report_date: str) -> None:
    """R is the date in America/Santiago, summer (-3) and winter (-4)."""
    yesterday = date.fromisoformat(report_date) - timedelta(days=1)
    env = build_env(
        rows=[make_row(yesterday, "1", exported=now - timedelta(hours=1))],
        now=now,
    )
    assert run(env)["report_date"] == report_date
    assert report_date in env.mailer.sent[0].message["Subject"]


def test_iso_week_across_a_month_boundary() -> None:
    """Y = Thu Oct 1: the week is Sep 28 to Oct 1, the month only Oct 1."""
    rows = day_rows(
        {
            D(2026, 9, 28): "1000",
            D(2026, 9, 29): "1000",
            D(2026, 9, 30): "1000",
            D(2026, 10, 1): "1000",
        },
        datetime(2026, 10, 2, 6, 0, tzinfo=UTC),
    )
    env = build_env(
        rows=rows,
        now=datetime(2026, 10, 2, 12, 0, tzinfo=UTC),
        thresholds=[tot("weekly", "warning", 3500), tot("monthly", "warning", 3500)],
    )
    assert run(env)["alerts"] == 1


def test_on_monday_the_full_previous_week_is_reported() -> None:
    """R = Mon Dec 14: the week is Dec 7 to Dec 13 and Dec 6 is excluded."""
    amounts = {D(2026, 12, d): "500" for d in range(6, 14)}
    rows = day_rows(amounts, datetime(2026, 12, 14, 6, 0, tzinfo=UTC))
    env = build_env(
        rows=rows,
        now=datetime(2026, 12, 14, 12, 0, tzinfo=UTC),
        thresholds=[tot("weekly", "warning", 3500), tot("weekly", "critical", 3600)],
    )
    body = run(env)
    assert (body["alerts"], body["critical_alerts"]) == (1, 0)


def test_on_the_first_the_full_previous_month_is_reported() -> None:
    """R = Dec 1: the month is November in full and Oct 31 is excluded."""
    amounts = {D(2026, 11, d): "100" for d in range(1, 31)}
    amounts[D(2026, 10, 31)] = "100"
    rows = day_rows(amounts, datetime(2026, 12, 1, 6, 0, tzinfo=UTC))
    env = build_env(
        rows=rows,
        now=datetime(2026, 12, 1, 12, 0, tzinfo=UTC),
        thresholds=[tot("monthly", "warning", 3000), tot("monthly", "critical", 3050)],
    )
    body = run(env)
    assert (body["alerts"], body["critical_alerts"]) == (1, 0)


# --- stale export -----------------------------------------------------------


def stale_env(watermark: datetime) -> Any:
    """Build an environment whose newest export row is at ``watermark``."""
    return build_env(rows=day_rows({D(2026, 12, 10): "100"}, watermark))


def test_export_older_than_48_hours_is_stale() -> None:
    """One second past 48 h: flag, banner with the last export date, subject marker."""
    env = stale_env(NOW_KNOWN - timedelta(hours=48, seconds=1))
    body = run(env)
    msg = env.mailer.sent[0].message
    assert body["export_stale"] == 1
    assert "2026-12-15" in html_of(msg)
    assert "stale" in msg["Subject"].lower()


def test_export_exactly_48_hours_old_is_not_stale() -> None:
    """The comparison is strict."""
    env = stale_env(NOW_KNOWN - timedelta(hours=48))
    body = run(env)
    assert body["export_stale"] == 0
    assert "stale" not in env.mailer.sent[0].message["Subject"].lower()


def test_stale_export_still_responds_200_and_sends() -> None:
    """A stale export is labelled, never an error."""
    env = stale_env(NOW_KNOWN - timedelta(days=30))
    assert env.post().status_code == 200
    assert len(env.mailer.sent) == 1


# --- HTML escaping ----------------------------------------------------------

EVIL_DESCRIPTION = '<script>alert("x")</script>&\''
EVIL_ID = '"><img src=x onerror=1>'


def test_every_dynamic_value_is_html_escaped() -> None:
    """Service descriptions and IDs from the export are escaped."""
    rows = [
        make_row(D(2026, 12, 16), "5000", description=EVIL_DESCRIPTION),
        make_row(
            D(2026, 12, 16),
            "10",
            service_id=EVIL_ID,
            description="Other",
        ),
    ]
    env = build_env(
        rows=rows,
        thresholds=[svc("daily", SERVICE_A, "critical", 1000)],
    )
    body = run(env)
    page = html_of(env.mailer.sent[0].message)
    assert body["alerts"] == 1
    assert "<script" not in page.lower()
    assert "<img" not in page.lower()
    assert html.escape(EVIL_DESCRIPTION) in page
    assert html.escape(EVIL_ID) in page
    assert page.count(html.escape(EVIL_DESCRIPTION)) >= 2  # table and alert section


# --- fail closed without email ----------------------------------------------


def test_report_is_not_sent_when_the_currency_is_wrong() -> None:
    """Criterion 5: loud failure, no mail."""
    rows = [*known_day_rows(), make_row(D(2026, 12, 3), "1", currency="USD")]
    env = build_env(rows=rows)
    response = env.post()
    assert response.status_code == 500
    assert reason(response) == "currency_mismatch"
    env.assert_no_email()
