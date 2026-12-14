"""Single sign-on with OpenID Connect: the authorization code flow with PKCE.

The provider's address comes from a customer, so it is checked before we call it.
"""

import asyncio
import base64
import hashlib
import ipaddress
import json
import secrets
import socket
from typing import Any
from urllib.parse import quote, urlencode, urlsplit

import jwt
from beanie import PydanticObjectId
from httpx2 import HTTPError

from app.core.config import Settings
from app.core.crypto import DecryptionError, decrypt
from app.core.resources import Resources
from app.models.sso import SsoConnection
from app.models.user import Role, User
from app.services.auth import normalize_email

CALLBACK_PATH = "/api/v1/auth/sso/callback"
STATE_SECONDS = 10 * 60
TIMEOUT_SECONDS = 10
MAX_ANSWER_BYTES = 1_000_000
# Public keys only. "none" and shared-secret algorithms would let anyone make a token.
ALGORITHMS = ["RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512"]


class SsoError(Exception):
    """`code` tells the sign-in page what to say; the message is for logs and admins."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code


def _failed(message: str) -> SsoError:
    return SsoError("provider", message)


def redirect_uri(settings: Settings) -> str:
    return settings.app_url.rstrip("/") + CALLBACK_PATH


async def check_address(settings: Settings, url: str) -> None:
    """Refuse addresses inside our own network."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if not host or parts.username or parts.password or parts.fragment:
        raise ValueError("Enter a full address without credentials or a fragment")
    if not settings.is_production and host in settings.oidc_dev_hosts:
        return
    if parts.scheme != "https" or parts.port not in (None, 443):
        raise ValueError("The address must use https")
    try:
        found = await asyncio.get_running_loop().getaddrinfo(host, 443, type=socket.SOCK_STREAM)
    except OSError as exc:
        raise ValueError("The address cannot be found") from exc
    # A name that changes its answer afterwards still needs a valid certificate for itself.
    if not all(ipaddress.ip_address(entry[4][0]).is_global for entry in found):
        raise ValueError("The address must be public")


async def _json(resources: Resources, method: str, url: str, **options: Any) -> dict[str, Any]:
    try:
        body = bytearray()
        # Read in parts, so an endless answer cannot fill our memory.
        async with resources.http.stream(method, url, timeout=TIMEOUT_SECONDS, **options) as answer:
            answer.raise_for_status()
            async for chunk in answer.aiter_bytes():
                body += chunk
                if len(body) > MAX_ANSWER_BYTES:
                    raise _failed(f"{urlsplit(url).hostname} sent too much")
        data = json.loads(body)
    except (HTTPError, ValueError) as exc:
        raise _failed(f"{urlsplit(url).hostname} did not answer as expected") from exc
    if not isinstance(data, dict):
        raise _failed(f"{urlsplit(url).hostname} did not answer as expected")
    return data


async def discover(resources: Resources, issuer: str) -> dict[str, Any]:
    """Read the provider's published settings."""
    try:
        await check_address(resources.settings, issuer)
        url = issuer.rstrip("/") + "/.well-known/openid-configuration"
        found = await _json(resources, "GET", url)
        if found.get("issuer") != issuer:
            raise _failed(f"The provider calls itself {found.get('issuer')!r}, not {issuer!r}")
        for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            value = found.get(key)
            if not isinstance(value, str):
                raise _failed(f"The provider does not publish {key}")
            await check_address(resources.settings, value)
    except ValueError as exc:
        raise _failed(str(exc)) from exc
    return found


def _state_key(state: str) -> str:
    return f"sso:{state}"


async def start(resources: Resources, connection: SsoConnection) -> tuple[str, str]:
    """Where to send the browser, and the state that must come back with it."""
    provider = await discover(resources, connection.issuer)
    state, nonce, verifier = (secrets.token_urlsafe(32) for _ in range(3))
    saved = {"org": str(connection.org_id), "nonce": nonce, "verifier": verifier}
    await resources.redis.set(_state_key(state), json.dumps(saved), ex=STATE_SECONDS)
    digest = hashlib.sha256(verifier.encode()).digest()
    query = urlencode(
        {
            "response_type": "code",
            "client_id": connection.client_id,
            "redirect_uri": redirect_uri(resources.settings),
            "scope": "openid email profile",
            "state": state,
            "nonce": nonce,
            "code_challenge": base64.urlsafe_b64encode(digest).rstrip(b"=").decode(),
            "code_challenge_method": "S256",
        }
    )
    endpoint = provider["authorization_endpoint"]
    return f"{endpoint}{'&' if '?' in endpoint else '?'}{query}", state


async def _exchange(
    resources: Resources,
    connection: SsoConnection,
    provider: dict[str, Any],
    code: str,
    verifier: str,
) -> str:
    try:
        secret = decrypt(resources.settings, connection.org_id, connection.credentials)
    except DecryptionError as exc:
        raise _failed(str(exc)) from exc
    form = {
        "grant_type": "authorization_code",
        "code": code,
        "redirect_uri": redirect_uri(resources.settings),
        "code_verifier": verifier,
        "client_id": connection.client_id,
    }
    options: dict[str, Any] = {"data": form}
    methods = provider.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
    if "client_secret_basic" in methods:
        options["auth"] = (quote(connection.client_id, safe=""), quote(secret["secret"], safe=""))
    else:
        form["client_secret"] = secret["secret"]
    answer = await _json(resources, "POST", provider["token_endpoint"], **options)
    token = answer.get("id_token")
    if not isinstance(token, str):
        raise _failed("The provider sent no ID token")
    return token


async def _verify(
    resources: Resources,
    connection: SsoConnection,
    provider: dict[str, Any],
    token: str,
    nonce: str,
) -> dict[str, Any]:
    published = await _json(resources, "GET", provider["jwks_uri"])
    try:
        keys = jwt.PyJWKSet.from_dict(published).keys
        wanted = jwt.get_unverified_header(token).get("kid")
        matching = [key for key in keys if wanted is None or key.key_id == wanted]
        if len(matching) != 1:
            raise _failed("The provider's signing key was not found")
        claims: dict[str, Any] = jwt.decode(
            token,
            matching[0].key,
            algorithms=ALGORITHMS,
            audience=connection.client_id,
            issuer=connection.issuer,
            leeway=60,
            options={"require": ["exp", "iat", "sub", "aud", "iss"]},
        )
    except jwt.PyJWTError as exc:
        raise _failed(f"The ID token was refused: {exc}") from exc
    if claims.get("nonce") != nonce:
        raise _failed("The ID token answers a different request")
    audience = claims["aud"]
    if (
        isinstance(audience, list)
        and len(audience) > 1
        and claims.get("azp") != connection.client_id
    ):
        raise _failed("The ID token was issued to another application")
    return claims


async def _find_person(org_id: PydanticObjectId, claims: dict[str, Any]) -> User:
    """By the provider's permanent ID once known, by email only the first time.

    So a person who later takes over an email address does not take over the account.
    """
    subject = str(claims["sub"])
    user = await User.find_one({"org_id": org_id, "sso_subject": subject})
    if user is None:
        email = claims.get("email")
        if not isinstance(email, str) or claims.get("email_verified") in (False, "false"):
            raise SsoError("email", "The provider sent no verified email address")
        query = {"org_id": org_id, "email": normalize_email(email), "sso_subject": None}
        user = await User.find_one(query)
    # An organization chooses its provider, so it must never speak for a platform admin.
    if user is None or not user.active or user.role is Role.PLATFORM_ADMIN:
        raise SsoError("account", "No active account matches this sign-in")
    if user.sso_subject is None:
        await User.find_one({"_id": user.oid}).update({"$set": {"sso_subject": subject}})
    return user


async def finish(resources: Resources, state: str, code: str) -> User:
    raw = await resources.redis.getdel(_state_key(state))
    if raw is None:
        raise SsoError("expired", "The sign-in took too long or was already used")
    saved = json.loads(raw)
    org_id = PydanticObjectId(saved["org"])
    connection = await SsoConnection.find_one({"org_id": org_id})
    if connection is None:
        raise SsoError("not_configured", "Single sign-on was switched off")
    provider = await discover(resources, connection.issuer)
    token = await _exchange(resources, connection, provider, code, saved["verifier"])
    claims = await _verify(resources, connection, provider, token, saved["nonce"])
    return await _find_person(org_id, claims)


async def forget_subjects(org_id: PydanticObjectId) -> None:
    """After a change of provider the old permanent IDs mean nothing."""
    await User.find({"org_id": org_id}).update({"$unset": {"sso_subject": ""}})
