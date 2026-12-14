"""Encryption for customer credentials stored in the database."""

import base64
import hashlib
import json

from beanie import PydanticObjectId
from cryptography.fernet import Fernet, InvalidToken, MultiFernet

from app.core.config import Settings


class DecryptionError(Exception):
    pass


def _cipher(settings: Settings) -> MultiFernet:
    """The first key encrypts. The others still decrypt, which allows rotation."""
    digests = (
        hashlib.sha256(key.get_secret_value().encode()).digest() for key in settings.encryption_keys
    )
    return MultiFernet([Fernet(base64.urlsafe_b64encode(digest)) for digest in digests])


def encrypt(settings: Settings, org_id: PydanticObjectId, values: dict[str, str]) -> str:
    payload = json.dumps({"org": str(org_id), "values": values}).encode()
    return _cipher(settings).encrypt(payload).decode()


def decrypt(settings: Settings, org_id: PydanticObjectId, token: str) -> dict[str, str]:
    """Also checks the organization, so a copied value is useless in another one."""
    try:
        payload = json.loads(_cipher(settings).decrypt(token))
    except InvalidToken as exc:
        raise DecryptionError("Stored credentials cannot be read with the current keys") from exc
    if payload["org"] != str(org_id):
        raise DecryptionError("Stored credentials belong to another organization")
    values: dict[str, str] = payload["values"]
    return values
