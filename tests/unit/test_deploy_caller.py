"""The deploy caller passes the compensating controls of the IMP-029 contract."""

from __future__ import annotations

from pathlib import Path

import yaml

WORKFLOW = Path(__file__).resolve().parents[2] / ".github/workflows/deploy.yml"


def test_deploy_caller_inputs() -> None:
    """Deploy on push, no database, one instance, one request at a time."""
    doc = yaml.safe_load(WORKFLOW.read_text())
    assert "push" in doc[True]  # PyYAML reads the key `on` as True
    args = doc["jobs"]["deploy"]["with"]
    assert args["database_mode"] == "none"
    assert args["max_instances"] == 1
    assert args["concurrency"] == 1
    assert "allow_first_deploy" not in args  # first deploy is done
    assert "<" not in WORKFLOW.read_text().split("jobs:")[1]  # no placeholder left
    assert args["extra_secret"] == "PF_OPS_BILLING_SMTP=PF_OPS_BILLING_SMTP"
