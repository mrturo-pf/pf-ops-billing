# pf-ops-billing deployment

Project IDs and service-account addresses are identifiers and are committed in
`deploy.yml`, as in the other PF services; this page uses `<PROJECT_ID>` for readability.
Never commit keys or credentials.

## One-time GCP setup (not part of CI)

1. Artifact Registry repository `pf-ops-billing`, created with vulnerability scanning
   disabled. Never enable the Container Scanning API or Artifact Analysis; Trivy is the
   scanner.

   ```bash
   gcloud artifacts repositories create pf-ops-billing \
     --repository-format=docker \
     --location=us-central1 \
     --disable-vulnerability-scanning
   ```

   Before the first deploy, verify the result is `DISABLED` (not empty):

   ```bash
   gcloud artifacts repositories describe pf-ops-billing --location=us-central1 \
     --format='value(vulnerabilityScanningConfig.enablementConfig)'
   ```

2. Runtime service account `pf-ops-billing@<PROJECT_ID>.iam.gserviceaccount.com`.
3. SMTP secret `PF_OPS_BILLING_SMTP`, readable by the runtime service account only.
4. Parameter Manager parameter `pf-ops-billing-config`, readable by the runtime service
   account only: `roles/parametermanager.parameterViewer` with a condition that accepts the
   parameter by project number and by project ID (see [`operations.md`](operations.md)).
   A condition with only one form makes the first run fail with `config_unavailable`.
5. Keyless deployer service account with Workload Identity for this repository.

## Deploy settings

`--max-instances=1 --concurrency=1` (compensating controls, IMP-029 contract section 6a).
The container listens on port 8080 (`uvicorn pf_ops_billing.api:app`); the local
`make` port is 8003. The settings are listed in [`operations.md`](operations.md): the
secret is mounted as the environment variable `PF_OPS_BILLING_SMTP`, and the runtime
service account reads the parameter and the BigQuery export dataset (data viewer on that
dataset only, plus the job user role).

## CI status

`deploy.yml` runs on push to `main`, pull requests and `workflow_dispatch`. It passes
`database_mode: none`, `max_instances: 1` and `concurrency: 1`. The first deploy (2026-12-17)
used `allow_first_deploy: true`, since removed; a missing service now fails the deploy.
