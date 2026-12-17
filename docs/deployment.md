# pf-ops-billing deployment

Stub: completed with IMP-056 step 5. Use placeholders such as `<PROJECT_ID>`; never
commit real project IDs, service accounts, or addresses.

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
   account only.
5. Keyless deployer service account with Workload Identity for this repository.

## Deploy settings

`--max-instances=1 --concurrency=1` (compensating controls, IMP-029 contract section 6a).

## CI status

`deploy.yml` runs validation on pull requests and `workflow_dispatch` only. The `push`
trigger is added with IMP-056 step 5.
