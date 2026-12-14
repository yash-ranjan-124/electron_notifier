"""Single sign-on, against a small provider that runs inside the test."""

import base64
import hashlib
import json
import secrets
import time
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qs, urlsplit

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI, HTTPException, Request
from httpx2 import ASGITransport, AsyncClient

from app.core.config import Settings
from app.core.resources import Resources
from app.models.sso import SsoConnection
from app.models.user import Role, User
from app.services.sso import check_address
from tests.conftest import PASSWORD, Browser, FakeMailer, Org, make_user, new_browser

pytestmark = pytest.mark.integration

ISSUER = "http://localhost:9000"
CLIENT_ID = "event-notifier"
SECRET = "provider-secret"
KEY = rsa.generate_private_key(public_exponent=65537, key_size=2048)


@dataclass
class Provider:
    claims: dict[str, Any] = field(default_factory=dict)  # overrides for the next ID token
    codes: dict[str, dict[str, str]] = field(default_factory=dict)
    key: rsa.RSAPrivateKey = KEY

    def app(self) -> FastAPI:
        app = FastAPI()

        @app.get("/.well-known/openid-configuration")
        async def discovery() -> dict[str, Any]:
            return {
                "issuer": ISSUER,
                "authorization_endpoint": f"{ISSUER}/authorize",
                "token_endpoint": f"{ISSUER}/token",
                "jwks_uri": f"{ISSUER}/keys",
            }

        @app.get("/keys")
        async def keys() -> dict[str, Any]:
            public = json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(KEY.public_key()))
            return {"keys": [public | {"kid": "one", "use": "sig"}]}

        @app.post("/token")
        async def token(request: Request) -> dict[str, str]:
            form = {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}
            code, code_verifier = form["code"], form["code_verifier"]
            saved = self.codes.pop(code, None)
            digest = hashlib.sha256(code_verifier.encode()).digest()
            challenge = base64.urlsafe_b64encode(digest).rstrip(b"=").decode()
            if saved is None or challenge != saved["code_challenge"]:
                raise HTTPException(400, "invalid_grant")
            now = int(time.time())
            claims = {
                "iss": ISSUER,
                "aud": CLIENT_ID,
                "iat": now,
                "exp": now + 300,
                "nonce": saved["nonce"],
                **self.claims,
            }
            return {"id_token": jwt.encode(claims, self.key, "RS256", headers={"kid": "one"})}

        return app

    def approve(self, authorize_url: str) -> dict[str, str]:
        """What happens when the person signs in at the provider."""
        query = {k: v[0] for k, v in parse_qs(urlsplit(authorize_url).query).items()}
        assert query["code_challenge_method"] == "S256"
        assert query["redirect_uri"] == "http://test/api/v1/auth/sso/callback"
        code = secrets.token_urlsafe(8)
        self.codes[code] = query
        return {"code": code, "state": query["state"]}


@pytest.fixture
async def provider(resources: Resources) -> AsyncIterator[Provider]:
    fake = Provider(claims={"sub": "u-1", "email": "Emp@Example.com", "email_verified": True})
    original = resources.http
    async with AsyncClient(transport=ASGITransport(app=fake.app()), base_url=ISSUER) as client:
        resources.http = client
        yield fake
    resources.http = original


CONFIG = {"issuer": ISSUER, "client_id": CLIENT_ID, "client_secret": SECRET}


@pytest.fixture
async def configured(admin: Browser, provider: Provider) -> Provider:
    response = await admin.put("/org/sso", json=CONFIG)
    assert response.status_code == 200, response.text
    return provider


async def attempt(app: FastAPI, provider: Provider) -> tuple[Browser, str]:
    """Go through the flow. Returns the browser and where it was finally sent."""
    browser = new_browser(app)
    started = await browser.get("/auth/sso/start", params={"organization": "acme"})
    assert started.status_code == 303
    answer = provider.approve(started.headers["location"])
    done = await browser.get("/auth/sso/callback", params=answer)
    return browser, done.headers["location"]


async def test_signing_in(running_app: FastAPI, acme: Org, configured: Provider) -> None:
    await make_user(acme, Role.EMPLOYEE, "emp@example.com")
    browser, location = await attempt(running_app, configured)
    assert location == "http://test/"
    assert (await browser.get("/auth/me")).json()["email"] == "emp@example.com"


async def test_the_secret_is_encrypted_and_kept(admin: Browser, configured: Provider) -> None:
    stored = await SsoConnection.find_one()
    assert stored and SECRET not in stored.credentials
    shown = (await admin.get("/org/sso")).json()
    assert SECRET not in json.dumps(shown)

    kept = {"issuer": ISSUER, "client_id": CLIENT_ID, "required": True}
    assert (await admin.put("/org/sso", json=kept)).status_code == 200
    moved = {"issuer": ISSUER, "client_id": "other"}
    assert (await admin.put("/org/sso", json=moved)).status_code == 422
    assert (await admin.delete("/org/sso")).status_code == 204
    assert (await admin.get("/org/sso")).json()["configured"] is False


async def test_a_reused_email_address_does_not_take_over(
    running_app: FastAPI, acme: Org, configured: Provider
) -> None:
    await make_user(acme, Role.EMPLOYEE, "emp@example.com")
    assert (await attempt(running_app, configured))[1] == "http://test/"
    configured.claims["sub"] = "somebody-else"
    assert "sso_error=account" in (await attempt(running_app, configured))[1]


@pytest.mark.parametrize(
    ("claims", "error"),
    [
        ({"aud": "another-app"}, "provider"),
        ({"iss": "http://localhost:9999"}, "provider"),
        ({"nonce": "replayed"}, "provider"),
        ({"exp": 1}, "provider"),
        ({"aud": [CLIENT_ID, "x"], "azp": "x"}, "provider"),
        ({"email_verified": False}, "email"),
        ({"email": "stranger@example.com"}, "account"),
    ],
)
async def test_refused_tokens(
    running_app: FastAPI, acme: Org, configured: Provider, claims: dict[str, Any], error: str
) -> None:
    await make_user(acme, Role.EMPLOYEE, "emp@example.com")
    configured.claims.update(claims)
    browser, location = await attempt(running_app, configured)
    assert f"sso_error={error}" in location
    assert (await browser.get("/auth/me")).status_code == 401


async def test_a_forged_signature_is_refused(
    running_app: FastAPI, acme: Org, configured: Provider
) -> None:
    await make_user(acme, Role.EMPLOYEE, "emp@example.com")
    configured.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert "sso_error=provider" in (await attempt(running_app, configured))[1]


async def test_never_speaks_for_a_platform_admin(
    running_app: FastAPI, acme: Org, configured: Provider
) -> None:
    await make_user(acme, Role.PLATFORM_ADMIN, "emp@example.com")
    assert "sso_error=account" in (await attempt(running_app, configured))[1]


async def test_the_answer_must_come_to_the_browser_that_asked(
    running_app: FastAPI, acme: Org, configured: Provider
) -> None:
    await make_user(acme, Role.EMPLOYEE, "emp@example.com")
    attacker, victim = new_browser(running_app), new_browser(running_app)
    started = await attacker.get("/auth/sso/start", params={"organization": "acme"})
    answer = configured.approve(started.headers["location"])
    done = await victim.get("/auth/sso/callback", params=answer)
    assert "sso_error=expired" in done.headers["location"]
    assert (await victim.get("/auth/me")).status_code == 401


async def test_when_required_employees_cannot_use_email_or_passwords(
    running_app: FastAPI, acme: Org, admin: Browser, mailer: FakeMailer, configured: Provider
) -> None:
    await make_user(acme, Role.EMPLOYEE, "emp@example.com")
    account = {"organization": "acme", "email": "emp@example.com"}
    browser = new_browser(running_app)
    assert (await browser.post("/auth/magic-link", json=account)).status_code == 202
    early = mailer.token()
    assert (await admin.put("/org/sso", json=CONFIG | {"required": True})).status_code == 200

    sent = len(mailer.sent)
    assert (await browser.post("/auth/magic-link", json=account)).status_code == 202
    assert len(mailer.sent) == sent
    login = account | {"password": PASSWORD}
    assert (await browser.post("/auth/login", json=login)).status_code == 403
    assert (await browser.post("/auth/verify", json={"token": early})).status_code == 403
    # Administrators keep a way in.
    own = login | {"email": "admin@example.com"}
    assert (await browser.post("/auth/login", json=own)).status_code == 204


async def test_start_without_a_provider(running_app: FastAPI, acme: Org) -> None:
    response = await new_browser(running_app).get(
        "/auth/sso/start", params={"organization": "nobody"}
    )
    assert "sso_error=not_configured" in response.headers["location"]


@pytest.mark.parametrize(
    "url",
    [
        "http://idp.example.com",
        "https://localhost",
        "https://127.0.0.1",
        "https://10.0.0.5/realm",
        "https://169.254.169.254/latest",
        "https://[::1]/",
        "https://user:pw@8.8.8.8/",
        "https://8.8.8.8:8443/",
    ],
)
async def test_provider_addresses_inside_the_network_are_refused(url: str) -> None:
    settings = Settings(
        environment="production",
        secret_key="s" * 40,  # type: ignore[arg-type]
        encryption_keys=["e" * 40],  # type: ignore[list-item]
        vapid_private_key="",  # type: ignore[arg-type]
    )
    with pytest.raises(ValueError):
        await check_address(settings, url)


async def test_public_addresses_are_allowed() -> None:
    await check_address(Settings(environment="test"), "https://8.8.8.8/realm")


async def test_changing_provider_forgets_the_old_ids(
    running_app: FastAPI, acme: Org, admin: Browser, configured: Provider
) -> None:
    user = await make_user(acme, Role.EMPLOYEE, "emp@example.com")
    await attempt(running_app, configured)
    linked = await User.get(user.oid)
    assert linked and linked.sso_subject == "u-1"
    await admin.delete("/org/sso")
    unlinked = await User.get(user.oid)
    assert unlinked and unlinked.sso_subject is None
