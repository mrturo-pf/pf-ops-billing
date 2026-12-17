# ============================================================================
# pf-ops-billing - PF platform-operations daily cloud-cost report service
# ============================================================================

# Service configuration (REQUIRED by common.mk)
APP_PORT := 8003
APP_MODULE := pf_ops_billing.api:app

# Include shared targets from pf-svc-common/
include ../pf-svc-common/make/common.mk
