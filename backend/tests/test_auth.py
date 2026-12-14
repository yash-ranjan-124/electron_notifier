from datetime import timedelta

import pytest
from fastapi import FastAPI

from app.models.base import utcnow
from app.models.user import EmailToken, Role, Session, User
from tests.conftest import PASSWORD, Browser, FakeMailer, Org, make_user, new_browser, sign_in

pytestmark = pytest.mark.integration

ACCOUNT = {"organization": "acme", "email": "admin@example.com"}


async def test_login_and_me(admin: Browser) -> None:
    me = (await admin.get("/auth/me")).json()
    assert (me["email"], me["role"], me["organization"]) == (
        "admin@example.com",
        "org_admin",
        "Acme",
    )
    assert "password_hash" not in me


async def test_same_email_in_two_organizations(admin: Browser, rival: Browser) -> None:
    assert (await admin.get("/auth/me")).json()["organization"] == "Acme"
    assert (await rival.get("/auth/me")).json()["organization"] == "Globex"


@pytest.mark.parametrize(
    "change",
    [{"password": "wrong"}, {"email": "nobody@example.com"}, {"organization": "missing"}],
)
async def test_login_failures_look_the_same(
    running_app: FastAPI, acme: Org, change: dict[str, str]
) -> None:
    body = {**ACCOUNT, "password": PASSWORD, **change}
    response = await new_browser(running_app).post("/auth/login", json=body)
    assert response.status_code == 401
    assert response.json()["detail"] == "Organization, email or password is incorrect"


async def test_login_rejects_query_operators(running_app: FastAPI, acme: Org) -> None:
    body = {**ACCOUNT, "password": {"$ne": None}}
    assert (await new_browser(running_app).post("/auth/login", json=body)).status_code == 422


async def test_login_is_rate_limited(running_app: FastAPI, acme: Org) -> None:
    browser = new_browser(running_app)
    body = {**ACCOUNT, "password": "wrong"}
    codes = [(await browser.post("/auth/login", json=body)).status_code for _ in range(11)]
    assert codes == [401] * 10 + [429]


async def test_cookie_flags(running_app: FastAPI, acme: Org) -> None:
    response = await new_browser(running_app).post(
        "/auth/login", json={**ACCOUNT, "password": PASSWORD}
    )
    cookies = {c.split("=")[0]: c.lower() for c in response.headers.get_list("set-cookie")}
    assert "httponly" in cookies["access_token"] and "httponly" in cookies["refresh_token"]
    assert "httponly" not in cookies["csrf_token"]
    assert all("samesite=lax" in cookie for cookie in cookies.values())


async def test_changes_need_a_csrf_token(admin: Browser) -> None:
    response = await admin.post(
        "/categories", json={"name": "Tech"}, headers={"X-CSRF-Token": "wrong"}
    )
    assert response.status_code == 403


async def test_magic_link_works_once(running_app: FastAPI, acme: Org, mailer: FakeMailer) -> None:
    await make_user(acme, Role.EMPLOYEE, "emp@example.com")
    browser = new_browser(running_app)
    body = {"organization": "ACME", "email": "Emp@Example.com"}
    assert (await browser.post("/auth/magic-link", json=body)).status_code == 202
    token = mailer.token()
    assert await EmailToken.find_one({"token_hash": token}) is None  # stored only as a hash
    # A sign-in link must not work for setting a password.
    wrong_use = {"token": token, "password": PASSWORD}
    assert (await browser.post("/auth/set-password", json=wrong_use)).status_code == 400
    assert (await browser.post("/auth/verify", json={"token": token})).status_code == 204
    assert (await browser.get("/auth/me")).json()["email"] == "emp@example.com"
    assert (await browser.post("/auth/verify", json={"token": token})).status_code == 400


async def test_expired_link_is_rejected(
    running_app: FastAPI, acme: Org, mailer: FakeMailer
) -> None:
    browser = new_browser(running_app)
    await browser.post("/auth/magic-link", json=ACCOUNT)
    await EmailToken.find_all().update({"$set": {"expires_at": utcnow() - timedelta(seconds=1)}})
    assert (await browser.post("/auth/verify", json={"token": mailer.token()})).status_code == 400


async def test_magic_link_does_not_reveal_accounts(
    running_app: FastAPI, acme: Org, mailer: FakeMailer
) -> None:
    body = {**ACCOUNT, "email": "nobody@example.com"}
    response = await new_browser(running_app).post("/auth/magic-link", json=body)
    assert response.status_code == 202
    assert mailer.sent == []


async def test_password_reset_ends_other_sessions(
    running_app: FastAPI, admin: Browser, mailer: FakeMailer
) -> None:
    other = new_browser(running_app)
    await other.post("/auth/password-reset", json=ACCOUNT)
    new = "a different passphrase"
    body = {"token": mailer.token(), "password": new}
    assert (await other.post("/auth/set-password", json=body)).status_code == 204
    assert (await other.get("/auth/me")).status_code == 200
    assert (await admin.get("/auth/me")).status_code == 401
    fresh = new_browser(running_app)
    assert (
        await fresh.post("/auth/login", json={**ACCOUNT, "password": PASSWORD})
    ).status_code == 401
    assert (await fresh.post("/auth/login", json={**ACCOUNT, "password": new})).status_code == 204


async def test_refresh_rotates_and_detects_theft(running_app: FastAPI, admin: Browser) -> None:
    thief = new_browser(running_app)
    stolen = admin.cookies["refresh_token"]
    thief.cookies.set("refresh_token", stolen)

    assert (await admin.post("/auth/refresh")).status_code == 204
    assert admin.cookies["refresh_token"] != stolen

    # Just after rotation this could be a second tab, so no new refresh token is given.
    response = await thief.post("/auth/refresh")
    assert response.status_code == 204
    assert "refresh_token" not in response.headers["set-cookie"]

    # Later it can only be a copy: the whole session ends.
    await Session.find_all().update({"$set": {"rotated_at": utcnow() - timedelta(minutes=1)}})
    assert (await thief.post("/auth/refresh")).status_code == 401
    assert (await admin.get("/auth/me")).status_code == 401


async def test_logout_ends_the_session(admin: Browser) -> None:
    access = admin.cookies["access_token"]
    assert (await admin.post("/auth/logout")).status_code == 204
    admin.cookies.set("access_token", access)
    assert (await admin.get("/auth/me")).status_code == 401


async def test_deactivated_user_loses_access(
    running_app: FastAPI, acme: Org, admin: Browser
) -> None:
    user = await make_user(acme, Role.EVENT_MANAGER, "manager@example.com")
    manager = await sign_in(running_app, acme, user.email)
    body = {"role": "event_manager", "active": False}
    assert (await admin.put(f"/users/{user.id}", json=body)).status_code == 200
    assert (await manager.get("/events")).status_code == 401
    saved = await User.get(user.oid)
    assert saved is not None and saved.active is False
