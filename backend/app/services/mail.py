"""Mail delivery service.

The current step uses one SMTP sender for password reset links. The reset
email body is only the reset link, as requested. The wider notification mail
plan is in docs/MAIL-SYSTEM-PLAN.md.

SMTP is configured through environment variables:
    MAIL_FROM=no-reply@example.com
    SMTP_HOST=smtp.example.com
    SMTP_PORT=587
    SMTP_USERNAME=...
    SMTP_PASSWORD=...
    SMTP_USE_TLS=true
"""

import logging
import smtplib
from email.message import EmailMessage

from app.config import settings

logger = logging.getLogger(__name__)


def is_mail_configured() -> bool:
    return bool(settings.smtp_host and settings.mail_from)


def build_password_reset_email(to_email: str, reset_link: str) -> EmailMessage:
    """Build the reset email. The body contains only the reset link."""
    message = EmailMessage()
    message["From"] = settings.mail_from or "no-reply@localhost"
    message["To"] = to_email
    message["Subject"] = "Reset your password"
    message.set_content(reset_link)
    return message


def _deliver(message: EmailMessage) -> None:
    if settings.smtp_port == 465:
        with smtplib.SMTP_SSL(settings.smtp_host, settings.smtp_port, timeout=10) as server:
            if settings.smtp_username:
                server.login(settings.smtp_username, settings.smtp_password)
            server.send_message(message)
        return

    with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as server:
        if settings.smtp_use_tls:
            server.starttls()
        if settings.smtp_username:
            server.login(settings.smtp_username, settings.smtp_password)
        server.send_message(message)


def send_email(to_email: str, subject: str, body: str) -> bool:
    """Send one plain-text email. Returns False when SMTP is not configured."""
    if not is_mail_configured():
        logger.warning("mail_not_configured", extra={"subject": subject})
        return False

    message = EmailMessage()
    message["From"] = settings.mail_from
    message["To"] = to_email
    message["Subject"] = subject
    message.set_content(body)
    _deliver(message)
    return True


def send_password_reset_link(to_email: str, reset_link: str) -> bool:
    """Send the reset link. Returns False when SMTP is not configured."""
    message = build_password_reset_email(to_email, reset_link)
    if not is_mail_configured():
        logger.warning("mail_not_configured", extra={"kind": "password_reset"})
        return False
    _deliver(message)
    return True


def send_password_reset_link_in_background(to_email: str, reset_link: str) -> None:
    """Send a reset link from a background task.

    FastAPI runs a sync background task in a worker thread, so the SMTP
    round-trip does not block the event loop or other requests.
    """
    try:
        send_password_reset_link(to_email, reset_link)
    except Exception:
        logger.exception("password_reset_mail_failed")
