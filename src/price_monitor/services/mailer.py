"""Send plain-text email over SMTP and remember whether the last attempt worked.

Every email the service sends (price alerts, buy/wait advice, collection
reports) goes through ``send_smtp``, so the Alerts page can tell the user when
email delivery is failing and why, instead of only saying it is configured.
"""

from __future__ import annotations

import smtplib
import ssl
import threading
from datetime import datetime, timezone
from email.message import EmailMessage
from typing import Any, Iterable

from ..config import (
    ALERT_SMTP_FROM,
    ALERT_SMTP_HOST,
    ALERT_SMTP_PASSWORD,
    ALERT_SMTP_PORT,
    ALERT_SMTP_USE_TLS,
    ALERT_SMTP_USER,
    ALERT_WEBHOOK_TIMEOUT_SECONDS,
)

_LOCK = threading.Lock()
_HEALTH: dict[str, Any] = {"status": "unknown", "at": None, "problem": None}


class EmailDeliveryError(RuntimeError):
    """An SMTP failure, with a message a non-technical user can act on."""


def _now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


def _record(status: str, problem: str | None = None) -> None:
    with _LOCK:
        _HEALTH.update(status=status, at=_now(), problem=problem)


def email_health() -> dict[str, Any]:
    """The outcome of the most recent email attempt since the service started."""
    with _LOCK:
        return dict(_HEALTH)


def reset_email_health() -> None:
    with _LOCK:
        _HEALTH.update(status="unknown", at=None, problem=None)


def _gmail(host: str) -> bool:
    return host.lower().endswith(("gmail.com", "googlemail.com"))


def send_smtp(
    *,
    host: str,
    port: int,
    user: str,
    password: str,
    sender: str,
    use_tls: bool,
    recipients: Iterable[str],
    subject: str,
    body: str,
) -> None:
    """Send one message, raising EmailDeliveryError with a readable reason."""
    recipients = [address for address in recipients if address]
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = sender
    message["To"] = ", ".join(recipients)
    message.set_content(body)
    stage = "connect"
    try:
        with smtplib.SMTP(host, port, timeout=ALERT_WEBHOOK_TIMEOUT_SECONDS) as server:
            if use_tls:
                stage = "tls"
                server.starttls(context=ssl.create_default_context())
            if user:
                stage = "login"
                server.login(user, password)
            stage = "send"
            server.send_message(message)
    except Exception as exc:
        if stage == "connect":
            problem = f"Could not reach the mail server {host}:{port}. Check the SMTP host, port and internet connection."
        elif stage == "tls":
            problem = f"The secure connection to {host} failed. Check the SMTP port and TLS setting."
        elif stage == "login":
            problem = "The mail server rejected the login."
            if _gmail(host):
                problem += " Gmail needs a 16-letter app password, not your normal password."
            else:
                problem += " Check the SMTP user name and password."
        else:
            problem = f"The mail server refused the message: {exc}"
        _record("failing", problem)
        raise EmailDeliveryError(problem) from exc
    _record("ok")


def smtp_ready() -> bool:
    sender = ALERT_SMTP_FROM or ALERT_SMTP_USER
    return bool(ALERT_SMTP_HOST and sender and (not ALERT_SMTP_USER or ALERT_SMTP_PASSWORD))


def send_email(recipients: tuple[str, ...] | list[str], subject: str, body: str) -> None:
    """Send through the SMTP account configured for alerts."""
    if not (recipients and smtp_ready()):
        raise RuntimeError("Email recipient or SMTP settings are incomplete")
    send_smtp(
        host=ALERT_SMTP_HOST,
        port=ALERT_SMTP_PORT,
        user=ALERT_SMTP_USER,
        password=ALERT_SMTP_PASSWORD,
        sender=ALERT_SMTP_FROM or ALERT_SMTP_USER,
        use_tls=ALERT_SMTP_USE_TLS,
        recipients=recipients,
        subject=subject,
        body=body,
    )
