# pf-ops-billing operations

- Called daily by `gcp-scheduler-runner` through the gateway and proxy; the runner does not
  retry `401` or `403`.
- Thresholds live in a Parameter Manager parameter, changed by adding a new version with
  no deploy; rollback is disabling the bad version.
- Logs carry the request ID, reason codes, counts, bytes billed, and the watermark lag;
  never an amount, recipient, threshold value, or token.
- A `429` `too_soon` response means a run that attempted the email send within the minimum
  interval; no email is sent.

## Settings

Nothing is required at import or build time; collaborators connect on first use.

| Name | Kind | Meaning |
| --- | --- | --- |
| `PF_OPS_BILLING_SMTP` | Secret Manager secret, injected by Cloud Run as an environment variable (never `--set-env-vars`) | SMTP JSON: `host`, `port` (integer), `username`, `password`, `from`, `to` (one address). Exactly these keys; a missing secret is `config_unavailable`, a malformed one `config_invalid`. |
| `PF_OPS_BILLING_MIN_INTERVAL_SECONDS` | optional environment variable | Minimum seconds between runs that attempted the email send (default `600`; a non-numeric, non-finite, or below-`1` value fails startup with `ValueError`). |
| Parameter `pf-ops-billing-config` | Parameter Manager, global, format JSON | Payload below; project taken from Application Default Credentials. |

Payload (unknown keys are rejected at every level, duplicate keys, floats, `NaN`, and
`Infinity` are rejected):

```json
{"schema_version": 1,
 "export_table": "<PROJECT_ID>.<DATASET>.<TABLE>",
 "currency": "CLP",
 "thresholds": [
   {"period": "monthly", "scope": "total", "severity": "warning", "amount_clp": 2500},
   {"period": "daily", "scope": "service:<SERVICE_ID>", "severity": "critical", "amount_clp": 3000}]}
```

`period` is `daily`, `weekly`, or `monthly`; `scope` is `total` or `service:` plus the
export service ID (`XXXX-XXXX-XXXX`, uppercase hexadecimal); `amount_clp` is an integer
from 1 to 10^12. No (period, scope, amount) repeats, and in each (period, scope) every
warning is below every critical.

The service lists the parameter versions, takes the newest enabled one by creation time
(ties by name), and reads it with the full view on every request. Zero enabled versions
or more than one page of versions, an undecodable payload (bad base64, non-text), or a
version without a valid `createTime` is `config_invalid`; a network, HTTP, or IAM error, or
no project from Application Default Credentials, is `config_unavailable`. The reader uses the REST API with Application Default Credentials,
so the runtime service account needs `roles/parametermanager.parameterViewer` and no other
Parameter Manager role (verified in production on 2026-12-17: listing the versions and the
full view of one version work with it alone).

The one-time grant is a project-level binding with an IAM condition that limits it to the
one parameter. The condition must accept **both** resource name forms, because the service
calls the API with the project ID while IAM can evaluate the project number:

```text
resource.name.startsWith('projects/<PROJECT_NUMBER>/locations/global/parameters/pf-ops-billing-config')
|| resource.name.startsWith('projects/<PROJECT_ID>/locations/global/parameters/pf-ops-billing-config')
```

With only the number form, every read fails with `config_unavailable`
(`config_read_failed error_type=HTTPError status=403`). Keep the condition anchored on the
parameter name; do not widen it to the project.

## Limits and timeouts

Work budget 60 s: parameter read 10 s, query 30 s, SMTP 20 s. Each step starts only if
budget is left (`work_budget_exceeded` otherwise), and is capped by the time left. Inside
the parameter read and the query, the second call (the version read, the result wait)
gets only what the first one left of the step's timeout; an exhausted step ends as
`config_unavailable` or `export_unavailable`, before any email is sent.

The SMTP step is the exception: `smtplib` applies its timeout to each socket operation
(connect, two `EHLO`, `STARTTLS`, login, send: about six), so a slow server can take up
to about six times the step timeout. That can pass the 60 s budget and the runner's 120 s
timeout, and the runner then reports a failure for a mail that may still have been
delivered (it does not retry). There is no thread or global kill on purpose: abandoning a
send in progress would hide a possible delivery. One query per run with `maximum_bytes_billed` of 1 GiB, filtered on the usage day
in `America/Santiago` and on `_PARTITIONTIME` with a 2-day margin below the window start
(the margin is to be confirmed against a backfill and the readiness gate).

## SMTP password rotation

1. Rotate the password at the provider.
2. Update the GitHub organization `MAIL_*` secrets.
3. Redeploy the runner.
4. Add a new version of `PF_OPS_BILLING_SMTP`; the next cold start picks it up (a redeploy
   forces it).
5. Disable the old version after one successful report.
