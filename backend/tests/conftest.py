import os
import re
import sys
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from importlib.util import module_from_spec, spec_from_file_location
from pathlib import Path
from typing import Any

import pytest
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient, Response

from app.core.config import Settings
from app.core.resources import Resources
from app.core.security import hash_password
from app.main import create_app
from app.models.organization import Organization
from app.models.user import Role, User
from app.services.organizations import create_organization

PASSWORD = "correct horse battery"
ORIGIN = "http://test"


@dataclass
class FakeMailer:
    sent: list[tuple[str, str, str]] = field(default_factory=list)
    headers: list[dict[str, str]] = field(default_factory=list)
    error: Exception | None = None

    async def send(
        self,
        to: str,
        subject: str,
        text: str,
        html: str | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        if self.error:
            raise self.error
        self.sent.append((to, subject, text))
        self.headers.append(headers or {})

    def subjects(self, to: str) -> list[str]:
        return [subject for address, subject, _ in self.sent if address == to]

    def token(self) -> str:
        """The token in the newest email's link."""
        match = re.search(r"#(\S+)", self.sent[-1][2])
        assert match
        return match.group(1)


@dataclass
class FakePusher:
    public_key: str | None = "key"
    sent: list[tuple[str, dict[str, Any]]] = field(default_factory=list)
    errors: dict[str, Exception] = field(default_factory=dict)  # by endpoint

    async def send(
        self, endpoint: str, p256dh: str, auth: str, payload: dict[str, Any], ttl: int
    ) -> None:
        if endpoint in self.errors:
            raise self.errors[endpoint]
        self.sent.append((endpoint, payload))


class Browser(AsyncClient):
    """Keeps cookies and sends the CSRF header, like the web app."""

    async def request(self, method: Any, url: Any, **kwargs: Any) -> Response:
        headers = dict(kwargs.pop("headers", None) or {})
        if csrf := self.cookies.get("csrf_token"):
            headers.setdefault("X-CSRF-Token", csrf)
        return await super().request(method, url, headers=headers, **kwargs)


def new_browser(app: FastAPI) -> Browser:
    return Browser(transport=ASGITransport(app=app), base_url=f"{ORIGIN}/api/v1")


@dataclass
class Org:
    organization: Organization
    admin: User


@pytest.fixture(scope="session")
async def running_app() -> AsyncIterator[FastAPI]:
    settings = Settings(
        environment="test",
        app_url=ORIGIN,
        mongo_url=os.getenv("MONGO_URL", "mongodb://localhost:27017/?directConnection=true"),
        mongo_database="event_notifier_test",
        redis_url="redis://localhost:6379/15",
        ollama_url="",
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        yield app


@pytest.fixture
async def resources(running_app: FastAPI) -> Resources:
    """Connections with empty data. Indexes stay in place."""
    resources: Resources = running_app.state.resources
    assert resources.db.name == "event_notifier_test"
    for name in await resources.db.list_collection_names():
        await resources.db[name].delete_many({})
    await resources.redis.flushdb()
    return resources


@pytest.fixture
def mailer(resources: Resources) -> FakeMailer:
    mailer = FakeMailer()
    resources.mailer = mailer
    return mailer


@pytest.fixture
def pusher(resources: Resources) -> Iterator[FakePusher]:
    original = resources.pusher
    resources.pusher = FakePusher()
    yield resources.pusher
    resources.pusher = original


def _load_mock_workday() -> Any:
    path = Path(__file__).parents[2] / "mock_workday" / "main.py"
    spec = spec_from_file_location("mock_workday_main", path)
    assert spec and spec.loader
    module = module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


@pytest.fixture
async def workday(resources: Resources) -> AsyncIterator[AsyncClient]:
    """The mock Workday with fresh data. The real connector talks to it."""
    mock = _load_mock_workday()
    original = resources.http
    async with AsyncClient(
        transport=ASGITransport(app=mock.app), base_url="http://mock-workday:8100"
    ) as client:
        resources.http = client
        yield client
    resources.http = original


@pytest.fixture
async def acme(resources: Resources, mailer: FakeMailer) -> Org:
    return await make_org(resources, "acme")


@pytest.fixture
async def globex(resources: Resources, mailer: FakeMailer) -> Org:
    return await make_org(resources, "globex")


_password_hash: list[str] = []


async def make_org(resources: Resources, slug: str, role: Role = Role.ORG_ADMIN) -> Org:
    if not _password_hash:
        _password_hash.append(await hash_password(PASSWORD))
    org, admin = await create_organization(
        resources.mongo,
        name=slug.title(),
        slug=slug,
        timezone="Europe/London",
        admin_name="Alex Admin",
        admin_email="admin@example.com",  # deliberately the same in every organization
        admin_role=role,
        password_hash=_password_hash[0],
    )
    return Org(org, admin)


async def make_user(org: Org, role: Role, email: str) -> User:
    user = User(
        org_id=org.organization.oid,
        name=email.split("@")[0],
        email=email,
        role=role,
        password_hash=org.admin.password_hash,
    )
    await user.insert()
    return user


async def sign_in(app: FastAPI, org: Org, email: str = "admin@example.com") -> Browser:
    browser = new_browser(app)
    response = await browser.post(
        "/auth/login",
        json={"organization": org.organization.slug, "email": email, "password": PASSWORD},
    )
    assert response.status_code == 204, response.text
    return browser


@pytest.fixture
async def admin(running_app: FastAPI, acme: Org) -> Browser:
    return await sign_in(running_app, acme)


@pytest.fixture
async def rival(running_app: FastAPI, globex: Org) -> Browser:
    """An admin of a different organization."""
    return await sign_in(running_app, globex)
