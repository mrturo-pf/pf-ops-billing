"""Shared fakes and builders for the IMP-056 contract and acceptance tests.

Assumed interface (the implementer builds exactly this):

``pf_ops_billing.api`` exposes ``app`` and ``create_app(*, billing_client, mailer,
clock, config_loader, smtp_loader, min_interval_seconds=600)``.

- ``billing_client.run_query(query, *, parameters, maximum_bytes_billed,
  timeout_seconds)`` returns an iterable of mappings with the keys ``usage_day``
  (``date``), ``service_id``, ``service_description``, ``currency``, ``net_cost``
  (``Decimal``) and ``last_export_time`` (aware ``datetime``); it raises on failure.
- ``mailer.send(message, *, config, timeout_seconds)`` takes an
  ``email.message.EmailMessage`` and the parsed SMTP mapping; it raises on failure.
- ``clock()`` returns an aware ``datetime``.
- ``config_loader(*, timeout_seconds)`` returns the Parameter Manager payload text,
  ``None`` when no enabled version exists, or raises when it is unreadable.
- ``smtp_loader()`` returns the SMTP secret JSON text, or ``None`` when missing.

The application is imported lazily so that every test fails on its own while the
module is absent.
"""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from email.message import EmailMessage
from typing import Any

SERVICE_A = "A1B2-C3D4-E5F6"
SERVICE_B = "0123-4567-89AB"
SERVICE_C = "FFFF-EEEE-DDDD"
TABLE = "pf-proj-12345.billing_export.gcp_billing_export_v1_TEST"
PASSWORD = "pw-SENTINEL-9f3a"
RECIPIENT = "owner-sentinel@example.test"
SENDER = "reports-sentinel@example.test"
TOKEN = "tok-SENTINEL-77"
RID = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
GiB = 1024**3

NOW_KNOWN = datetime(2026, 12, 17, 4, 30, tzinfo=UTC)
W_KNOWN = datetime(2026, 12, 17, 2, 0, tzinfo=UTC)
Y_KNOWN = date(2026, 12, 16)


class FakeClock:
    """A settable clock."""

    def __init__(self, now: datetime) -> None:
        """Start at ``now``."""
        self.now = now

    def __call__(self) -> datetime:
        """Return the current fake time."""
        return self.now

    def advance(self, **kwargs: float) -> None:
        """Move the clock forward."""
        self.now += timedelta(**kwargs)


class FakeBilling:
    """A billing-query client that records every call."""

    def __init__(self, rows: Iterable[Mapping[str, Any]], error: Exception | None):
        """Hold the rows to return or the error to raise."""
        self.rows = list(rows)
        self.error = error
        self.calls: list[dict[str, Any]] = []
        self.on_call: Callable[[], None] | None = None

    def run_query(
        self,
        query: str,
        *,
        parameters: Mapping[str, Any],
        maximum_bytes_billed: int,
        timeout_seconds: float,
    ) -> list[Mapping[str, Any]]:
        """Record the call, then return the rows or raise."""
        self.calls.append(
            {
                "query": query,
                "parameters": dict(parameters),
                "maximum_bytes_billed": maximum_bytes_billed,
                "timeout_seconds": timeout_seconds,
            }
        )
        if self.on_call:
            self.on_call()
        if self.error:
            raise self.error
        return list(self.rows)


@dataclass
class Sent:
    """One mail handed to the fake mailer."""

    message: EmailMessage
    config: Mapping[str, Any]
    timeout_seconds: float


class FakeMailer:
    """A mailer that records every message."""

    def __init__(self, error: Exception | None) -> None:
        """Hold the error to raise, if any."""
        self.error = error
        self.sent: list[Sent] = []
        self.on_call: Callable[[], None] | None = None

    def send(
        self,
        message: EmailMessage,
        *,
        config: Mapping[str, Any],
        timeout_seconds: float,
    ) -> None:
        """Record the message, then raise when an error is configured."""
        if self.on_call:
            self.on_call()
        if self.error:
            raise self.error
        self.sent.append(Sent(message, dict(config), timeout_seconds))


class FakeConfigLoader:
    """A Parameter Manager reader double."""

    def __init__(self, text: str | None, error: Exception | None) -> None:
        """Hold the payload or the error to raise."""
        self.text = text
        self.error = error
        self.timeouts: list[float] = []
        self.on_call: Callable[[], None] | None = None

    def __call__(self, *, timeout_seconds: float) -> str | None:
        """Return the payload, ``None``, or raise."""
        self.timeouts.append(timeout_seconds)
        if self.on_call:
            self.on_call()
        if self.error:
            raise self.error
        return self.text


class FakeSmtpLoader:
    """A secret reader double for the SMTP secret."""

    def __init__(self, text: str | None, error: Exception | None) -> None:
        """Hold the secret text or the error to raise."""
        self.text = text
        self.error = error

    def __call__(self) -> str | None:
        """Return the secret text, ``None``, or raise."""
        if self.error:
            raise self.error
        return self.text


@dataclass
class Env:
    """An application wired to fakes."""

    client: Any
    billing: FakeBilling
    mailer: FakeMailer
    clock: FakeClock
    config: FakeConfigLoader
    smtp: FakeSmtpLoader
    app: Any = field(default=None)

    def post(self, **kwargs: Any) -> Any:
        """Call the daily-report route."""
        return self.client.post("/reports/daily", **kwargs)

    def assert_no_side_effects(self) -> None:
        """Assert no query ran and no email was sent."""
        assert self.billing.calls == []
        assert self.mailer.sent == []

    def assert_no_email(self) -> None:
        """Assert no email was sent."""
        assert self.mailer.sent == []


def make_row(
    day: date,
    net: str | Decimal,
    *,
    service_id: str = SERVICE_A,
    description: str = "Cloud Run",
    currency: str = "CLP",
    exported: datetime = W_KNOWN,
) -> dict[str, Any]:
    """Build one export row (already grouped by day and service)."""
    return {
        "usage_day": day,
        "service_id": service_id,
        "service_description": description,
        "currency": currency,
        "net_cost": Decimal(str(net)),
        "last_export_time": exported,
    }


def pair(day: date, a: str, b: str, exported: datetime = W_KNOWN) -> list[dict]:
    """Rows for services A (Cloud Run) and B (BigQuery) on one day."""
    return [
        make_row(day, a, exported=exported),
        make_row(
            day, b, service_id=SERVICE_B, description="BigQuery", exported=exported
        ),
    ]


def day_rows(
    amounts: Mapping[date, str], exported: datetime = W_KNOWN
) -> list[dict[str, Any]]:
    """One service-A row per day."""
    return [make_row(d, v, exported=exported) for d, v in amounts.items()]


def known_day_rows() -> list[dict[str, Any]]:
    """Return the known-day dataset (expected figures: acceptance tests)."""
    rows: list[dict[str, Any]] = []
    for d in range(1, 14):
        if d != 10:
            rows += pair(date(2026, 12, d), "100.00", "20.00")
    rows += pair(date(2026, 12, 14), "1500.40", "300.20")
    rows += pair(date(2026, 12, 15), "200.00", "50.00")
    rows += pair(date(2026, 12, 16), "3000.50", "700.25")
    return rows


def threshold(period: str, scope: str, severity: str, amount: Any) -> dict[str, Any]:
    """One threshold object."""
    return {
        "period": period,
        "scope": scope,
        "severity": severity,
        "amount_clp": amount,
    }


def tot(period: str, severity: str, amount: Any) -> dict[str, Any]:
    """Build a threshold on the ``total`` scope."""
    return threshold(period, "total", severity, amount)


def svc(period: str, service_id: str, severity: str, amount: Any) -> dict[str, Any]:
    """Build a threshold on one service scope."""
    return threshold(period, f"service:{service_id}", severity, amount)


KNOWN_THRESHOLDS = [
    tot("monthly", "warning", 5000),
    tot("monthly", "warning", 7000),
    tot("monthly", "critical", 9000),
    tot("daily", "warning", 3000),
    tot("daily", "critical", 3700),
    svc("weekly", SERVICE_A, "warning", 4000),
    svc("weekly", SERVICE_A, "critical", 4701),
    svc("daily", SERVICE_B, "warning", 400),
    svc("monthly", SERVICE_B, "critical", 99999),
]


def config_payload(
    thresholds: list[dict[str, Any]] | None = None, **overrides: Any
) -> dict[str, Any]:
    """Build a valid Parameter Manager payload, with optional overrides."""
    payload: dict[str, Any] = {
        "schema_version": 1,
        "export_table": TABLE,
        "currency": "CLP",
        "thresholds": thresholds
        if thresholds is not None
        else [tot("monthly", "warning", 999999999)],
    }
    payload.update(overrides)
    return payload


def config_text(thresholds: list[dict[str, Any]] | None = None, **ov: Any) -> str:
    """Return the JSON text of a valid payload."""
    return json.dumps(config_payload(thresholds, **ov))


def smtp_payload(**overrides: Any) -> dict[str, Any]:
    """Build a valid SMTP secret payload."""
    payload = {
        "host": "smtp.example.test",
        "port": 587,
        "username": "mailer-user",
        "password": PASSWORD,
        "from": SENDER,
        "to": RECIPIENT,
    }
    payload.update(overrides)
    return payload


def build_env(
    *,
    rows: Iterable[Mapping[str, Any]] | None = None,
    thresholds: list[dict[str, Any]] | None = None,
    config: str | None = "",
    smtp: str | None = "",
    now: datetime = NOW_KNOWN,
    interval: float | None = None,
    billing_error: Exception | None = None,
    mail_error: Exception | None = None,
    config_error: Exception | None = None,
    smtp_error: Exception | None = None,
) -> Env:
    """Wire the application to fakes; ``config=""`` means a valid payload."""
    from fastapi.testclient import TestClient

    from pf_ops_billing.api import create_app

    billing = FakeBilling(known_day_rows() if rows is None else rows, billing_error)
    mailer = FakeMailer(mail_error)
    clock = FakeClock(now)
    config_loader = FakeConfigLoader(
        config_text(thresholds) if config == "" else config, config_error
    )
    smtp_loader = FakeSmtpLoader(
        json.dumps(smtp_payload()) if smtp == "" else smtp, smtp_error
    )
    kwargs: dict[str, Any] = {}
    if interval is not None:
        kwargs["min_interval_seconds"] = interval
    app = create_app(
        billing_client=billing,
        mailer=mailer,
        clock=clock,
        config_loader=config_loader,
        smtp_loader=smtp_loader,
        **kwargs,
    )
    client = TestClient(app, raise_server_exceptions=False, follow_redirects=False)
    return Env(client, billing, mailer, clock, config_loader, smtp_loader, app)


def html_of(message: EmailMessage) -> str:
    """Return the HTML alternative of a message."""
    part = message.get_body(preferencelist=("html",))
    assert part is not None, "no HTML alternative"
    return part.get_content()


def text_of(message: EmailMessage) -> str:
    """Return the plain-text alternative of a message."""
    part = message.get_body(preferencelist=("plain",))
    assert part is not None, "no plain-text alternative"
    return part.get_content()


def amount_in(text: str, pesos: int) -> bool:
    """Whether ``pesos`` is shown as a whole-peso figure (any thousands separator)."""
    digits = str(abs(pesos))
    groups: list[str] = []
    while digits:
        groups.insert(0, digits[-3:])
        digits = digits[:-3]
    body = r"[.,  ]?".join(groups)
    return re.search(rf"(?<![\d.,]){body}(?!\d)(?![.,]\d)", text) is not None


def reason(response: Any) -> str:
    """Return the reason code of an error response."""
    return response.json()["detail"]


def ok_post(env: Env) -> dict[str, Any]:
    """POST the route, assert 200 and return the JSON."""
    response = env.post(headers={"X-Request-ID": RID})
    assert response.status_code == 200, response.text
    return response.json()
