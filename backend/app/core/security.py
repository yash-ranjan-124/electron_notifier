import asyncio
import hashlib
import hmac
import secrets
from datetime import timedelta
from enum import StrEnum

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError
from beanie import PydanticObjectId

from app.core.config import Settings
from app.models.base import utcnow

_hasher = PasswordHasher()
# Checked when an account is missing, so response time does not reveal which emails exist.
_DUMMY_HASH = _hasher.hash(secrets.token_urlsafe())


async def hash_password(password: str) -> str:
    return await asyncio.to_thread(_hasher.hash, password)


async def verify_password(password: str, password_hash: str | None) -> bool:
    def check() -> bool:
        try:
            _hasher.verify(password_hash or _DUMMY_HASH, password)
        except (VerificationError, InvalidHashError):
            return False
        return password_hash is not None

    return await asyncio.to_thread(check)


def new_token() -> tuple[str, str]:
    """A random token and the hash to store for it."""
    token = secrets.token_urlsafe(32)
    return token, hash_token(token)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def create_access_token(settings: Settings, session_id: PydanticObjectId) -> str:
    expires = utcnow() + timedelta(minutes=settings.access_token_minutes)
    return jwt.encode(
        {"sid": str(session_id), "exp": expires, "aud": "access"},
        settings.secret_key.get_secret_value(),
        algorithm="HS256",
    )


def read_access_token(settings: Settings, token: str) -> PydanticObjectId | None:
    try:
        claims = jwt.decode(
            token,
            settings.secret_key.get_secret_value(),
            algorithms=["HS256"],
            audience="access",
            options={"require": ["exp", "sid"]},
        )
    except jwt.InvalidTokenError:
        return None
    return PydanticObjectId(claims["sid"])


class LinkPurpose(StrEnum):
    """Keeps a link made for one thing from working for another."""

    UNSUBSCRIBE = "unsubscribe"
    CLICK = "click"


def create_link_token(
    settings: Settings, purpose: LinkPurpose, delivery_id: PydanticObjectId
) -> str:
    """Never expires: the links in an old email have to keep working."""
    key = settings.secret_key.get_secret_value()
    return jwt.encode({"did": str(delivery_id), "aud": purpose.value}, key, algorithm="HS256")


def read_link_token(
    settings: Settings, purpose: LinkPurpose, token: str
) -> PydanticObjectId | None:
    try:
        claims = jwt.decode(
            token,
            settings.secret_key.get_secret_value(),
            algorithms=["HS256"],
            audience=purpose.value,
            options={"require": ["did"]},
        )
    except jwt.InvalidTokenError:
        return None
    return PydanticObjectId(claims["did"])


def csrf_token(settings: Settings, session_id: PydanticObjectId) -> str:
    key = settings.secret_key.get_secret_value().encode()
    return hmac.new(key, f"csrf:{session_id}".encode(), hashlib.sha256).hexdigest()
