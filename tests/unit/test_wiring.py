"""Unit tests for the production readers (fakes only, no network)."""

from __future__ import annotations

import base64
import sys
from datetime import date
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "contract"))

from billing_support import build_env  # noqa: E402

from pf_ops_billing.bigquery_client import BigQueryClient  # noqa: E402
from pf_ops_billing.parameter_manager import ParameterManagerReader  # noqa: E402
from pf_ops_billing.smtp_secret import read_smtp_secret  # noqa: E402

PARENT = "projects/p/locations/global/parameters/pf-ops-billing-config/versions"


class Reply:
    """A fake HTTP response."""

    def __init__(self, body: dict[str, Any]) -> None:
        """Hold the JSON body."""
        self.body = body

    def raise_for_status(self) -> None:
        """Accept every reply."""

    def json(self) -> dict[str, Any]:
        """Return the body."""
        return self.body


class Session:
    """A fake session that serves one listing and one version."""

    def __init__(self, versions: list[dict[str, Any]], token: str = "") -> None:
        """Hold the listing."""
        self.versions = versions
        self.token = token
        self.urls: list[str] = []

    def get(self, url: str, timeout: float) -> Reply:
        """Serve the listing or the version payload."""
        self.urls.append(url)
        if url.endswith("/versions"):
            return Reply(
                {"parameterVersions": self.versions, "nextPageToken": self.token}
            )
        data = base64.b64encode(url.rsplit("/", 1)[1].split("?")[0].encode()).decode()
        return Reply({"payload": {"data": data}})


def version(name: str, created: str, disabled: bool = False) -> dict[str, Any]:
    """Build one listed version."""
    return {"name": f"{PARENT}/{name}", "createTime": created, "disabled": disabled}


def test_newest_enabled_version_is_read() -> None:
    """The newest enabled version wins; ties break by name."""
    session = Session(
        [
            version("v1", "2026-12-01T00:00:00.123456789Z"),
            version("v3", "2026-12-03T00:00:00Z", disabled=True),
            version("v2", "2026-12-02T00:00:00Z"),
            version("v2b", "2026-12-02T00:00:00Z"),
        ]
    )
    reader = ParameterManagerReader(session, "p")
    assert reader(timeout_seconds=10) == "v2b"
    assert session.urls[-1].endswith("/v2b?view=FULL")


def test_no_enabled_version_or_second_page_is_none() -> None:
    """Zero enabled versions, or more than one page, gives ``None``."""
    off = Session([version("v1", "2026-12-01T00:00:00Z", disabled=True)])
    assert ParameterManagerReader(off, "p")(timeout_seconds=10) is None
    paged = Session([version("v1", "2026-12-01T00:00:00Z")], token="next")
    assert ParameterManagerReader(paged, "p")(timeout_seconds=10) is None


def test_default_credentials_load_on_first_read(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Without a session, Application Default Credentials create one."""
    import google.auth

    from pf_ops_billing import parameter_manager

    monkeypatch.setattr(google.auth, "default", lambda scopes: ("cred", "proj"))
    monkeypatch.setattr(
        parameter_manager, "AuthorizedSession", lambda cred: Session([])
    )
    reader = ParameterManagerReader()
    assert reader(timeout_seconds=10) is None
    assert reader._project == "proj"


def test_missing_project_from_default_credentials_raises(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No project from ADC is an error the app maps to ``config_unavailable``."""
    import google.auth

    from pf_ops_billing import parameter_manager

    monkeypatch.setattr(google.auth, "default", lambda scopes: ("cred", None))
    monkeypatch.setattr(
        parameter_manager, "AuthorizedSession", lambda cred: Session([])
    )
    with pytest.raises(RuntimeError):
        ParameterManagerReader()(timeout_seconds=10)


def test_smtp_secret_comes_from_the_environment(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The secret is the environment variable, or ``None`` when empty."""
    monkeypatch.setenv("PF_OPS_BILLING_SMTP", "{}")
    assert read_smtp_secret() == "{}"
    monkeypatch.setenv("PF_OPS_BILLING_SMTP", "")
    assert read_smtp_secret() is None


class Job:
    """A fake query job."""

    total_bytes_billed = 10

    def result(self, timeout: float) -> list[Any]:
        """Return one row."""

        class RowLike:
            def items(self) -> list[tuple[str, int]]:
                return [("a", 1)]

        return [RowLike()]


class Client:
    """A fake BigQuery client."""

    def __init__(self) -> None:
        """Record the call."""
        self.seen: dict[str, Any] = {}

    def query(self, query: str, job_config: Any, timeout: float) -> Job:
        """Record the arguments."""
        self.seen = {"config": job_config, "timeout": timeout}
        return Job()


def test_bigquery_client_sets_cap_parameters_and_timeout() -> None:
    """The cap and DATE parameters reach the job configuration."""
    client = Client()
    rows = BigQueryClient(client).run_query(
        "q",
        parameters={"window_start": date(2026, 12, 1)},
        maximum_bytes_billed=7,
        timeout_seconds=30,
    )
    config = client.seen["config"]
    assert rows == [{"a": 1}]
    assert config.maximum_bytes_billed == 7
    assert config.query_parameters[0].type_ == "DATE"
    assert client.seen["timeout"] == 30


def test_bigquery_client_is_created_lazily(monkeypatch: pytest.MonkeyPatch) -> None:
    """No client exists until the first query."""
    from pf_ops_billing import bigquery_client

    made: list[Client] = []
    monkeypatch.setattr(
        bigquery_client.bigquery, "Client", lambda: made.append(Client()) or made[0]
    )
    lazy = BigQueryClient()
    assert made == []
    lazy.run_query("q", parameters={}, maximum_bytes_billed=1, timeout_seconds=1)
    assert len(made) == 1


def test_unexpected_failure_is_an_internal_error() -> None:
    """A defect outside the documented steps is a 500 with a code only."""
    env = build_env()
    env.clock.now = None  # type: ignore[assignment]
    response = env.post()
    assert response.status_code == 500
    assert response.json() == {"detail": "internal_error"}
