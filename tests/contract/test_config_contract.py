"""Contract: strict, fail-closed configuration (Parameter Manager and SMTP secret)."""

from __future__ import annotations

import json
from typing import Any

import pytest
from billing_support import (
    SERVICE_A,
    SERVICE_B,
    TABLE,
    build_env,
    config_payload,
    config_text,
    reason,
    smtp_payload,
    svc,
    threshold,
    tot,
)


def run(env: Any) -> Any:
    """POST the route."""
    return env.post()


def assert_config_invalid(env: Any, response: Any) -> None:
    """500 ``config_invalid``, no query, no email."""
    assert response.status_code == 500, response.text
    assert reason(response) == "config_invalid"
    env.assert_no_side_effects()


def raw_with_amount(literal: str) -> str:
    """Build a valid payload text whose single amount is the raw ``literal``."""
    text = config_text([tot("monthly", "warning", "__AMT__")])
    return text.replace('"__AMT__"', literal)


def test_valid_configuration_is_accepted() -> None:
    """The baseline payload runs."""
    env = build_env()
    assert run(env).status_code == 200


# --- Parameter Manager payload ---------------------------------------------

INVALID_TEXTS = {
    "blank": "   ",
    "not_json": "not json",
    "truncated": "{",
    "array": "[]",
    "null": "null",
    "missing_thresholds": json.dumps(
        {k: v for k, v in config_payload().items() if k != "thresholds"}
    ),
    "missing_export_table": json.dumps(
        {k: v for k, v in config_payload().items() if k != "export_table"}
    ),
    "missing_currency": json.dumps(
        {k: v for k, v in config_payload().items() if k != "currency"}
    ),
    "missing_schema_version": json.dumps(
        {k: v for k, v in config_payload().items() if k != "schema_version"}
    ),
    "unknown_top_key": config_text(extra=1),
    "unknown_threshold_key": config_text(
        [{**tot("monthly", "warning", 10), "note": "x"}]
    ),
    "schema_version_2": config_text(schema_version=2),
    "schema_version_string": config_text(schema_version="1"),
    "schema_version_true": config_text(schema_version=True),
    "currency_usd": config_text(currency="USD"),
    "currency_lower": config_text(currency="clp"),
    "thresholds_empty": config_text([]),
    "thresholds_object": config_text({"a": 1}),  # type: ignore[arg-type]
    "threshold_not_object": config_text([5]),  # type: ignore[list-item]
    "bad_period": config_text([tot("hourly", "warning", 10)]),
    "period_case": config_text([tot("Daily", "warning", 10)]),
    "missing_period": config_text(
        [{"scope": "total", "severity": "warning", "amount_clp": 10}]
    ),
    "bad_severity": config_text([tot("daily", "info", 10)]),
    "severity_case": config_text([tot("daily", "Warning", 10)]),
    "bad_scope_total_case": config_text([threshold("daily", "Total", "warning", 10)]),
    "scope_empty_service": config_text([threshold("daily", "service:", "warning", 10)]),
    "scope_non_hex": config_text(
        [threshold("daily", "service:ZZZZ-ZZZZ-ZZZZ", "warning", 10)]
    ),
    "scope_short": config_text(
        [threshold("daily", "service:A1B2-C3D4", "warning", 10)]
    ),
    "scope_trailing_space": config_text(
        [threshold("daily", f"service:{SERVICE_A} ", "warning", 10)]
    ),
    "amount_zero": config_text([tot("daily", "warning", 0)]),
    "amount_negative": config_text([tot("daily", "warning", -1)]),
    "amount_string": config_text([tot("daily", "warning", "2500")]),
    "amount_true": config_text([tot("daily", "warning", True)]),
    "amount_null": config_text([tot("daily", "warning", None)]),
    "amount_over_cap": config_text([tot("daily", "warning", 10**12 + 1)]),
    "amount_float": raw_with_amount("2500.5"),
    "amount_float_integral": raw_with_amount("2500.0"),
    "amount_exponent": raw_with_amount("1e3"),
    "amount_nan": raw_with_amount("NaN"),
    "amount_infinity": raw_with_amount("Infinity"),
    "amount_neg_infinity": raw_with_amount("-Infinity"),
    "duplicate_same_severity": config_text(
        [tot("daily", "warning", 100), tot("daily", "warning", 100)]
    ),
    "duplicate_other_severity": config_text(
        [tot("daily", "warning", 100), tot("daily", "critical", 100)]
    ),
    "warning_above_critical": config_text(
        [tot("daily", "warning", 6000), tot("daily", "critical", 5000)]
    ),
    "warning_above_one_of_many_criticals": config_text(
        [
            tot("daily", "warning", 100),
            tot("daily", "warning", 7000),
            tot("daily", "critical", 5000),
            tot("daily", "critical", 9000),
        ]
    ),
    "duplicate_top_level_key": config_text().replace(
        '"schema_version": 1', '"schema_version": 1, "schema_version": 1'
    ),
    "duplicate_threshold_key": config_text(
        [tot("daily", "warning", "__AMT__")]
    ).replace('"__AMT__"', '10, "amount_clp": 11'),
}


@pytest.mark.parametrize("name", sorted(INVALID_TEXTS))
def test_invalid_payload_fails_closed(name: str) -> None:
    """Each invalid payload gives 500 ``config_invalid`` and no email."""
    env = build_env(config=INVALID_TEXTS[name])
    assert_config_invalid(env, run(env))


def test_no_enabled_version_is_config_invalid() -> None:
    """The reader returning ``None`` (zero enabled versions) is invalid."""
    env = build_env(config=None)
    assert_config_invalid(env, run(env))


def test_unreadable_parameter_is_unavailable() -> None:
    """A reader that raises is 503 ``config_unavailable`` with no email."""
    env = build_env(config_error=RuntimeError("boom"))
    response = run(env)
    assert response.status_code == 503
    assert reason(response) == "config_unavailable"
    env.assert_no_side_effects()


@pytest.mark.parametrize(
    "thresholds",
    [
        [tot("daily", "warning", 1)],
        [tot("daily", "warning", 10**12)],
        [tot("daily", "warning", 100), tot("daily", "critical", 101)],
        [
            tot("weekly", "warning", 6000),
            svc("weekly", SERVICE_A, "critical", 5000),
            svc("daily", SERVICE_B, "warning", 100),
        ],
        [tot("daily", "warning", 100), tot("weekly", "warning", 100)],
    ],
)
def test_valid_edge_payloads_are_accepted(thresholds: list[dict[str, Any]]) -> None:
    """Boundary amounts and independent (period, scope) ladders are valid."""
    assert run(build_env(thresholds=thresholds)).status_code == 200


def test_no_cap_on_the_number_of_thresholds() -> None:
    """Hundreds of thresholds are accepted (no 200 cap)."""
    thresholds = [tot("monthly", "warning", 1000 * i) for i in range(1, 250)]
    thresholds.append(tot("monthly", "critical", 250000))
    assert run(build_env(thresholds=thresholds)).status_code == 200


def test_the_owner_example_ladder_is_accepted() -> None:
    """The brief's example ladder is valid as given."""
    warnings = [2500, 5000, 7500]
    criticals = [10000, 15000, 20000, 25000, 30000, 35000, 40000, 45000, 50000]
    criticals += [60000, 70000, 80000, 90000, 100000]
    thresholds = [tot("monthly", "warning", a) for a in warnings]
    thresholds += [tot("monthly", "critical", a) for a in criticals]
    assert run(build_env(thresholds=thresholds)).status_code == 200


# --- export_table -----------------------------------------------------------


@pytest.mark.parametrize(
    "table",
    [
        TABLE,
        "abcde1.d.t",
        "pf-proj-12345.Billing_Export_1.Tbl_2",
        "a" + "b" * 28 + "c.d.t",
    ],
)
def test_valid_export_tables_are_accepted(table: str) -> None:
    """Well-formed project, dataset and table names run."""
    env = build_env(config=config_text(export_table=table))
    assert run(env).status_code == 200


@pytest.mark.parametrize(
    "table",
    [
        "",
        "ds.tbl",
        "proj.ds",
        "pf-proj-12345.ds.tbl.extra",
        "PF-PROJ-12345.ds.tbl",
        "abcd.ds.tbl",
        "1abcde.ds.tbl",
        "abcde-.ds.tbl",
        "a" + "b" * 29 + "c.ds.tbl",
        "pf-proj-12345.my-dataset.tbl",
        "pf-proj-12345.ds.my-table",
        "pf-proj-12345.ds.tbl`; DROP TABLE x; --",
        "pf-proj-12345.ds.tbl`",
        "`pf-proj-12345`.ds.tbl",
        "pf-proj-12345.ds.tbl ",
        "pf-proj-12345.ds.t b",
        "pf-proj-12345..tbl",
        "pf-proj-12345.ds.tbl\n",
        "pf-proj-12345.d" + "s" * 1024 + ".tbl",
        "pf-proj-12345.ds." + "t" * 1025,
    ],
)
def test_invalid_export_tables_fail_closed(table: str) -> None:
    """Anything outside the strict pattern is ``config_invalid``."""
    env = build_env(config=config_text(export_table=table))
    assert_config_invalid(env, run(env))


def test_export_table_is_used_only_inside_backticks() -> None:
    """The validated table appears quoted in the query text."""
    env = build_env()
    run(env)
    assert f"`{TABLE}`" in env.billing.calls[0]["query"]


# --- SMTP secret ------------------------------------------------------------


def test_missing_smtp_secret_is_unavailable() -> None:
    """No secret: 503 ``config_unavailable`` and no email."""
    env = build_env(smtp=None)
    response = run(env)
    assert response.status_code == 503
    assert reason(response) == "config_unavailable"
    env.assert_no_email()


def test_unreadable_smtp_secret_is_unavailable() -> None:
    """A secret reader that raises is 503 ``config_unavailable``."""
    env = build_env(smtp_error=RuntimeError("denied"))
    response = run(env)
    assert response.status_code == 503
    assert reason(response) == "config_unavailable"
    env.assert_no_email()


@pytest.mark.parametrize(
    "text",
    [
        " ",
        "{",
        "[]",
        json.dumps({k: v for k, v in smtp_payload().items() if k != "password"}),
        json.dumps({k: v for k, v in smtp_payload().items() if k != "to"}),
        json.dumps({k: v for k, v in smtp_payload().items() if k != "host"}),
        json.dumps(smtp_payload(port="587")),
        json.dumps(smtp_payload(port=True)),
        json.dumps(smtp_payload(port=0)),
        json.dumps(smtp_payload(to="a@example.test,b@example.test")),
        json.dumps(smtp_payload(to="a@example.test\nBcc: b@example.test")),
        json.dumps(smtp_payload(**{"from": "a@example.test\r\nBcc: b@example.test"})),
        json.dumps(smtp_payload(to="")),
    ],
)
def test_malformed_smtp_secret_is_invalid(text: str) -> None:
    """A malformed secret is 500 ``config_invalid`` and no email."""
    env = build_env(smtp=text)
    response = run(env)
    assert response.status_code == 500, response.text
    assert reason(response) == "config_invalid"
    env.assert_no_email()
