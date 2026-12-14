"""Privacy, retention, alerts, metrics and logs."""

import json
import logging
from datetime import timedelta
from pathlib import Path

import pytest
from beanie import PydanticObjectId
from fastapi import FastAPI
from pydantic import SecretStr

from app.core.logs import JsonFormatter
from app.core.resources import Resources
from app.models import DOCUMENT_MODELS
from app.models.base import TenantDocument, utcnow
from app.models.event import Event, EventResponse, Response
from app.models.notification import Channel, Delivery, DeliveryStatus, Preferences
from app.models.organization import Organization
from app.models.user import Role, Session, User
from app.models.workday import SyncKind, SyncRun, SyncStatus
from app.services.alerts import send_alerts
from app.services.privacy import apply_retention, delete_organization, export_organization
from app.worker import tick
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


async def publish(admin: Browser) -> Event:
    created = (await admin.post("/events", json=event_body())).json()
    response = await admin.post(f"/events/{created['id']}/publish", json={"version": 1})
    assert response.status_code == 200, response.text
    event = await Event.get(PydanticObjectId(created["id"]))
    assert event
    return event


async def test_people_can_download_their_data(
    running_app: FastAPI, acme: Org, admin: Browser
) -> None:
    await make_user(acme, Role.EMPLOYEE, "emp@example.com")
    employee = await sign_in(running_app, acme, "emp@example.com")
    event = await publish(admin)
    await employee.put(f"/me/events/{event.id}/response", json={"response": "going"})

    response = await employee.get("/me/export")
    assert "attachment" in response.headers["content-disposition"]
    data = response.json()
    assert data["profile"]["email"] == "emp@example.com"
    assert [r["response"] for r in data["event_responses"]] == ["going"]
    assert data["event_titles"][str(event.id)] == event.title
    assert len(data["sign_ins"]) == 1
    for secret in ("password_hash", "token_hash", "argon2"):
        assert secret not in response.text


async def test_deleting_a_person(running_app: FastAPI, acme: Org, admin: Browser) -> None:
    user = await make_user(acme, Role.EMPLOYEE, "emp@example.com")
    employee = await sign_in(running_app, acme, "emp@example.com")
    event = await publish(admin)
    await employee.put(f"/me/events/{event.id}/response", json={"response": "going"})

    assert (await admin.delete(f"/users/{user.id}")).status_code == 409  # still active
    off = {"role": "employee", "active": False}
    assert (await admin.put(f"/users/{user.id}", json=off)).status_code == 200
    # Added by hand, so no Workday sync can bring them back.
    assert (await admin.delete(f"/users/{user.id}")).status_code == 204

    assert await User.get(user.oid) is None
    assert await EventResponse.find({"user_id": user.oid}).count() == 0
    assert await Session.find({"user_id": user.oid}).count() == 0
    after = await Event.get(event.oid)
    assert after and after.going_count == 0


async def test_someone_still_in_workday_is_not_deleted(acme: Org, admin: Browser) -> None:
    user = await make_user(acme, Role.EMPLOYEE, "emp@example.com")
    await user.set({"external_id": "W1", "active": False, "disabled_by_admin": True})
    assert (await admin.delete(f"/users/{user.id}")).status_code == 409
    await user.set({"disabled_by_admin": False})  # as after a sync that found they left
    assert (await admin.delete(f"/users/{user.id}")).status_code == 204


async def test_old_history_is_forgotten(acme: Org, admin: Browser) -> None:
    event = await publish(admin)
    answer = {"org_id": acme.organization.oid, "event_id": event.oid}
    await EventResponse(**answer, user_id=acme.admin.oid, response=Response.GOING).insert()

    await apply_retention(utcnow())
    assert await EventResponse.count() == 1
    await apply_retention(event.ends_at + timedelta(days=800))  # the default is two years
    assert await EventResponse.count() == 0
    assert await Event.get(event.oid)  # the event itself holds nobody's data


async def test_exporting_and_deleting_an_organization(
    resources: Resources, acme: Org, globex: Org, admin: Browser, tmp_path: Path
) -> None:
    await publish(admin)
    await Preferences(org_id=acme.organization.oid, user_id=acme.admin.oid).insert()
    counts = await export_organization(acme.organization, tmp_path)
    assert counts["users"] == 1 and counts["events"] == 1
    written = "".join(path.read_text() for path in tmp_path.iterdir())  # noqa: ASYNC240
    assert "argon2" not in written and "token_hash" not in written

    await delete_organization(acme.organization)
    for model in DOCUMENT_MODELS:
        if issubclass(model, TenantDocument):
            assert await model.find({"org_id": acme.organization.oid}).count() == 0, model
    assert await Organization.find().count() == 1
    assert await User.find({"org_id": globex.organization.oid}).count() == 1


async def test_an_organization_with_a_platform_admin_stays(resources: Resources) -> None:
    platform = await make_org(resources, "platform", role=Role.PLATFORM_ADMIN)
    with pytest.raises(ValueError):
        await delete_organization(platform.organization)


async def test_alerts_reach_administrators_once(
    resources: Resources, acme: Org, mailer: FakeMailer
) -> None:
    org_id = acme.organization.oid
    await SyncRun(
        org_id=org_id, kind=SyncKind.FULL, status=SyncStatus.FAILED, message="Sign-in refused"
    ).insert()
    for _ in range(10):
        await Delivery(
            org_id=org_id,
            notification_id=PydanticObjectId(),
            event_id=PydanticObjectId(),
            user_id=acme.admin.oid,
            channel=Channel.EMAIL,
            status=DeliveryStatus.FAILED,
            finished_at=utcnow(),
        ).insert()

    await send_alerts(resources, utcnow())
    await send_alerts(resources, utcnow())
    texts = [text for _, _, text in mailer.sent]
    assert len(texts) == 2
    assert any("Sign-in refused" in text for text in texts)
    assert any("10 messages" in text for text in texts)


async def test_no_alert_once_a_later_sync_worked(
    resources: Resources, acme: Org, mailer: FakeMailer
) -> None:
    org_id = acme.organization.oid
    earlier = utcnow() - timedelta(hours=2)
    await SyncRun(
        org_id=org_id, kind=SyncKind.FULL, status=SyncStatus.FAILED, created_at=earlier
    ).insert()
    await SyncRun(org_id=org_id, kind=SyncKind.FULL, status=SyncStatus.SUCCEEDED).insert()
    await send_alerts(resources, utcnow())
    assert mailer.sent == []


async def test_metrics_need_their_token(running_app: FastAPI, resources: Resources) -> None:
    browser = new_browser(running_app)
    assert (await browser.get("/metrics")).status_code == 404
    resources.settings.metrics_token = SecretStr("monitor-me")
    try:
        assert (await browser.get("/metrics")).status_code == 401
        await tick(resources)
        headers = {"Authorization": "Bearer monitor-me"}
        text = (await browser.get("/metrics", headers=headers)).text
    finally:
        resources.settings.metrics_token = SecretStr("")
    assert 'event_notifier_jobs{status="pending"} 0' in text
    assert "event_notifier_worker_heartbeat_age_seconds 0" in text
    assert 'route="/api/v1/metrics",status="401"' in text


async def test_logs_name_the_route_and_never_the_token(
    running_app: FastAPI, resources: Resources, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="app.requests"):
        response = await new_browser(running_app).get("/unsubscribe/very-secret-token")
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-request-id"]
    record = caplog.records[-1]
    assert "very-secret-token" not in caplog.text
    line = json.loads(JsonFormatter().format(record))
    assert line["route"] == "/api/v1/unsubscribe/{token}"
