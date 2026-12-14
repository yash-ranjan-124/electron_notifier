"""Reads bounce and complaint reports that email providers post to us.

Replaying an old report has no further effect, so timestamps are not checked.
"""

import hashlib
import hmac
import json
import re
from base64 import b64decode
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from beanie import PydanticObjectId
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import load_der_public_key

from app.channels.email import BAD_ADDRESS
from app.core.config import Settings

# We send each email with the Message-ID <delivery id@domain>.
MESSAGE_ID = re.compile(r"<?([0-9a-f]{24})@")


class InvalidReportError(Exception):
    """Not signed by the provider, or not in its format."""


@dataclass(frozen=True)
class EmailReport:
    address: str
    delivery_id: PydanticObjectId | None  # None if the provider replaced our Message-ID
    reason: str
    complaint: bool = False  # marked as spam, rather than bounced
    bad_address: bool = False


def _delivery_id(message_id: object) -> PydanticObjectId | None:
    match = MESSAGE_ID.match(str(message_id))
    return PydanticObjectId(match.group(1)) if match else None


def _sendgrid(settings: Settings, headers: Mapping[str, str], body: bytes) -> list[EmailReport]:
    key = load_der_public_key(b64decode(settings.sendgrid_public_key))
    if not isinstance(key, ec.EllipticCurvePublicKey):
        raise TypeError("SENDGRID_PUBLIC_KEY is not an elliptic curve key")
    timestamp = headers.get("x-twilio-email-event-webhook-timestamp", "")
    signature = b64decode(headers.get("x-twilio-email-event-webhook-signature", ""))
    key.verify(signature, timestamp.encode() + body, ec.ECDSA(SHA256()))
    reports = []
    for event in json.loads(body):
        kind = event["event"]
        # Other bounces are "blocked": temporary, and not about the address.
        bounced = kind == "bounce" and event.get("type") == "bounce"
        if not (bounced or kind in ("dropped", "spamreport")):
            continue
        reports.append(
            EmailReport(
                address=event["email"],
                delivery_id=_delivery_id(event.get("smtp-id")),
                reason=event.get("reason") or "Marked as spam",
                complaint=kind == "spamreport",
                bad_address=bounced and event.get("bounce_classification") == "Invalid Address",
            )
        )
    return reports


def _mailgun(settings: Settings, headers: Mapping[str, str], body: bytes) -> list[EmailReport]:
    data = json.loads(body)
    signed = data["signature"]
    expected = hmac.new(
        settings.mailgun_signing_key.get_secret_value().encode(),
        f"{signed['timestamp']}{signed['token']}".encode(),
        hashlib.sha256,
    ).hexdigest()
    if not hmac.compare_digest(expected.encode(), str(signed["signature"]).encode()):
        raise InvalidSignature
    event = data["event-data"]
    complaint = event["event"] == "complained"
    if not complaint and (event["event"] != "failed" or event.get("severity") != "permanent"):
        return []
    status: dict[str, Any] = event.get("delivery-status") or {}
    reason = f"{status.get('enhanced-code') or ''} {status.get('message') or ''}".strip()
    return [
        EmailReport(
            address=event["recipient"],
            delivery_id=_delivery_id(event["message"]["headers"].get("message-id")),
            reason="Marked as spam" if complaint else reason or "Permanent failure",
            complaint=complaint,
            bad_address=not complaint and BAD_ADDRESS.search(reason) is not None,
        )
    ]


Reader = Callable[[Settings, Mapping[str, str], bytes], list[EmailReport]]


def reader_for(settings: Settings, provider: str) -> Reader | None:
    """None unless this provider's key is configured."""
    if provider == "sendgrid" and settings.sendgrid_public_key:
        return _sendgrid
    if provider == "mailgun" and settings.mailgun_signing_key.get_secret_value():
        return _mailgun
    return None


def read_reports(
    reader: Reader, settings: Settings, headers: Mapping[str, str], body: bytes
) -> list[EmailReport]:
    try:
        return reader(settings, headers, body)
    except (InvalidSignature, ValueError, KeyError, TypeError, AttributeError) as exc:
        raise InvalidReportError from exc
