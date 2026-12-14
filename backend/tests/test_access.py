"""Roles, and isolation between organizations."""

import pytest
from beanie import PydanticObjectId
from fastapi import FastAPI

from app.api.types import TIMEZONES
from app.models.event import Event, EventResponse
from app.models.notification import MessageType, Notification
from app.models.organization import Organization
from app.models.tag import Tag, TagKind
from app.models.user import Role, User
from tests.conftest import (
    Browser,
    FakeMailer,
    Org,
    make_org,
    make_user,
    new_browser,
    sign_in,
)
from tests.test_events import event_body

pytestmark = pytest.mark.integration

PUBLIC = {
    "/api/v1/health/live",
    "/api/v1/health/ready",
    "/api/v1/auth/login",
    "/api/v1/auth/magic-link",
    "/api/v1/auth/password-reset",
    "/api/v1/auth/verify",
    "/api/v1/auth/set-password",
    "/api/v1/auth/refresh",
    "/api/v1/unsubscribe/{token}",
    "/api/v1/t/{token}",
    "/api/v1/webhooks/email/{provider}",
    "/api/v1/auth/sso/start",
    "/api/v1/auth/sso/callback",
    "/api/v1/metrics",  # has its own token
}


def operations(app: FastAPI) -> list[tuple[str, str]]:
    return [
        (method.upper(), path)
        for path, methods in app.openapi()["paths"].items()
        for method in methods
    ]


async def test_every_private_endpoint_needs_sign_in(running_app: FastAPI, acme: Org) -> None:
    browser = new_browser(running_app)
    checked = 0
    for method, path in operations(running_app):
        if path in PUBLIC:
            continue
        url = path.removeprefix("/api/v1").replace("{", "").replace("}", "")
        response = await browser.request(method, url, json={})
        assert response.status_code == 401, f"{method} {path}"
        checked += 1
    assert checked > 10


async def test_other_organizations_documents_are_not_found(
    running_app: FastAPI, acme: Org, admin: Browser, rival: Browser
) -> None:
    event = (await admin.post("/events", json=event_body())).json()
    category = (await admin.post("/categories", json={"name": "Tech"})).json()
    user = await make_user(acme, Role.EMPLOYEE, "emp@example.com")
    tag = Tag(org_id=acme.organization.oid, kind=TagKind.SKILL, name="Python", keys=["python"])
    await tag.insert()
    notification = Notification(
        org_id=acme.organization.oid,
        user_id=acme.admin.oid,
        event_id=PydanticObjectId(event["id"]),
        type=MessageType.ANNOUNCEMENT,
        occurrence="",
        dedupe_key="one",
    )
    await notification.insert()
    await Event.find_all().update({"$set": {"status": "published"}})
    event = (await admin.get(f"/events/{event['id']}")).json()
    requests: dict[tuple[str, str], tuple[str, object]] = {
        ("GET", "/events/{event_id}"): (event["id"], None),
        ("PUT", "/events/{event_id}"): (event["id"], event_body(version=1)),
        ("DELETE", "/events/{event_id}"): (event["id"], None),
        ("POST", "/events/{event_id}/publish"): (event["id"], {"version": 1}),
        ("POST", "/events/{event_id}/cancel"): (event["id"], {"version": 1}),
        ("GET", "/events/{event_id}/activity"): (event["id"], None),
        ("POST", "/events/{event_id}/check-in-code"): (event["id"], None),
        ("GET", "/events/{event_id}/attendance"): (event["id"], None),
        ("PUT", "/events/{event_id}/attendance"): (
            event["id"],
            {"user_id": str(user.id), "attended": True},
        ),
        ("POST", "/events/{event_id}/attendance/import"): (event["id"], {"csv": "Email"}),
        ("POST", "/me/events/{event_id}/check-in"): (event["id"], {"code": "X"}),
        ("POST", "/me/events/{event_id}/join"): (event["id"], None),
        ("GET", "/me/events/{event_id}"): (event["id"], None),
        ("PUT", "/me/events/{event_id}/response"): (event["id"], {"response": "going"}),
        ("POST", "/me/notifications/{notification_id}/read"): (str(notification.id), None),
        ("PUT", "/categories/{category_id}"): (category["id"], {"name": "Mine"}),
        ("DELETE", "/categories/{category_id}"): (category["id"], None),
        ("PUT", "/tags/{tag_id}"): (str(tag.id), {"name": "Mine"}),
        ("PUT", "/users/{user_id}"): (str(user.id), {"role": "org_admin", "active": True}),
        ("GET", "/users/{user_id}/export"): (str(user.id), None),
        ("DELETE", "/users/{user_id}"): (str(user.id), None),
    }
    with_ids = {
        (m, p.removeprefix("/api/v1"))
        for m, p in operations(running_app)
        if "{" in p and p not in PUBLIC
    }
    assert requests.keys() == with_ids, "add new endpoints that take an id to this test"

    for (method, path), (target, body) in requests.items():
        url = path[: path.index("{")] + target + path[path.index("}") + 1 :]
        response = await rival.request(method, url, json=body)
        assert response.status_code == 404, f"{method} {path}"

    assert (await admin.get(f"/events/{event['id']}")).json() == event
    assert (await rival.get("/events")).json() == {"items": [], "total": 0}
    assert (await rival.get("/categories")).json() == []
    assert (await rival.get("/me/events", params={"view": "all"})).json()["total"] == 0
    assert (await rival.get("/me/notifications")).json()["total"] == 0
    assert await EventResponse.count() == 0
    assert (await rival.get("/users")).json()["total"] == 1
    # Nor can another organization's category be attached to an event.
    response = await rival.post("/events", json=event_body(category_id=category["id"]))
    assert response.status_code == 404


async def test_roles(running_app: FastAPI, acme: Org) -> None:
    await make_user(acme, Role.EMPLOYEE, "emp@example.com")
    await make_user(acme, Role.EVENT_MANAGER, "manager@example.com")
    employee = await sign_in(running_app, acme, "emp@example.com")
    manager = await sign_in(running_app, acme, "manager@example.com")
    assert (await employee.get("/events")).status_code == 403
    assert (await employee.get("/me/events")).status_code == 200
    assert (await manager.get("/events")).status_code == 200
    assert (await manager.get("/users")).status_code == 403
    assert (await manager.put("/org", json={})).status_code == 403


NEW_ORG = {
    "name": "Initech",
    "slug": "initech",
    "admin_name": "Sam",
    "admin_email": "Sam@Initech.example",
}


async def test_only_platform_admins_create_organizations(admin: Browser) -> None:
    assert (await admin.post("/orgs", json=NEW_ORG)).status_code == 403


async def test_new_organization_invites_its_admin(
    running_app: FastAPI, acme: Org, mailer: FakeMailer
) -> None:
    platform = await make_org(running_app.state.resources, "platform", role=Role.PLATFORM_ADMIN)
    root = await sign_in(running_app, platform)
    assert (await root.post("/orgs", json=NEW_ORG)).status_code == 201
    assert mailer.sent[-1][0] == "sam@initech.example"

    body = {"token": mailer.token(), "password": "a fine passphrase"}
    sam = new_browser(running_app)
    assert (await sam.post("/auth/set-password", json=body)).status_code == 204
    assert (await sam.get("/auth/me")).json()["role"] == "org_admin"

    # A clash leaves nothing behind.
    users = await User.count()
    assert (await root.post("/orgs", json=NEW_ORG)).status_code == 409
    assert await User.count() == users
    assert await Organization.find({"slug": "initech"}).count() == 1


async def test_admins_cannot_escalate_or_lock_themselves_out(
    running_app: FastAPI, acme: Org, admin: Browser
) -> None:
    body = {"name": "Eve", "email": "eve@example.com", "role": "platform_admin"}
    assert (await admin.post("/users", json=body)).status_code == 422
    own = {"role": "employee", "active": False}
    assert (await admin.put(f"/users/{acme.admin.id}", json=own)).status_code == 409


async def test_duplicate_invite(admin: Browser) -> None:
    body = {"name": "Alex", "email": "ADMIN@example.com", "role": "employee"}
    assert (await admin.post("/users", json=body)).status_code == 409


async def test_timezones_use_current_names(admin: Browser) -> None:
    zones = (await admin.get("/timezones")).json()
    assert zones[0] == "UTC"
    assert "Asia/Kolkata" in zones and "Asia/Calcutta" not in zones
    assert set(zones) <= TIMEZONES


async def test_organization_settings(admin: Browser) -> None:
    body = {
        "name": "Acme Ltd",
        "timezone": "Asia/Kolkata",
        "default_reminder_minutes": [60, 1440, 60],
        "weekly_announcements": 3,
        "retention_months": 12,
    }
    saved = (await admin.put("/org", json=body)).json()
    assert saved["default_reminder_minutes"] == [1440, 60]
    assert (await admin.get("/org")).json() == saved
    assert (await admin.put("/org", json={**body, "timezone": "Mars/Base"})).status_code == 422
