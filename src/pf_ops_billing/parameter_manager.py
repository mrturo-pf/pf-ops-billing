"""Production Parameter Manager reader over REST (list versions, get the newest)."""

from __future__ import annotations

import base64
import logging
from datetime import datetime
from typing import Any

import google.auth
from google.auth.transport.requests import AuthorizedSession

from pf_ops_billing import deadline

logger = logging.getLogger(__name__)
API = "https://parametermanager.googleapis.com/v1"
PARAMETER = "pf-ops-billing-config"
SCOPE = "https://www.googleapis.com/auth/cloud-platform"


class ParameterManagerReader:
    """Return the payload of the newest enabled version of the parameter."""

    def __init__(self, session: Any = None, project: str | None = None) -> None:
        """Keep optional collaborators; credentials load on the first read."""
        self._session = session
        self._project = project

    def __call__(self, *, timeout_seconds: float) -> str | None:
        """Return the payload text, or ``None`` when no usable version or content."""
        if self._session is None:
            credentials, default_project = google.auth.default(scopes=[SCOPE])
            self._session = AuthorizedSession(credentials)
            self._project = self._project or default_project
        if not self._project:
            raise RuntimeError("no project from Application Default Credentials")
        until = deadline.start(timeout_seconds)  # one budget for both HTTP calls
        parent = (
            f"{API}/projects/{self._project}/locations/global/parameters/{PARAMETER}"
        )
        listing = self._get(f"{parent}/versions", until)
        if listing.get("nextPageToken"):  # more than one page: not supported
            logger.info("config_read_none reason=multiple_pages")
            return None
        try:
            enabled = [
                v for v in listing.get("parameterVersions", []) if not v.get("disabled")
            ]
            if not enabled:
                logger.info("config_read_none reason=no_enabled_version")
                return None
            newest = max(enabled, key=lambda v: (_when(v["createTime"]), v["name"]))
        except (KeyError, TypeError, ValueError, AttributeError):
            logger.info("config_read_none reason=bad_version_list")
            return None  # invalid content: the caller reports config_invalid
        version = self._get(f"{API}/{newest['name']}?view=FULL", until)
        try:
            return base64.b64decode(version["payload"]["data"]).decode("utf-8")
        except (KeyError, TypeError, ValueError):
            logger.info("config_read_none reason=bad_payload")
            return None

    def _get(self, url: str, until: float) -> dict[str, Any]:
        response = self._session.get(url, timeout=deadline.remaining(until))
        response.raise_for_status()
        return response.json()  # type: ignore[no-any-return]


def _when(value: str) -> datetime:
    return datetime.fromisoformat(value)
