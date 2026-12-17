"""Make the shared ``billing_support`` module (in ``tests/contract``) importable."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "contract"))
