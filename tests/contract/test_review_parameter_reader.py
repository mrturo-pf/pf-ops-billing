"""Review finding 5: the Parameter Manager reader maps failures to the spec codes.

The reader is wired into the real application with fake collaborators, so the
tests pin the HTTP result only (spec section 7): unusable content is 500
``config_invalid``; an unreachable or denied service is 503 ``config_unavailable``.
The existing ``config_loader`` contract (``None`` or a raise) is enough for the
zero-version and multi-page cases (``None``); it cannot say "invalid content" through
an exception, because the app turns every raise into 503, so the implementer must
return ``None`` or change the app (not the contract tests).
"""

from __future__ import annotations

import base64
import json
from typing import Any

import pytest
import requests
from billing_support import (
    NOW_KNOWN,
    Env,
    FakeBilling,
    FakeClock,
    FakeMailer,
    FakeSmtpLoader,
    config_text,
    known_day_rows,
    reason,
    smtp_payload,
)
from fastapi.testclient import TestClient

from pf_ops_billing.api import create_app
from pf_ops_billing.parameter_manager import ParameterManagerReader

PARENT = "projects/p/locations/global/parameters/pf-ops-billing-config/versions"


class Reply:
    """A fake HTTP reply."""

    def __init__(self, body: dict[str, Any], status: int = 200) -> None:
        """Hold the JSON body and the status."""
        self.body = body
        self.status = status

    def raise_for_status(self) -> None:
        """Raise the way ``requests`` does for a 4xx or 5xx status."""
        if self.status >= 400:
            response = requests.Response()
            response.status_code = self.status
            raise requests.HTTPError(f"status {self.status}", response=response)

    def json(self) -> dict[str, Any]:
        """Return the body."""
        return self.body


class Session:
    """A fake session: one listing, one version, optional failures."""

    def __init__(
        self,
        versions: list[dict[str, Any]],
        *,
        token: str = "",
        data: str | None = None,
        list_status: int = 200,
        get_status: int = 200,
        network_error: bool = False,
    ) -> None:
        """Configure the replies."""
        self.versions = versions
        self.token = token
        valid = base64.b64encode(config_text().encode()).decode()
        self.data = valid if data is None else data
        self.list_status = list_status
        self.get_status = get_status
        self.network_error = network_error

    def get(self, url: str, timeout: float) -> Reply:
        """Serve the listing or the version payload."""
        if self.network_error:
            raise requests.ConnectionError("unreachable")
        if url.endswith("/versions"):
            body = {"parameterVersions": self.versions, "nextPageToken": self.token}
            return Reply(body, self.list_status)
        return Reply({"payload": {"data": self.data}}, self.get_status)


def version(created: str | None = "2026-12-01T00:00:00Z", **extra: Any) -> dict:
    """Build one listed version; ``created=None`` omits ``createTime``."""
    item: dict[str, Any] = {"name": f"{PARENT}/v1", **extra}
    if created is not None:
        item["createTime"] = created
    return item


def env_with(session: Session) -> Env:
    """Wire the app to the real reader over a fake session."""
    billing = FakeBilling(known_day_rows(), None)
    mailer = FakeMailer(None)
    clock = FakeClock(NOW_KNOWN)
    smtp = FakeSmtpLoader(json.dumps(smtp_payload()), None)
    reader = ParameterManagerReader(session, "p")
    app = create_app(
        billing_client=billing,
        mailer=mailer,
        clock=clock,
        config_loader=reader,
        smtp_loader=smtp,
    )
    client = TestClient(app, raise_server_exceptions=False, follow_redirects=False)
    return Env(client, billing, mailer, clock, reader, smtp, app)  # type: ignore[arg-type]


def test_baseline_reader_runs() -> None:
    """A single enabled version with a valid payload sends the report."""
    env = env_with(Session([version()]))
    assert env.post().status_code == 200


@pytest.mark.parametrize(
    "session",
    [
        Session([]),
        Session([version(disabled=True)]),
        Session([version()], token="next-page"),
        Session([version()], data="abc"),  # invalid base64 (bad padding)
        Session([version(created=None)]),
    ],
    ids=["no_versions", "all_disabled", "second_page", "bad_base64", "no_create_time"],
)
def test_unusable_content_is_config_invalid(session: Session) -> None:
    """Zero enabled versions, paging, bad base64 or no ``createTime``: 500."""
    env = env_with(session)
    response = env.post()
    assert response.status_code == 500, response.text
    assert reason(response) == "config_invalid"
    env.assert_no_side_effects()


@pytest.mark.parametrize(
    "session",
    [
        Session([version()], network_error=True),
        Session([version()], list_status=500),
        Session([version()], list_status=403),  # IAM denial on the listing
        Session([version()], get_status=403),  # IAM denial on the version
        Session([version()], get_status=503),
    ],
    ids=["network", "list_500", "list_403", "get_403", "get_503"],
)
def test_unreachable_or_denied_is_config_unavailable(session: Session) -> None:
    """Network and HTTP errors, including IAM denial, stay 503."""
    env = env_with(session)
    response = env.post()
    assert response.status_code == 503, response.text
    assert reason(response) == "config_unavailable"
    env.assert_no_side_effects()
