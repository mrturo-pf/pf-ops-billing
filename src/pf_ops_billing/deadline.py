"""A monotonic deadline shared by the calls of one step."""

from __future__ import annotations

import time


def start(seconds: float) -> float:
    """Return the monotonic instant ``seconds`` from now."""
    return time.monotonic() + seconds


def remaining(deadline: float) -> float:
    """Return the seconds left, or raise ``TimeoutError`` when none are."""
    left = deadline - time.monotonic()
    if left <= 0:
        raise TimeoutError("the step budget is exhausted")
    return left
