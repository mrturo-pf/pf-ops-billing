"""Contract: the HTTP surface (route, methods, body, query, health, X-Request-ID)."""

from __future__ import annotations

import logging
import re
import uuid

import pytest
from billing_support import RID, build_env, reason

ROUTE = "/reports/daily"
UUID4 = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$"
)


def test_app_is_importable_as_module_attribute() -> None:
    """``pf_ops_billing.api:app`` exists and is a FastAPI application."""
    from fastapi import FastAPI

    from pf_ops_billing.api import app

    assert isinstance(app, FastAPI)


def test_post_without_body_succeeds() -> None:
    """An empty body is accepted."""
    env = build_env()
    assert env.post().status_code == 200
    assert len(env.mailer.sent) == 1


def test_post_with_empty_object_succeeds() -> None:
    """The exact body ``{}`` is accepted."""
    env = build_env()
    response = env.post(content=b"{}", headers={"content-type": "application/json"})
    assert response.status_code == 200


@pytest.mark.parametrize(
    "body",
    [
        b'{"report_date": "2026-12-01"}',
        b'{"recipient": "someone@example.test"}',
        b'{"a": 1}',
        b"[]",
        b"null",
        b'"x"',
        b"0",
        b"not json",
    ],
)
def test_other_bodies_are_rejected(body: bytes) -> None:
    """Any body other than empty or ``{}`` is a 400 with no side effect."""
    env = build_env()
    response = env.post(content=body, headers={"content-type": "application/json"})
    assert response.status_code == 400
    assert reason(response) == "body_not_allowed"
    env.assert_no_side_effects()


@pytest.mark.parametrize(
    "query", ["?x=1", "?report_date=2026-12-01", "?recipient=a%40example.test"]
)
def test_query_strings_are_rejected(query: str) -> None:
    """A non-empty query string is a 400 with no side effect."""
    env = build_env()
    response = env.client.post(ROUTE + query)
    assert response.status_code == 400
    assert isinstance(reason(response), str)
    env.assert_no_side_effects()


@pytest.mark.parametrize("method", ["GET", "PUT", "DELETE", "PATCH", "OPTIONS", "HEAD"])
def test_other_methods_are_rejected(method: str) -> None:
    """Only POST is allowed on the route."""
    env = build_env()
    response = env.client.request(method, ROUTE)
    assert response.status_code == 405
    env.assert_no_side_effects()


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/reports",
        "/reports/daily/",
        "/reports/daily/extra",
        "/reports/weekly",
        "/billing/reports/daily",
        "/health/",
        "/docs",
        "/redoc",
        "/openapi.json",
    ],
)
@pytest.mark.parametrize("method", ["GET", "POST"])
def test_other_paths_are_not_found(path: str, method: str) -> None:
    """Every other path is a 404 (no redirect, no docs), with no side effect."""
    env = build_env()
    response = env.client.request(method, path)
    assert response.status_code == 404
    env.assert_no_side_effects()


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
def test_health_accepts_only_get(method: str) -> None:
    """``/health`` rejects other methods."""
    assert build_env().client.request(method, "/health").status_code == 405


def test_health_reports_service_and_uptime() -> None:
    """``GET /health`` returns exactly status, service and uptime_seconds."""
    env = build_env()
    env.clock.advance(seconds=90)
    response = env.client.get("/health")
    body = response.json()
    assert response.status_code == 200
    assert set(body) == {"status", "service", "uptime_seconds"}
    assert body["status"] == "ok"
    assert body["service"] == "pf-ops-billing"
    assert isinstance(body["uptime_seconds"], int | float)
    assert not isinstance(body["uptime_seconds"], bool)
    assert body["uptime_seconds"] >= 0
    env.assert_no_side_effects()


def test_no_decision_is_made_on_trusted_context_headers() -> None:
    """The backend works with or without X-PF-* headers (IAM alone, section 6a)."""
    env = build_env(interval=0)
    assert env.post().status_code == 200
    spoofed = {"X-PF-Principal-Type": "user", "X-PF-Principal": "nobody"}
    assert env.post(headers=spoofed).status_code == 200


def test_success_response_has_only_counts_and_flags() -> None:
    """The 200 body has exactly the documented keys and integer counters."""
    body = build_env().post().json()
    assert set(body) == {
        "status",
        "report_date",
        "services",
        "alerts",
        "critical_alerts",
        "missing_days",
        "provisional_days",
        "export_stale",
    }
    assert body["status"] == "sent"
    for key in (
        "services",
        "alerts",
        "critical_alerts",
        "missing_days",
        "provisional_days",
        "export_stale",
    ):
        assert isinstance(body[key], int)
        assert not isinstance(body[key], bool)


# --- X-Request-ID -----------------------------------------------------------


def test_valid_request_id_is_preserved_and_echoed() -> None:
    """A valid UUIDv4 is echoed unchanged."""
    response = build_env().post(headers={"X-Request-ID": RID})
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == RID


def test_uppercase_request_id_is_normalized() -> None:
    """A valid uppercase UUIDv4 is normalized to lowercase."""
    response = build_env().post(headers={"X-Request-ID": RID.upper()})
    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == RID


def test_missing_request_id_is_generated() -> None:
    """A request without the header gets a generated canonical UUIDv4."""
    response = build_env().post()
    value = response.headers["X-Request-ID"]
    assert UUID4.match(value)
    assert str(uuid.UUID(value)) == value


def test_generated_request_ids_differ() -> None:
    """Two requests without the header get different IDs."""
    env = build_env(interval=0)
    first = env.post().headers["X-Request-ID"]
    second = env.post().headers["X-Request-ID"]
    assert first != second


@pytest.mark.parametrize(
    "bad",
    [
        "not-a-uuid",
        RID.replace("-", ""),
        "6ba7b810-9dad-11d1-80b4-00c04fd430c8",
        "00000000-0000-0000-0000-000000000000",
        "aaaaaaaa-bbbb-4ccc-cddd-eeeeeeeeeeee",
        "{" + RID + "}",
        "urn:uuid:" + RID,
        RID + "0" * 100,
        "a" * 5000,
    ],
)
@pytest.mark.parametrize("target", ["post", "health"])
def test_malformed_or_oversized_request_id_is_rejected(bad: str, target: str) -> None:
    """Malformed and oversized IDs are a 400 with no side effect."""
    env = build_env()
    headers = {"X-Request-ID": bad}
    if target == "post":
        response = env.post(headers=headers)
    else:
        response = env.client.get("/health", headers=headers)
    assert response.status_code == 400
    assert reason(response) == "request_id_malformed"
    assert UUID4.match(response.headers["X-Request-ID"])
    env.assert_no_side_effects()


def test_duplicate_request_id_headers_are_rejected() -> None:
    """Two X-Request-ID headers are a 400, even when both are valid."""
    env = build_env()
    other = "bbbbbbbb-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    response = env.client.post(
        ROUTE, headers=[("X-Request-ID", RID), ("X-Request-ID", other)]
    )
    assert response.status_code == 400
    assert reason(response) == "request_id_malformed"
    env.assert_no_side_effects()


def test_request_id_is_echoed_on_error_responses() -> None:
    """404, 405, 400 and 500 responses echo the effective ID."""
    env = build_env(config="{")
    headers = {"X-Request-ID": RID}
    assert env.client.get("/nope", headers=headers).headers["X-Request-ID"] == RID
    assert env.client.get(ROUTE, headers=headers).headers["X-Request-ID"] == RID
    bad = env.post(content=b"[]", headers=headers)
    assert bad.status_code == 400 and bad.headers["X-Request-ID"] == RID
    failed = env.post(headers=headers)
    assert failed.status_code == 500 and failed.headers["X-Request-ID"] == RID


def test_request_id_is_bound_in_logs(caplog: pytest.LogCaptureFixture) -> None:
    """A log record of the request carries ``request_id``."""
    caplog.set_level(logging.DEBUG)
    build_env().post(headers={"X-Request-ID": RID.upper()})
    assert any(getattr(r, "request_id", None) == RID for r in caplog.records)


def test_generated_request_id_is_bound_in_logs(
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The generated ID is the one logged and echoed."""
    caplog.set_level(logging.DEBUG)
    response = build_env().post()
    effective = response.headers["X-Request-ID"]
    assert any(getattr(r, "request_id", None) == effective for r in caplog.records)
