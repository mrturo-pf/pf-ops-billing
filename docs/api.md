# pf-ops-billing API

Stub: the full contract is the IMP-056 recommendation (section 4) and is completed with
the implementation.

## Routes

| Method | Path | Notes |
| --- | --- | --- |
| `POST` | `/billing/reports/daily` (gateway) | Workload-only, scope `billing.report`. The proxy forwards it to the backend as `POST /reports/daily`. Empty query string; body empty or exactly `{}`. |
| `GET` | `/health` | Reached directly only by the deploy smoke test; not routed through the gateway. |

The `200` response carries status and counts only, never an amount. Every response echoes
`X-Request-ID`, which follows the root contract.

## Caller verification

Cloud Run IAM alone, with `--max-instances=1`, `--concurrency=1`, and a minimum interval
between runs (IMP-029 contract, section 6a).
