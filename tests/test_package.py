"""Bootstrap smoke test: the package imports."""

import pf_ops_billing


def test_package_imports() -> None:
    """The package exposes its version."""
    assert pf_ops_billing.__version__ == "0.1.0"
