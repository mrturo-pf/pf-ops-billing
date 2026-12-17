"""Review findings 2 and 7: one-day periods, DST end, negative rounding, query bound."""

from __future__ import annotations

import re
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any
from zoneinfo import ZoneInfo

from billing_support import (
    RID,
    SERVICE_A,
    TABLE,
    build_env,
    day_rows,
    html_of,
    make_row,
    pair,
    text_of,
    tot,
)

D = date
SANTIAGO = ZoneInfo("America/Santiago")
MISSING = re.compile(r"\d+ of \d+ days missing")


def blocks(text: str) -> dict[str, str]:
    """Split the plain-text email into sections keyed by their title line."""
    return {b.split("\n", 1)[0]: b for b in text.split("\n\n") if b.strip()}


def block(parts: dict[str, str], prefix: str) -> str:
    """Return the section whose title starts with ``prefix``."""
    found = [text for title, text in parts.items() if title.startswith(prefix)]
    assert len(found) == 1, (prefix, list(parts))
    return found[0]


def run(env: Any) -> dict[str, Any]:
    """POST and return the JSON of a 200."""
    response = env.post(headers={"X-Request-ID": RID})
    assert response.status_code == 200, response.text
    return response.json()


def sections_of(env: Any) -> tuple[dict[str, str], str]:
    """Return the text sections and the HTML of the single sent mail."""
    message = env.mailer.sent[0].message
    return blocks(text_of(message)), html_of(message)


def assert_not_complete_zero(section: str, page: str) -> None:
    """Assert a section with no data shows no bare 0 total."""
    assert not re.search(r"^Total \|  \| 0$", section, re.M)
    assert "<td>0</td>" not in page


# --- finding 2: one-day periods ---------------------------------------------


def test_one_day_week_to_date_with_the_monday_missing_is_noted() -> None:
    """R = Tue 2026-12-15: the week is Monday only, and Monday has no rows."""
    now = datetime(2026, 12, 15, 12, 0, tzinfo=UTC)
    exported = datetime(2026, 12, 15, 10, 0, tzinfo=UTC)
    rows: list[dict[str, Any]] = []
    for d in range(1, 14):
        rows += pair(D(2026, 12, d), "100", "20", exported)
    env = build_env(rows=rows, now=now)
    run(env)
    parts, page = sections_of(env)
    week = block(parts, "Week to date")
    assert "1 of 1 days missing" in week
    assert "1 of 1 days missing" in page
    assert_not_complete_zero(week, page)
    month = block(parts, "Month to date")
    assert "1 of 14 days missing" in month  # unchanged multi-day behaviour
    for daily in ("Latest settled day", "Yesterday"):
        assert not MISSING.search(block(parts, daily))


def test_one_day_month_to_date_with_the_first_missing_is_noted() -> None:
    """R = Wed 2026-12-02: the month is the 1st only, and the 1st has no rows."""
    now = datetime(2026, 12, 2, 12, 0, tzinfo=UTC)
    exported = datetime(2026, 12, 2, 10, 0, tzinfo=UTC)
    env = build_env(rows=pair(D(2026, 11, 30), "100", "20", exported), now=now)
    run(env)
    parts, page = sections_of(env)
    month = block(parts, "Month to date")
    assert "1 of 1 days missing" in month
    assert_not_complete_zero(month, page)
    week = block(parts, "Week to date")
    assert "1 of 2 days missing" in week
    for daily in ("Latest settled day", "Yesterday"):
        assert not MISSING.search(block(parts, daily))


# --- finding 7: DST end 2027-04-04 -------------------------------------------


def test_dst_end_day_is_25_hours_and_the_expected_instants() -> None:
    """Pin the instants: Sat 2027-04-03 runs 03:00Z to 04:00Z the next day."""
    start = datetime(2027, 4, 3, tzinfo=SANTIAGO).astimezone(UTC)
    end = datetime(2027, 4, 4, tzinfo=SANTIAGO).astimezone(UTC)
    assert start == datetime(2027, 4, 3, 3, 0, tzinfo=UTC)  # UTC-3 summer time
    assert end == datetime(2027, 4, 4, 4, 0, tzinfo=UTC)  # UTC-4 after the change
    assert end - start == timedelta(hours=25)
    assert end + timedelta(hours=24) == datetime(2027, 4, 5, 4, 0, tzinfo=UTC)


def test_day_before_a_dst_end_settles_after_24_elapsed_hours() -> None:
    """Apr 3 ends at 2027-04-04T04:00Z; it settles at 2027-04-05T04:00Z (not 03:00Z)."""
    now = datetime(2027, 4, 6, 12, 0, tzinfo=UTC)  # R = 2027-04-06
    amounts = {D(2027, 4, 3): "9000", D(2027, 4, 5): "1"}

    def alerts(watermark: datetime) -> int:
        rows = day_rows(amounts, watermark)
        thresholds = [tot("daily", "warning", 5000)]
        return run(build_env(rows=rows, thresholds=thresholds, now=now))["alerts"]

    assert alerts(datetime(2027, 4, 5, 3, 59, 59, tzinfo=UTC)) == 0
    assert alerts(datetime(2027, 4, 5, 4, 0, 0, tzinfo=UTC)) == 1


# --- finding 7: negative rounding --------------------------------------------


def test_whole_pesos_rounds_half_away_from_zero() -> None:
    """ROUND_HALF_UP is away from zero: -2.5 is -3, 2.5 is 3, -2.4 is -2."""
    from pf_ops_billing.report import whole_pesos

    assert whole_pesos(Decimal("-2.5")) == -3
    assert whole_pesos(Decimal("2.5")) == 3
    assert whole_pesos(Decimal("-2.4")) == -2
    assert whole_pesos(Decimal("-0.5")) == -1


def test_total_with_a_service_below_zero_rounds_each_figure_once() -> None:
    """Service A nets -2.5 (shown -3); the total 997.5 rounds up to 998."""
    rows = [
        make_row(D(2026, 12, 16), "-2.5"),
        make_row(
            D(2026, 12, 16), "1000", service_id="0123-4567-89AB", description="Other"
        ),
    ]
    thresholds = [tot("daily", "warning", 998)]
    env = build_env(rows=rows, thresholds=thresholds)
    body = run(env)
    page = html_of(env.mailer.sent[0].message)
    assert body["alerts"] == 1  # 998 is reached by the rounded total
    assert "<td>-3</td>" in page
    assert "<td>998</td>" in page
    assert SERVICE_A in page


def test_a_negative_total_is_shown_with_its_sign() -> None:
    """A lone service at -2.5 gives a -3 total, not 0 and not -2."""
    env = build_env(rows=[make_row(D(2026, 12, 16), "-2.5")])
    run(env)
    page = html_of(env.mailer.sent[0].message)
    assert page.count("<td>-3</td>") >= 2  # service row and total row
    assert "<td>-2</td>" not in page


# --- finding 7: partition-time bound -----------------------------------------


def test_partitiontime_is_only_a_lower_bound_with_a_margin() -> None:
    """``_PARTITIONTIME`` appears once, as ``>=``, with no upper bound."""
    from pf_ops_billing.report import build_query

    query = build_query(TABLE)
    uses = re.findall(r"_PARTITIONTIME\s*([<>=!]+|BETWEEN\b)", query, re.I)
    assert uses == [">="], uses
    predicate = re.search(r"_PARTITIONTIME[^\n]*", query)
    assert predicate is not None
    assert "@window_end" not in predicate.group(0)
    assert "<" not in predicate.group(0)
    margin = re.search(
        r"_PARTITIONTIME\s*>=\s*TIMESTAMP\(\s*DATE_SUB\(\s*@window_start\s*,"
        r"\s*INTERVAL\s+(\d+)\s+DAY",
        query,
    )
    assert margin is not None and int(margin.group(1)) >= 1
