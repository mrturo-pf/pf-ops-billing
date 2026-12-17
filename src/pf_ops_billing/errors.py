"""Documented failure type of the daily report."""


class ReportError(Exception):
    """A failure with an HTTP status and a documented reason code."""

    def __init__(self, status: int, code: str) -> None:
        """Store the status and the reason code (never a message with data)."""
        super().__init__(code)
        self.status = status
        self.code = code
