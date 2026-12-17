# pf-ops-billing operations

Stub: completed with the implementation.

- Called daily by `gcp-scheduler-runner` through the gateway and proxy; the runner does not
  retry `401` or `403`.
- Thresholds live in a Parameter Manager parameter, changed by adding a new version with
  no deploy; rollback is disabling the bad version.
- Logs carry the request ID, reason codes, counts, bytes billed, and the watermark lag;
  never an amount, recipient, threshold value, or token.
- A `429` `too_soon` response means a run that did work finished within the minimum
  interval; no email is sent.
