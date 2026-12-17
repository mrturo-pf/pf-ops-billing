"""Read the SMTP secret that Cloud Run injects as an environment variable."""

from __future__ import annotations

import os

SMTP_ENV = "PF_OPS_BILLING_SMTP"


def read_smtp_secret() -> str | None:
    """Return the secret JSON text, or ``None`` when it is unset or empty."""
    return os.environ.get(SMTP_ENV) or None
