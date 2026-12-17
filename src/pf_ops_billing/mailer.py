"""SMTP sender: STARTTLS with a verifying context before any credential."""

from __future__ import annotations

import smtplib
import ssl
from collections.abc import Callable, Mapping
from email.message import EmailMessage
from typing import Any


class SmtpMailer:
    """Send one message through an authenticated, encrypted SMTP session."""

    def __init__(self, smtp_factory: Callable[..., Any] = smtplib.SMTP) -> None:
        """Keep the SMTP class (replaceable in tests)."""
        self._factory = smtp_factory

    def send(
        self,
        message: EmailMessage,
        *,
        config: Mapping[str, Any],
        timeout_seconds: float,
    ) -> None:
        """Send ``message`` to the configured recipient or raise."""
        context = ssl.create_default_context()  # the library default is unverified
        with self._factory(
            config["host"], config["port"], timeout=timeout_seconds
        ) as smtp:
            smtp.ehlo()
            smtp.starttls(context=context)
            smtp.ehlo()
            smtp.login(config["username"], config["password"])
            smtp.send_message(
                message, from_addr=config["from"], to_addrs=[config["to"]]
            )
