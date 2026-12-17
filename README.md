# pf-ops-billing

PF platform-operations service: a daily cloud-cost report built from the Cloud Billing
export and emailed with threshold alerts.

## Overview

A daily cloud-cost email report with threshold alerts, built from the Cloud Billing export.
The service has no database and handles no PF domain data. `gcp-scheduler-runner` calls it daily through the
API Gateway and `pf-svc-gateway-proxy` as a workload-only route.

## Quick start

```bash
make install
make check
```

## Contribution workflow

Work on a dedicated branch and merge through a pull request to the protected `main`.
See the root [contribution workflow](https://github.com/mrturo-pf/pf-base/blob/main/AGENTS.md#repository-contribution-workflow)
and this repository's [`AGENTS.md`](AGENTS.md).

## Documentation

- [`docs/api.md`](docs/api.md): route, scope, and health contract.
- [`docs/deployment.md`](docs/deployment.md): one-time GCP setup and deploy settings.
- [`docs/operations.md`](docs/operations.md): operational notes.
- [`AGENTS.md`](AGENTS.md): rules for changing this repository.
