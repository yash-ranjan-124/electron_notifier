"""Web Push: RFC 8291 encryption and RFC 8292 (VAPID) identification."""

import json
import os
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import timedelta
from typing import Any, Protocol
from urllib.parse import urlsplit

import jwt
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from httpx2 import AsyncClient

from app.channels.base import DeliveryRefusedError, SubscriptionGoneError
from app.core.config import Settings
from app.models.base import utcnow

CURVE = ec.SECP256R1()
RECORD_SIZE = 4096
TOKEN_LIFETIME = timedelta(hours=12)


class TemporaryPushError(Exception):
    """The push service could not take the message now."""


def decode(value: str) -> bytes:
    return urlsafe_b64decode(value + "=" * (-len(value) % 4))


def encode(value: bytes) -> str:
    return urlsafe_b64encode(value).rstrip(b"=").decode()


def private_key(value: str) -> ec.EllipticCurvePrivateKey:
    return ec.derive_private_key(int.from_bytes(decode(value)), CURVE)


def public_bytes(key: ec.EllipticCurvePrivateKey) -> bytes:
    return key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)


def check_subscription(settings: Settings, endpoint: str, p256dh: str, auth: str) -> None:
    """Raise ValueError unless this is a known push service with usable keys.

    The endpoint comes from a browser, and we send requests to it. Without this check
    anyone signed in could aim those requests at our own network.
    """
    parts = urlsplit(endpoint)
    host = (parts.hostname or "").lower()
    trusted = any(host == domain or host.endswith(f".{domain}") for domain in settings.push_domains)
    if parts.scheme != "https" or parts.port not in (None, 443) or parts.username or not trusted:
        raise ValueError("This browser's push service is not supported")
    ec.EllipticCurvePublicKey.from_encoded_point(CURVE, decode(p256dh))
    if len(decode(auth)) != 16:
        raise ValueError("Invalid push subscription")


def _derive(salt: bytes, secret: bytes, info: bytes, length: int) -> bytes:
    return HKDF(algorithm=SHA256(), length=length, salt=salt, info=info).derive(secret)


def encrypt(
    plaintext: bytes,
    p256dh: str,
    auth: str,
    *,
    salt: bytes | None = None,
    sender: ec.EllipticCurvePrivateKey | None = None,
) -> bytes:
    """Encrypt for one browser. Only tests fix the salt and sender key."""
    salt = salt or os.urandom(16)
    sender = sender or ec.generate_private_key(CURVE)
    receiver_bytes, sender_bytes = decode(p256dh), public_bytes(sender)
    receiver = ec.EllipticCurvePublicKey.from_encoded_point(CURVE, receiver_bytes)
    shared = sender.exchange(ec.ECDH(), receiver)
    info = b"WebPush: info\0" + receiver_bytes + sender_bytes
    secret = _derive(decode(auth), shared, info, 32)
    key = _derive(salt, secret, b"Content-Encoding: aes128gcm\0", 16)
    nonce = _derive(salt, secret, b"Content-Encoding: nonce\0", 12)
    header = salt + RECORD_SIZE.to_bytes(4) + len(sender_bytes).to_bytes(1) + sender_bytes
    return header + AESGCM(key).encrypt(nonce, plaintext + b"\x02", None)


class Pusher(Protocol):
    public_key: str | None

    async def send(
        self, endpoint: str, p256dh: str, auth: str, payload: dict[str, Any], ttl: int
    ) -> None: ...


class WebPusher:
    def __init__(self, settings: Settings, http: AsyncClient) -> None:
        self.http = http
        self.contact = settings.vapid_contact
        secret = settings.vapid_private_key.get_secret_value()
        self.key = private_key(secret) if secret else None
        self.public_key = encode(public_bytes(self.key)) if self.key else None

    def _authorization(self, endpoint: str) -> str:
        parts = urlsplit(endpoint)
        claims = {
            "aud": f"{parts.scheme}://{parts.netloc}",
            "exp": utcnow() + TOKEN_LIFETIME,
            "sub": self.contact,
        }
        assert self.key is not None  # noqa: S101 - send() checks it
        return f"vapid t={jwt.encode(claims, self.key, algorithm='ES256')}, k={self.public_key}"

    async def send(
        self, endpoint: str, p256dh: str, auth: str, payload: dict[str, Any], ttl: int
    ) -> None:
        if self.key is None:
            raise DeliveryRefusedError("Push is switched off")
        response = await self.http.post(
            endpoint,
            content=encrypt(json.dumps(payload).encode(), p256dh, auth),
            headers={
                "Authorization": self._authorization(endpoint),
                "Content-Encoding": "aes128gcm",
                "Content-Type": "application/octet-stream",
                "TTL": str(ttl),
            },
        )
        code = response.status_code
        if code in (404, 410):
            raise SubscriptionGoneError
        if code == 429 or code >= 500:
            raise TemporaryPushError(f"The push service answered {code}")
        if not response.is_success:
            raise DeliveryRefusedError(f"The push service answered {code}")
