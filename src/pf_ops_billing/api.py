"""HTTP interface: ``POST /reports/daily`` and ``GET /health``."""

from __future__ import annotations

import logging
import math
import os
import re
import uuid
from collections.abc import Awaitable, Callable, Mapping
from datetime import UTC, datetime, timedelta
from typing import Any, Protocol

from fastapi import FastAPI, Request, Response
from fastapi.responses import JSONResponse

from pf_ops_billing.bigquery_client import BigQueryClient
from pf_ops_billing.config import parse_config, parse_smtp
from pf_ops_billing.errors import ReportError
from pf_ops_billing.logging_config import configure_logging, current_request_id
from pf_ops_billing.mailer import SmtpMailer
from pf_ops_billing.parameter_manager import ParameterManagerReader
from pf_ops_billing.render import build_message
from pf_ops_billing.report import (
    MAX_BYTES_BILLED,
    SANTIAGO,
    build_query,
    build_report,
    parse_rows,
    window_for,
)
from pf_ops_billing.smtp_secret import read_smtp_secret

logger = logging.getLogger("pf_ops_billing")
SERVICE = "pf-ops-billing"
INTERVAL_ENV = "PF_OPS_BILLING_MIN_INTERVAL_SECONDS"
DEFAULT_INTERVAL = 600.0
BUDGET_SECONDS = 60.0
CONFIG_TIMEOUT = 10.0
QUERY_TIMEOUT = 30.0
SMTP_TIMEOUT = 20.0
_UUID4 = re.compile(
    r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}", re.I
)


class _Mailer(Protocol):
    def send(self, message: Any, *, config: Any, timeout_seconds: float) -> None: ...


def _fail(status: int, code: str, request_id: str) -> JSONResponse:
    return JSONResponse({"detail": code}, status, headers={"X-Request-ID": request_id})


def min_interval_from_env(environ: Mapping[str, str]) -> float:
    """Return the minimum seconds between runs; raise ``ValueError`` if invalid."""
    seconds = float(environ.get(INTERVAL_ENV, DEFAULT_INTERVAL))
    if not math.isfinite(seconds) or seconds < 1:
        raise ValueError(f"{INTERVAL_ENV} must be a finite number of at least 1")
    return seconds


async def _body_allowed(request: Request) -> bool:
    """Allow only an empty body or ``{}``, reading at most one oversize chunk."""
    declared = request.headers.get("content-length")
    if declared is not None and (not declared.isdigit() or int(declared) > 2):
        return False
    body = b""
    async for chunk in request.stream():
        body += chunk
        if len(body) > 2:
            return False
    return body in (b"", b"{}")


def _log(request_id: str, message: str, *args: Any) -> None:
    logger.info(message, *args, extra={"request_id": request_id})


def create_app(
    *,
    billing_client: Any,
    mailer: _Mailer,
    clock: Callable[[], datetime],
    config_loader: Callable[..., str | None],
    smtp_loader: Callable[[], str | None],
    min_interval_seconds: float = DEFAULT_INTERVAL,
) -> FastAPI:
    """Build the application around injected collaborators."""
    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    app.router.redirect_slashes = False
    started = clock()
    state: dict[str, datetime | None] = {"last_run": None}

    @app.middleware("http")
    async def request_id_contract(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        supplied = request.headers.getlist("x-request-id")
        if supplied and not (len(supplied) == 1 and _UUID4.fullmatch(supplied[0])):
            rid = str(uuid.uuid4())
            _log(rid, "request_rejected reason=request_id_malformed")
            return _fail(400, "request_id_malformed", rid)
        rid = supplied[0].lower() if supplied else str(uuid.uuid4())
        request.state.request_id = rid
        token = current_request_id.set(rid)
        try:
            response = await call_next(request)
        finally:
            current_request_id.reset(token)
        response.headers["X-Request-ID"] = rid
        return response

    @app.get("/health")
    def health() -> dict[str, Any]:
        return {
            "status": "ok",
            "service": SERVICE,
            "uptime_seconds": (clock() - started).total_seconds(),
        }

    @app.post("/reports/daily")
    async def daily(request: Request) -> Response:
        rid: str = request.state.request_id
        if request.url.query:
            _log(rid, "request_rejected reason=query_not_allowed")
            return _fail(400, "query_not_allowed", rid)
        if not await _body_allowed(request):
            _log(rid, "request_rejected reason=body_not_allowed")
            return _fail(400, "body_not_allowed", rid)
        last = state["last_run"]
        if last is not None and clock() - last < timedelta(
            seconds=min_interval_seconds
        ):
            _log(rid, "request_rejected reason=too_soon counted=1")
            return _fail(429, "too_soon", rid)
        try:
            body = run_report(rid)
        except ReportError as error:
            _log(rid, "report_failed reason=%s", error.code)
            return _fail(error.status, error.code, rid)
        except Exception:  # noqa: BLE001 - the reason code is the only output
            _log(rid, "report_failed reason=internal_error")
            return _fail(500, "internal_error", rid)
        return JSONResponse(body, headers={"X-Request-ID": rid})

    def run_report(rid: str) -> dict[str, Any]:
        deadline = clock() + timedelta(seconds=BUDGET_SECONDS)

        def timeout(step: float) -> float:
            remaining = (deadline - clock()).total_seconds()
            if remaining <= 0:
                raise ReportError(503, "work_budget_exceeded")
            return min(step, remaining)

        config_timeout = timeout(CONFIG_TIMEOUT)
        try:
            config_text = config_loader(timeout_seconds=config_timeout)
            smtp_text = smtp_loader()
        except Exception as error:
            # HTTP status (None otherwise): tells an IAM denial from an outage.
            status = getattr(getattr(error, "response", None), "status_code", None)
            _log(
                rid,
                "config_read_failed error_type=%s status=%s",
                type(error).__name__,
                status,
            )
            raise ReportError(503, "config_unavailable") from None
        if smtp_text is None:
            raise ReportError(503, "config_unavailable")
        config = parse_config(config_text)
        smtp = parse_smtp(smtp_text)
        now = clock()
        start, end = window_for(now.astimezone(SANTIAGO).date())
        query_timeout = timeout(QUERY_TIMEOUT)
        try:
            raw = list(
                billing_client.run_query(
                    build_query(config.export_table),
                    parameters={"window_start": start, "window_end": end},
                    maximum_bytes_billed=MAX_BYTES_BILLED,
                    timeout_seconds=query_timeout,
                )
            )
        except Exception as error:
            _log(rid, "export_failed error_type=%s", type(error).__name__)
            raise ReportError(503, "export_unavailable") from None
        rows, watermark = parse_rows(raw)
        report = build_report(rows, watermark, config.thresholds, now)
        message = build_message(report, request_id=rid, smtp=smtp)
        smtp_timeout = timeout(SMTP_TIMEOUT)
        # Armed on the send attempt: a failed SMTP may still have delivered.
        state["last_run"] = clock()
        try:
            mailer.send(message, config=smtp, timeout_seconds=smtp_timeout)
        except Exception as error:
            _log(rid, "smtp_failed error_type=%s", type(error).__name__)
            raise ReportError(503, "smtp_unavailable") from None
        lag = (
            "none"
            if watermark is None
            else int((now - watermark).total_seconds() // 3600)
        )
        _log(
            rid,
            "report_sent services=%d alerts=%d critical=%d lag_hours=%s"
            " unmatched_thresholds=%d",
            len(report.services),
            len(report.alerts),
            report.critical,
            lag,
            report.unmatched,
        )
        return {
            "status": "sent",
            "report_date": str(report.report_date),
            "services": len(report.services),
            "alerts": len(report.alerts),
            "critical_alerts": report.critical,
            "missing_days": report.missing_days,
            "provisional_days": report.provisional_days,
            "export_stale": int(report.stale),
        }

    return app


def _utcnow() -> datetime:
    return datetime.now(UTC)


# The collaborators connect lazily, so importing this module never uses the network
# or requires environment variables (the interval is optional).
app = create_app(
    billing_client=BigQueryClient(),
    mailer=SmtpMailer(),
    clock=_utcnow,
    config_loader=ParameterManagerReader(),
    smtp_loader=read_smtp_secret,
    min_interval_seconds=min_interval_from_env(os.environ),
)
configure_logging()
