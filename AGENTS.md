# AGENTS.md — pf-ops-billing

Ecosystem rules are defined once in the root
[`AGENTS.md`](https://github.com/mrturo-pf/pf-base/blob/main/AGENTS.md) (see its
platform-operations `pf-ops-*` paragraph); this file adds only what is specific to
`pf-ops-billing`.

## Scope

`pf-ops-billing` is a platform-operations service, not a PF product domain. It reads the
Cloud Billing export and emails a daily cloud-cost report with threshold alerts. It is
called daily by `gcp-scheduler-runner` (an external dependency) through the API Gateway
and `pf-svc-gateway-proxy`. The design is the IMP-056 record in
[`pf-improvements`](https://github.com/mrturo-pf/pf-improvements).

## Invariants

- No database, no Alembic, no SQLAlchemy. No PF domain data: never read or write PF
  tables or PF reference, income, or user data.
- Reached only through the API Gateway and `pf-svc-gateway-proxy`; the only business route
  is workload-only (`POST /reports/daily`, scope `billing.report`). Do not publish the
  direct Cloud Run URL as a consumer endpoint.
- Money is `Decimal` end to end. Cast per row in the query, never sum floats, never use
  `JOIN UNNEST` for credits, round once with `ROUND_HALF_UP`, and keep money in the
  parameter a JSON integer (floats are rejected).
- Never log or return an amount, query row, recipient, threshold value, or token. Logs
  carry the request ID, reason codes, counts, bytes billed, and the watermark lag.
- No silent fallbacks: a bad configuration or export returns the documented error and
  sends no email.
- No product CLI commands.

## Compensating controls (IMP-029 contract, section 6a)

Caller verification is Cloud Run IAM alone, a recorded residual risk; the service makes no
decision on `X-PF-*` headers. The controls are mandatory:

- deploy with `--max-instances=1` and `--concurrency=1`;
- a best-effort in-memory minimum interval between runs (10 minutes by default), armed when the email send is
  attempted (a failed SMTP attempt arms it because the mail may have been delivered; failures before the send do
  not, so a scheduler retry seconds later still runs); a request inside it returns the counted `429` `too_soon` response and sends
  no email.

## Contracts

- **HTTP API:** [`docs/api.md`](docs/api.md) is the contract; update it with any route,
  schema, or error change, together with the `pf-postman` collection.
- **Request correlation:** the root
  [`X-Request-ID` contract](https://github.com/mrturo-pf/pf-base/blob/main/AGENTS.md#shared-rules)
  applies in full: preserve a valid canonical UUIDv4, generate one when absent, reject
  malformed, oversized, or duplicate values with `400`, echo it on every response, bind it
  as `request_id` in logs.
- **Workload authentication:** the IMP-029 contract in
  [`pf-improvements`](https://github.com/mrturo-pf/pf-improvements) (section 6a for this
  service) defines principals, scopes, and the waiver.

## Tests

Contract and acceptance tests live in `tests/contract/` and `tests/acceptance/` (shared fakes in `tests/contract/billing_support.py`); the implementation agent may run them but must not edit them. When code and a test disagree, stop and report instead of changing the test.

## Development and validation

```bash
make install   # venv, dependencies, git hooks
make check     # all CI quality gates
```

CI requires 100% line and branch coverage (`make test-cov`).

## Workflow

Follow the root
[contribution workflow](https://github.com/mrturo-pf/pf-base/blob/main/AGENTS.md#repository-contribution-workflow),
[shared rules](https://github.com/mrturo-pf/pf-base/blob/main/AGENTS.md#shared-rules),
and [GitHub and network operations](https://github.com/mrturo-pf/pf-base/blob/main/AGENTS.md#github-and-network-operations).
Required checks: `Validation / Test & lint`, `Validation / Build & security scan`,
`Documentation language`, and `docs-links / Documentation links`. Never commit secrets,
`.env` files, real project IDs, service accounts, or addresses.

Cost rule: never enable the Container Scanning API, Artifact Analysis, or vulnerability
scanning; Trivy is the scanner.

## References

- [`docs/api.md`](docs/api.md)
- [`docs/deployment.md`](docs/deployment.md)
- [`docs/operations.md`](docs/operations.md)
