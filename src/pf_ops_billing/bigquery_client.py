"""Production BigQuery reader (connects on first use, never at import)."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from datetime import date
from typing import Any

from google.cloud import bigquery

from pf_ops_billing import deadline

logger = logging.getLogger(__name__)


class BigQueryClient:
    """Run the report query with a byte cap and a timeout."""

    def __init__(self, client: Any = None) -> None:
        """Keep an optional client; otherwise one is created on the first query."""
        self._client = client

    def run_query(
        self,
        query: str,
        *,
        parameters: Mapping[str, date],
        maximum_bytes_billed: int,
        timeout_seconds: float,
    ) -> list[dict[str, Any]]:
        """Return the rows as mappings (``NUMERIC`` arrives as ``Decimal``)."""
        until = deadline.start(timeout_seconds)  # one budget for query and result
        if self._client is None:
            self._client = bigquery.Client()
        job = self._client.query(
            query,
            job_config=bigquery.QueryJobConfig(
                maximum_bytes_billed=maximum_bytes_billed,
                query_parameters=[
                    bigquery.ScalarQueryParameter(name, "DATE", value)
                    for name, value in parameters.items()
                ],
            ),
            timeout=timeout_seconds,
        )
        rows = [
            dict(row.items()) for row in job.result(timeout=deadline.remaining(until))
        ]
        logger.info("bigquery_done bytes_billed=%s", job.total_bytes_billed)
        return rows
