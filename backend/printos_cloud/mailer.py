"""E-mails of the service: verification, password reset, invitations, automations. Plain text."""
from __future__ import annotations

import logging
import smtplib
import ssl
from email.message import EmailMessage
from email.utils import formataddr, parseaddr
from urllib.parse import urlsplit

from .config import CloudSettings

log = logging.getLogger("printos.cloud.mail")


class Mailer:
    def __init__(self, s: CloudSettings) -> None:
        self.s = s
        self.sent: list[tuple[str, str, str]] = []       # last messages, "log" mode only (development, tests)
        self.files: list[tuple[str, bytes]] = []         # those of the last one

    def send(self, to: str, subject: str, body: str, files: list[tuple[str, bytes]] | None = None, id_: str | None = None, refuse: str | None = None) -> None:
        """`files`: HTML pages to attach. `id_`: the same for every attempt at the same message.
        `refuse`: address that a mailbox calls when its reader wants no more of them (RFC 8058)."""
        if self.s.mailer == "log":
            self.files = files or []
            self.sent = self.sent[-50:] + [(to, subject, body)]
            log.warning("e-mail not sent (PRINTOS_CLOUD_MAILER=log)\nTo: %s\nSubject: %s\n\n%s", to, subject, body)
            return
        m = EmailMessage()
        name, address = parseaddr(self.s.mail_from)
        m["From"], m["To"], m["Subject"] = formataddr((name or self.s.brand, address)), to, subject
        if id_:
            m["Message-ID"] = f"<{id_}@{urlsplit(self.s.public_url).hostname}>"
            m["Auto-Submitted"] = "auto-generated"       # no automatic reply to it
        if refuse:
            m["List-Unsubscribe"] = f"<{refuse}>"
            m["List-Unsubscribe-Post"] = "List-Unsubscribe=One-Click"
        m.set_content(body)
        for name, data in files or []:
            m.add_attachment(data.decode("utf-8"), subtype="html", filename=name)       # as text: says its encoding
        with smtplib.SMTP(self.s.smtp_host, self.s.smtp_port, timeout=20) as smtp:
            smtp.starttls(context=ssl.create_default_context())
            if self.s.smtp_user:
                smtp.login(self.s.smtp_user, self.s.smtp_password)
            smtp.send_message(m)
