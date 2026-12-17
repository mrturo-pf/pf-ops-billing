"""Acceptance: logs, errors and responses never carry amounts, secrets or tokens."""

from __future__ import annotations

import logging
from datetime import date
from typing import Any

import pytest
from billing_support import (
    PASSWORD,
    RECIPIENT,
    RID,
    SENDER,
    TOKEN,
    build_env,
    config_text,
    day_rows,
    make_row,
    tot,
)

AMOUNT = "8123456.5"  # shows as 8123457
THRESHOLD = 7341
HEADERS = {
    "X-Request-ID": RID,
    "Authorization": f"Bearer {TOKEN}",
    "X-Forwarded-Authorization": f"Bearer {TOKEN}",
    "X-PF-Principal": "scheduler-runner",
    "X-Custom-Probe": "hdr-SENTINEL-1",
}
FORBIDDEN = [
    "8123456",
    "8123457",
    "8,123,457",
    str(THRESHOLD),
    PASSWORD,
    RECIPIENT,
    SENDER,
    TOKEN,
    "Bearer",
    "hdr-SENTINEL-1",
]
LADDER = [
    tot("monthly", "warning", THRESHOLD),
    tot("monthly", "critical", 9000000),
]


# Stdlib LogRecord attributes (volatile numbers such as relativeCreated, created,
# msecs, thread, lineno); the formatter adds message and asctime.
STANDARD_ATTRS = frozenset(
    logging.LogRecord("x", 0, "x", 0, "x", (), None).__dict__
) | {"message", "asctime"}


def formatted(records: list[logging.LogRecord]) -> str:
    """Every record as the formatter and its non-stdlib attributes would show it."""
    formatter = logging.Formatter()
    return "\n".join(
        formatter.format(r)
        + repr({k: v for k, v in r.__dict__.items() if k not in STANDARD_ATTRS})
        for r in records
    )


def scenarios() -> dict[str, dict[str, Any]]:
    """Environment arguments for each outcome."""
    rows = day_rows({date(2026, 12, 16): AMOUNT})
    leaky = f"quota 8123456 pw {PASSWORD} to {RECIPIENT} token {TOKEN}"
    return {
        "success": {"rows": rows, "thresholds": LADDER},
        "currency": {
            "rows": [make_row(date(2026, 12, 16), AMOUNT, currency="USD")],
            "thresholds": LADDER,
        },
        "billing_error": {
            "rows": rows,
            "thresholds": LADDER,
            "billing_error": RuntimeError(leaky),
        },
        "mail_error": {
            "rows": rows,
            "thresholds": LADDER,
            "mail_error": RuntimeError(leaky),
        },
        "config_error": {
            "rows": rows,
            "thresholds": LADDER,
            "config_error": RuntimeError(leaky),
        },
        "smtp_error": {
            "rows": rows,
            "thresholds": LADDER,
            "smtp_error": RuntimeError(leaky),
        },
        "config_invalid": {
            "rows": rows,
            "config": config_text(
                [tot("monthly", "warning", THRESHOLD), tot("monthly", "warning", 7341)]
            ),
        },
        "bad_float_amount": {
            "rows": rows,
            "config": config_text([tot("monthly", "warning", "__AMT__")]).replace(
                '"__AMT__"', "7341.5"
            ),
        },
        "schema": {
            "rows": [{**make_row(date(2026, 12, 16), AMOUNT), "net_cost": 8123456.5}],
            "thresholds": LADDER,
        },
    }


@pytest.mark.parametrize("name", sorted(scenarios()))
def test_logs_responses_and_subject_have_no_secret_or_amount(
    name: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Nothing sensitive is in the logs, the response, or the email subject."""
    caplog.set_level(logging.DEBUG)
    env = build_env(**scenarios()[name])
    response = env.post(headers=HEADERS)
    visible = formatted(caplog.records) + response.text + str(dict(response.headers))
    for sent in env.mailer.sent:
        visible += sent.message["Subject"]
    for needle in FORBIDDEN:
        assert needle not in visible, f"{needle!r} leaked in scenario {name}"


@pytest.mark.parametrize(
    ("name", "code"),
    [
        ("currency", "currency_mismatch"),
        ("billing_error", "export_unavailable"),
        ("mail_error", "smtp_unavailable"),
        ("config_error", "config_unavailable"),
        ("smtp_error", "config_unavailable"),
        ("config_invalid", "config_invalid"),
        ("schema", "export_schema_invalid"),
    ],
)
def test_failures_log_only_the_reason_code(
    name: str, code: str, caplog: pytest.LogCaptureFixture
) -> None:
    """Each failure is logged with its reason code and the request ID."""
    caplog.set_level(logging.DEBUG)
    env = build_env(**scenarios()[name])
    env.post(headers=HEADERS)
    text = formatted(caplog.records)
    assert code in text
    assert any(getattr(r, "request_id", None) == RID for r in caplog.records)
    assert "Traceback" not in text


def test_success_log_carries_counts_not_amounts(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """A successful run logs, and the request ID is bound on it."""
    caplog.set_level(logging.DEBUG)
    env = build_env(**scenarios()["success"])
    assert env.post(headers=HEADERS).status_code == 200
    assert caplog.records
    assert any(getattr(r, "request_id", None) == RID for r in caplog.records)


def test_formatted_still_scans_extra_attributes_and_message(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The scan can still fail: extras, message and exception text are searched."""
    caplog.set_level(logging.DEBUG)
    logger = logging.getLogger("throwaway.no_leaks")
    logger.info("plain %s", "msg-7341", extra={"leak": "extra-7341"})
    try:
        raise ValueError("exc-7342")
    except ValueError:
        logger.exception("failed")
    text = formatted(caplog.records)
    assert "extra-7341" in text
    assert "msg-7341" in text
    assert "exc-7342" in text


def test_formatted_ignores_volatile_stdlib_attributes() -> None:
    """A stdlib number that happens to contain the threshold is not a leak."""
    record = logging.LogRecord("x", logging.INFO, "x", 7341, "msg", (), None)
    record.relativeCreated = 7341.5
    record.created = 7341.5
    record.thread = 7341
    assert str(THRESHOLD) not in formatted([record])


def test_rejected_request_logs_leak_nothing(caplog: pytest.LogCaptureFixture) -> None:
    """A rejected body and a too_soon call leak nothing either."""
    caplog.set_level(logging.DEBUG)
    env = build_env(**scenarios()["success"])
    env.post(headers=HEADERS, content=b'{"recipient": "owner-sentinel@example.test"}')
    env.post(headers=HEADERS)
    env.post(headers=HEADERS)
    visible = formatted(caplog.records)
    for needle in FORBIDDEN:
        assert needle not in visible
