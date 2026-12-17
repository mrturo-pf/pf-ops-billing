"""Contract: the email message, the SMTP sender (STARTTLS) and mail failures.

The real sender is ``pf_ops_billing.mailer.SmtpMailer(smtp_factory=smtplib.SMTP)``
with ``send(message, *, config, timeout_seconds)``; tests inject a fake SMTP class.
"""

from __future__ import annotations

import smtplib
import ssl
from email.message import EmailMessage
from typing import Any

import pytest
from billing_support import (
    PASSWORD,
    RECIPIENT,
    RID,
    SENDER,
    build_env,
    html_of,
    reason,
    smtp_payload,
    text_of,
    tot,
)


def make_fake_smtp(starttls_error: Exception | None = None) -> type:
    """Build a fake ``smtplib.SMTP`` class that records everything."""

    class FakeSMTP:
        instances: list[FakeSMTP] = []

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            """Record the constructor arguments."""
            self.host = kwargs.get("host", args[0] if args else None)
            self.port = kwargs.get("port", args[1] if len(args) > 1 else None)
            self.timeout = kwargs.get("timeout")
            self.calls: list[tuple[str, tuple, dict]] = []
            FakeSMTP.instances.append(self)

        def __enter__(self) -> FakeSMTP:
            """Enter the context."""
            return self

        def __exit__(self, *exc: object) -> None:
            """Leave the context."""
            self.calls.append(("exit", (), {}))

        def ehlo(self, *a: Any, **k: Any) -> tuple[int, bytes]:
            """Record EHLO."""
            self.calls.append(("ehlo", a, k))
            return 250, b"ok"

        def starttls(self, *a: Any, **k: Any) -> tuple[int, bytes]:
            """Record STARTTLS, or fail."""
            self.calls.append(("starttls", a, k))
            if starttls_error:
                raise starttls_error
            return 220, b"ready"

        def login(self, *a: Any, **k: Any) -> tuple[int, bytes]:
            """Record the login."""
            self.calls.append(("login", a, k))
            return 235, b"ok"

        def send_message(self, *a: Any, **k: Any) -> dict:
            """Record the send."""
            self.calls.append(("send_message", a, k))
            return {}

        def sendmail(self, *a: Any, **k: Any) -> dict:
            """Record the send."""
            self.calls.append(("sendmail", a, k))
            return {}

        def quit(self) -> tuple[int, bytes]:
            """Record QUIT."""
            self.calls.append(("quit", (), {}))
            return 221, b"bye"

        def close(self) -> None:
            """Record close."""
            self.calls.append(("close", (), {}))

        def names(self) -> list[str]:
            """Return the ordered call names."""
            return [c[0] for c in self.calls]

    return FakeSMTP


def message() -> EmailMessage:
    """Build a minimal message like the service builds."""
    msg = EmailMessage()
    msg["From"] = SENDER
    msg["To"] = RECIPIENT
    msg["Subject"] = "[PF] Cloud cost 2026-12-17 " + RID
    msg.set_content("plain")
    msg.add_alternative("<p>html</p>", subtype="html")
    return msg


def sender(fake: type) -> Any:
    """Wire the real mailer to a fake SMTP class."""
    from pf_ops_billing.mailer import SmtpMailer

    return SmtpMailer(smtp_factory=fake)


def test_mailer_uses_starttls_with_the_default_context(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """``ssl.create_default_context()`` is called and its result goes to STARTTLS."""
    seen: list[tuple] = []
    sentinel = object()

    def fake_context(*args: Any, **kwargs: Any) -> object:
        seen.append((args, kwargs))
        return sentinel

    monkeypatch.setattr(ssl, "create_default_context", fake_context)
    fake = make_fake_smtp()
    sender(fake).send(message(), config=smtp_payload(), timeout_seconds=20)
    smtp = fake.instances[0]
    starttls = next(c for c in smtp.calls if c[0] == "starttls")
    assert seen == [((), {})]
    assert starttls[2].get("context") is sentinel


def test_mailer_context_verifies_certificates() -> None:
    """The context handed to STARTTLS verifies the certificate and host name."""
    fake = make_fake_smtp()
    sender(fake).send(message(), config=smtp_payload(), timeout_seconds=20)
    starttls = next(c for c in fake.instances[0].calls if c[0] == "starttls")
    context = starttls[2]["context"]
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname is True


def test_mailer_orders_starttls_before_login_before_send() -> None:
    """Credentials are never sent before the channel is encrypted."""
    fake = make_fake_smtp()
    sender(fake).send(message(), config=smtp_payload(), timeout_seconds=20)
    names = fake.instances[0].names()
    assert names.index("starttls") < names.index("login")
    send = "send_message" if "send_message" in names else "sendmail"
    assert names.index("login") < names.index(send)


def test_mailer_connects_with_host_port_timeout_and_logs_in() -> None:
    """Host, port and timeout come from the settings; login uses the secret."""
    fake = make_fake_smtp()
    sender(fake).send(message(), config=smtp_payload(), timeout_seconds=20)
    smtp = fake.instances[0]
    assert (smtp.host, smtp.port, smtp.timeout) == ("smtp.example.test", 587, 20)
    login = next(c for c in smtp.calls if c[0] == "login")
    assert (login[1] or (login[2]["user"], login[2]["password"])) == (
        "mailer-user",
        PASSWORD,
    )


def test_mailer_sends_to_the_single_configured_recipient() -> None:
    """Exactly one recipient, the configured one."""
    fake = make_fake_smtp()
    sender(fake).send(message(), config=smtp_payload(), timeout_seconds=20)
    send = next(
        c for c in fake.instances[0].calls if c[0] in {"send_message", "sendmail"}
    )
    if send[0] == "send_message":
        recipients = send[2].get("to_addrs") or [send[1][0]["To"]]
    else:
        recipients = send[1][1] if len(send[1]) > 1 else send[2]["to_addrs"]
    assert list(recipients if not isinstance(recipients, str) else [recipients]) == [
        RECIPIENT
    ]


def test_mailer_fails_closed_when_starttls_fails() -> None:
    """A STARTTLS failure raises and never logs in or sends."""
    fake = make_fake_smtp(starttls_error=smtplib.SMTPException("no tls"))
    with pytest.raises(Exception):  # noqa: B017 - any failure type is accepted
        sender(fake).send(message(), config=smtp_payload(), timeout_seconds=20)
    names = fake.instances[0].names()
    assert "login" not in names
    assert "send_message" not in names and "sendmail" not in names


# --- the message built by the service --------------------------------------


def test_message_has_one_recipient_subject_and_both_alternatives() -> None:
    """From and To come from the settings; plain and HTML alternatives exist."""
    env = build_env()
    assert env.post(headers={"X-Request-ID": RID}).status_code == 200
    sent = env.mailer.sent[0]
    msg = sent.message
    assert msg["From"] == SENDER
    assert msg["To"] == RECIPIENT
    assert msg["Cc"] is None and msg["Bcc"] is None
    assert msg["Subject"] == f"[PF] Cloud cost 2026-12-17 {RID}"
    assert text_of(msg).strip()
    assert "<" in html_of(msg)
    assert sent.config["host"] == "smtp.example.test"


def test_subject_carries_the_critical_prefix() -> None:
    """A critical alert prefixes the subject."""
    env = build_env(thresholds=[tot("monthly", "critical", 1)])
    assert env.post(headers={"X-Request-ID": RID}).status_code == 200
    subject = env.mailer.sent[0].message["Subject"]
    assert subject == f"[critical] [PF] Cloud cost 2026-12-17 {RID}"


def test_subject_has_no_amount_or_recipient() -> None:
    """Subject, From and To headers never show an amount."""
    env = build_env(thresholds=[tot("monthly", "critical", 1)])
    env.post(headers={"X-Request-ID": RID})
    subject = env.mailer.sent[0].message["Subject"]
    for figure in ("7191", "7,191", "3701", "3,701", "7191.35"):
        assert figure not in subject
    assert RECIPIENT not in subject


# --- mail failure -----------------------------------------------------------


def test_mail_failure_is_smtp_unavailable() -> None:
    """A mailer that raises is 503 ``smtp_unavailable``."""
    env = build_env(mail_error=RuntimeError("535 auth failed"))
    response = env.post()
    assert response.status_code == 503
    assert reason(response) == "smtp_unavailable"
    assert env.mailer.sent == []


def test_mail_failure_still_arms_the_minimum_interval() -> None:
    """A send attempt arms the interval even if the mail fails; a retry waits."""
    env = build_env(mail_error=RuntimeError("timeout"), interval=600)
    assert env.post().status_code == 503
    env.mailer.error = None
    immediate = env.post()
    assert immediate.status_code == 429
    assert reason(immediate) == "too_soon"
    assert len(env.billing.calls) == 1
    assert env.mailer.sent == []
    env.clock.advance(seconds=601)
    later = env.post()
    assert later.status_code == 200
    assert later.json()["status"] == "sent"
    assert len(env.mailer.sent) == 1
    assert len(env.billing.calls) == 2
