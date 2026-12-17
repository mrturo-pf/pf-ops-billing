# pf-ops-billing API

The design is the IMP-056 recommendation (section 4). The service has two routes and no
docs, redoc, or OpenAPI routes; a trailing slash is a `404` (no redirect).

## Routes

| Method | Path | Notes |
| --- | --- | --- |
| `POST` | `/billing/reports/daily` (gateway) | Workload-only, scope `billing.report`. The proxy forwards it to the backend as `POST /reports/daily`. Empty query string; body empty or exactly `{}`. |
| `GET` | `/health` | Reached directly only by the deploy smoke test; not routed through the gateway. |

`GET /health` returns `{"status": "ok", "service": "pf-ops-billing", "uptime_seconds": n}`.

## Daily report (`POST /reports/daily`)

The report date, periods, and recipient are never request fields. The `200` response
carries status, counts, and flags only, never an amount:

```json
{"status": "sent", "report_date": "2026-12-17", "services": 7, "alerts": 2,
 "critical_alerts": 1, "missing_days": 0, "provisional_days": 2, "export_stale": 0}
```

`services` counts the services seen in the current week and month, `missing_days` the
days without export rows, and `provisional_days` the present days not yet settled, over
the days from the start of the week or month to yesterday. `export_stale` is `1` when the
newest export row is older than 48 hours (the response is still `200`).

The success log line also carries `unmatched_thresholds`: how many distinct service scopes
of the configuration have no export rows in the week or month (a mistyped service ID
shows here and never raises an alert). It is a log field only, not part of the response.

Errors have the body `{"detail": "<code>"}`:

| Status | Code | Email sent |
| --- | --- | --- |
| 400 | `request_id_malformed` (malformed, oversized, or duplicate `X-Request-ID`) | no |
| 400 | `body_not_allowed`, `query_not_allowed` | no |
| 429 | `too_soon` (a run attempted the email send, including a failed SMTP attempt, within the minimum interval; failures before the send do not arm it) | no |
| 500 | `config_invalid`, `currency_mismatch`, `export_schema_invalid`, `internal_error` | no |
| 503 | `config_unavailable`, `export_unavailable`, `smtp_unavailable`, `work_budget_exceeded` | no (a failure after the data reached the SMTP server may still deliver) |

The service itself also answers `404` for an unknown path and `405` for another method on
`/reports/daily` or `/health` (framework responses, no email, `X-Request-ID` echoed).
`401`, `403`, `404` (unknown backend), `502`, and `504` come from the proxy or gateway.
Every response echoes `X-Request-ID`, which follows the root contract (a valid UUIDv4 is
preserved, an uppercase one is normalized, an absent one is generated).

## Email

Subject: `[PF] Cloud cost <report_date> <request_id>`, prefixed `[stale]` for a stale
export and then `[critical]` when any critical alert exists. It never carries an amount or
the recipient. The body has a plain-text and an HTML alternative; every dynamic value is
HTML-escaped. Figures are whole pesos, rounded once with `ROUND_HALF_UP` from the exact
sum, and a threshold is crossed at `>=` on that rounded figure; only the highest crossed
threshold per period instance and scope is reported.

## Caller verification

Cloud Run IAM alone, with `--max-instances=1`, `--concurrency=1`, and a minimum interval
between runs (IMP-029 contract, section 6a). The service makes no decision on `X-PF-*`
headers.
