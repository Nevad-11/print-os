"""E-mails of the service: verification, password reset, invitations. Plain text."""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage

from .config import CloudSettings

log = logging.getLogger("printos.cloud.mail")


class Mailer:
    def __init__(self, s: CloudSettings) -> None:
        self.s = s
        self.sent: list[tuple[str, str, str]] = []       # last messages, "log" mode only (development, tests)

    def send(self, to: str, subject: str, body: str) -> None:
        if self.s.mailer == "log":
            self.sent = self.sent[-50:] + [(to, subject, body)]
            log.warning("e-mail not sent (PRINTOS_CLOUD_MAILER=log)\nTo: %s\nSubject: %s\n\n%s", to, subject, body)
            return
        m = EmailMessage()
        m["From"], m["To"], m["Subject"] = self.s.mail_from, to, subject
        m.set_content(body)
        with smtplib.SMTP(self.s.smtp_host, self.s.smtp_port, timeout=20) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            if self.s.smtp_user:
                smtp.login(self.s.smtp_user, self.s.smtp_password)
            smtp.send_message(m)
