import re
from email.message import EmailMessage
from email.policy import SMTP
from email.utils import parseaddr
from typing import Protocol

import aiosmtplib

from app.channels.base import DeliveryRefusedError
from app.core.config import Settings

# Enhanced status codes that mean the address itself is wrong. A plain 550 can also be
# a spam or policy block, which says nothing about the address.
BAD_ADDRESS = re.compile(r"\b5\.1\.(1|2|3|6|10)\b")


class Mailer(Protocol):
    async def send(
        self,
        to: str,
        subject: str,
        text: str,
        html: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None: ...


# The default limit of 78 makes Python encode a long link in List-Unsubscribe, and mail
# programs then cannot read it. The standard allows 998.
POLICY = SMTP.clone(max_line_length=998)


def build_message(
    sender: str, to: str, subject: str, text: str, html: str | None, headers: dict[str, str]
) -> EmailMessage:
    message = EmailMessage(policy=POLICY)
    message["From"] = sender
    message["To"] = to
    message["Subject"] = subject
    for name, value in headers.items():
        message[name] = value
    message.set_content(text, cte="quoted-printable")
    if html is not None:
        message.add_alternative(html, subtype="html", cte="quoted-printable")
    return message


class SmtpMailer:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    async def send(
        self,
        to: str,
        subject: str,
        text: str,
        html: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        settings = self.settings
        message = build_message(settings.email_from, to, subject, text, html, headers or {})
        password = settings.smtp_password
        try:
            await aiosmtplib.send(
                # Bytes, because aiosmtplib would write a message object with the default limit.
                message.as_bytes(),
                sender=parseaddr(settings.email_from)[1],
                recipients=[to],
                hostname=settings.smtp_host,
                port=settings.smtp_port,
                username=settings.smtp_username,
                password=password.get_secret_value() if password else None,
                use_tls=settings.smtp_tls == "tls",
                start_tls=settings.smtp_tls == "starttls",
                timeout=15,
            )
        except aiosmtplib.SMTPRecipientsRefused as exc:
            refused = exc.recipients[0]
            if refused.code < 500:
                raise
            bad = BAD_ADDRESS.search(refused.message) is not None
            raise DeliveryRefusedError(refused.message, bad_address=bad) from exc
        except aiosmtplib.SMTPDataError as exc:
            if exc.code < 500:
                raise
            raise DeliveryRefusedError(exc.message) from exc
