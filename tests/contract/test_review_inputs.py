"""Review findings 3, 4 and 6: interval setting, body limits and the SMTP secret."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import pytest
from billing_support import RID, build_env, reason, smtp_payload

INTERVAL_ENV = "PF_OPS_BILLING_MIN_INTERVAL_SECONDS"
CHUNK = 1024
STREAMED_TOTAL = 10 * 1024 * 1024


# --- finding 3: interval setting ---------------------------------------------


@pytest.mark.parametrize("value", ["0", "-1", "nan", "inf", "abc", "0.5"])
def test_invalid_interval_setting_fails_the_build(value: str) -> None:
    """Non-finite, non-numeric, or below one second is a ``ValueError``."""
    from pf_ops_billing.api import min_interval_from_env

    with pytest.raises(ValueError):
        min_interval_from_env({INTERVAL_ENV: value})


@pytest.mark.parametrize(("value", "seconds"), [("1", 1), ("600", 600), ("3600", 3600)])
def test_valid_interval_setting_is_a_float(value: str, seconds: int) -> None:
    """Whole seconds from 1 up are accepted as a float."""
    from pf_ops_billing.api import min_interval_from_env

    result = min_interval_from_env({INTERVAL_ENV: value})
    assert isinstance(result, float)
    assert result == seconds


def test_interval_defaults_to_600_when_unset() -> None:
    """No variable means the 10-minute default."""
    from pf_ops_billing.api import min_interval_from_env

    result = min_interval_from_env({})
    assert isinstance(result, float)
    assert result == 600.0


# --- finding 4: body limits ---------------------------------------------------


async def call_asgi(
    app: Any, headers: list[tuple[bytes, bytes]], total: int
) -> tuple[int, dict[str, Any], int]:
    """POST to the app with a ``total``-byte body; return status, JSON, bytes read."""
    served = 0
    sent_start: dict[str, Any] = {}
    chunks: list[bytes] = []

    async def receive() -> dict[str, Any]:
        nonlocal served
        if served < total:
            size = min(CHUNK, total - served)
            served += size
            return {
                "type": "http.request",
                "body": b"x" * size,
                "more_body": served < total,
            }
        await asyncio.sleep(0)
        return {"type": "http.request", "body": b"", "more_body": False}

    async def send(message: dict[str, Any]) -> None:
        if message["type"] == "http.response.start":
            sent_start.update(message)
        elif message["type"] == "http.response.body":
            chunks.append(message.get("body", b""))

    scope = {
        "type": "http",
        "asgi": {"version": "3.0"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/reports/daily",
        "raw_path": b"/reports/daily",
        "root_path": "",
        "query_string": b"",
        "headers": headers,
        "server": ("test", 80),
        "client": ("test", 1),
    }
    await app(scope, receive, send)
    return sent_start["status"], json.loads(b"".join(chunks)), served


def asgi_headers(*extra: tuple[bytes, bytes]) -> list[tuple[bytes, bytes]]:
    """Return the request headers of an ASGI call."""
    return [(b"host", b"test"), (b"x-request-id", RID.encode()), *extra]


def test_oversized_content_length_is_rejected_without_reading_the_body() -> None:
    """``Content-Length`` above 2 is a 400 before any body byte is read."""
    env = build_env()
    headers = asgi_headers((b"content-length", str(STREAMED_TOTAL).encode()))
    status, body, served = asyncio.run(call_asgi(env.app, headers, STREAMED_TOTAL))
    assert status == 400
    assert body == {"detail": "body_not_allowed"}
    assert served == 0
    env.assert_no_side_effects()


def test_streamed_body_over_two_bytes_stops_after_the_first_chunk() -> None:
    """A chunked body above 2 bytes is a 400 and the rest is never consumed."""
    env = build_env()
    headers = asgi_headers((b"transfer-encoding", b"chunked"))
    status, body, served = asyncio.run(call_asgi(env.app, headers, STREAMED_TOTAL))
    assert status == 400
    assert body == {"detail": "body_not_allowed"}
    assert served <= CHUNK
    env.assert_no_side_effects()


def test_content_length_three_is_rejected() -> None:
    """The smallest oversized declared length is rejected."""
    env = build_env()
    response = env.post(content=b"abc")
    assert response.status_code == 400
    assert reason(response) == "body_not_allowed"
    env.assert_no_side_effects()


def test_streamed_request_body_is_rejected() -> None:
    """A generator body (chunked on the wire) larger than 2 bytes is rejected."""
    env = build_env()
    response = env.post(content=iter([b"[1,", b"2]"]))
    assert response.status_code == 400
    assert reason(response) == "body_not_allowed"
    env.assert_no_side_effects()


@pytest.mark.parametrize("body", [b"", b"{}"])
def test_empty_and_empty_object_bodies_still_pass(body: bytes) -> None:
    """The two allowed bodies are unchanged."""
    env = build_env()
    assert env.post(content=body).status_code == 200


# --- finding 6: whitespace-only SMTP fields ----------------------------------


@pytest.mark.parametrize("field", ["host", "username", "password", "from", "to"])
@pytest.mark.parametrize("blank", [" ", "   ", "\t", " \t "])
def test_whitespace_only_smtp_field_is_invalid(field: str, blank: str) -> None:
    """A whitespace-only value is 500 ``config_invalid`` and no email."""
    env = build_env(smtp=json.dumps(smtp_payload(**{field: blank})))
    response = env.post()
    assert response.status_code == 500, response.text
    assert reason(response) == "config_invalid"
    env.assert_no_email()
