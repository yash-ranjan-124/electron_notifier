"""Workday sync, with the real connector reading from the mock Workday."""

from datetime import timedelta
from typing import Any

import pytest
from beanie import PydanticObjectId
from fastapi import FastAPI
from httpx2 import AsyncClient

from app.core import jobs
from app.core.resources import Resources
from app.models.base import utcnow
from app.models.job import Job
from app.models.tag import Tag
from app.models.user import Role, User
from app.models.workday import WorkdayConnection
from app.services.sync import schedule_due_syncs
from app.worker import HANDLERS
from tests.conftest import Browser, Org, make_user, sign_in

pytestmark = pytest.mark.integration

HOST = "http://mock-workday:8100"
CONNECTION = {
    "token_url": f"{HOST}/ccx/oauth2/demo/token",
    "report_url": f"{HOST}/ccx/service/customreport2/demo/isu/Event_Notifier?format=json",
    "client_id": "mock-client",
    "client_secret": "mock-secret",
    "refresh_token": "mock-refresh-token",
    "incremental": True,
}


async def run_jobs(resources: Resources) -> None:
    while await jobs.run_next(resources, HANDLERS):
        pass


async def last_run(admin: Browser) -> dict[str, Any]:
    run: dict[str, Any] = (await admin.get("/workday/sync-runs")).json()["items"][0]
    return run


async def sync(admin: Browser, resources: Resources, confirm: bool = False) -> dict[str, Any]:
    response = await admin.post("/workday/sync", json={"confirm_removals": confirm})
    assert response.status_code == 202, response.text
    await run_jobs(resources)
    return await last_run(admin)


@pytest.fixture
async def connected(admin: Browser, workday: AsyncClient) -> Browser:
    response = await admin.put("/workday/connection", json=CONNECTION)
    assert response.status_code == 200, response.text
    return admin


async def test_secrets_are_encrypted_and_never_returned(connected: Browser) -> None:
    shown = (await connected.get("/workday/connection")).text
    stored = await WorkdayConnection.find_one()
    assert stored is not None
    for text in (shown, stored.model_dump_json()):
        assert "mock-secret" not in text and "mock-refresh-token" not in text
    assert "credentials" not in shown


async def test_changing_the_client_needs_its_secrets(connected: Browser) -> None:
    body = {k: v for k, v in CONNECTION.items() if k not in ("client_secret", "refresh_token")}
    assert (await connected.put("/workday/connection", json=body)).status_code == 200
    moved = {**body, "token_url": "https://other.workday.com/token"}
    assert (await connected.put("/workday/connection", json=moved)).status_code == 422
    internal = {**CONNECTION, "report_url": "http://redis:6379/"}
    assert (await connected.put("/workday/connection", json=internal)).status_code == 422


async def test_connection_test(connected: Browser) -> None:
    assert (await connected.post("/workday/test")).json()["ok"] is True
    wrong = {**CONNECTION, "client_secret": "wrong"}
    await connected.put("/workday/connection", json=wrong)
    result = (await connected.post("/workday/test")).json()
    assert result["ok"] is False and "credentials" in result["message"]


async def test_first_sync_then_no_changes(connected: Browser, resources: Resources) -> None:
    first = await sync(connected, resources)
    assert first["status"] == "succeeded"
    assert first["counts"]["created"] == 500 and first["counts"]["failed"] == 0
    second = await sync(connected, resources)
    assert second["counts"] == {
        "received": 500,
        "created": 0,
        "updated": 0,
        "unchanged": 500,
        "deactivated": 0,
        "failed": 0,
    }
    found = (await connected.get("/users", params={"search": ".499@"})).json()
    assert found["total"] == 1
    person = found["items"][0]
    assert person["from_workday"] and person["department"] and person["tags"]


async def test_incremental_sync(
    connected: Browser, resources: Resources, workday: AsyncClient
) -> None:
    await sync(connected, resources)
    await workday.patch("/mock/workers/W00001", json={"Department": "Legal"})
    await workday.patch("/mock/workers/W00002", json={"Active_Status": "0"})
    await WorkdayConnection.find_all().update({"$set": {"next_sync_at": utcnow()}})
    await schedule_due_syncs()
    await schedule_due_syncs()
    assert await Job.find({"status": "pending"}).count() == 1
    await run_jobs(resources)
    run = await last_run(connected)
    assert run["kind"] == "incremental"
    assert run["counts"]["received"] == 2
    assert (run["counts"]["updated"], run["counts"]["deactivated"]) == (1, 1)
    assert await User.find({"active": True}).count() == 500  # 499 workers and the admin


async def test_leavers(connected: Browser, resources: Resources, workday: AsyncClient) -> None:
    await sync(connected, resources)
    await workday.delete("/mock/workers", params={"count": 10})
    run = await sync(connected, resources)
    assert (run["status"], run["counts"]["deactivated"]) == ("succeeded", 10)

    # Losing a fifth or more of the people is held back until an admin confirms.
    await workday.delete("/mock/workers", params={"count": 200})
    run = await sync(connected, resources)
    assert (run["status"], run["counts"]["deactivated"]) == ("needs_review", 0)
    assert "200 of 490" in run["message"]
    run = await sync(connected, resources, confirm=True)
    assert (run["status"], run["counts"]["deactivated"]) == ("succeeded", 200)
    # The admin is not in Workday and keeps access.
    assert (await connected.get("/auth/me")).status_code == 200


async def test_bad_rows_do_not_stop_the_sync_or_remove_people(
    connected: Browser, resources: Resources, workday: AsyncClient
) -> None:
    await sync(connected, resources)
    await workday.post("/mock/faults", json={"malformed_rows": 3})
    run = await sync(connected, resources)
    assert run["status"] == "succeeded"
    assert (run["counts"]["failed"], run["counts"]["deactivated"]) == (3, 0)
    expected = {"row": 1, "external_id": "W00001", "message": "Email is not valid"}
    assert run["problems"][0] == expected


async def test_rows_without_an_id_block_removals(
    connected: Browser, resources: Resources, workday: AsyncClient
) -> None:
    await sync(connected, resources)
    await workday.patch("/mock/workers/W00001", json={"Worker_ID": ""})
    run = await sync(connected, resources)
    assert (run["status"], run["counts"]["deactivated"]) == ("needs_review", 0)


async def test_temporary_faults_are_retried(
    connected: Browser, resources: Resources, workday: AsyncClient
) -> None:
    await workday.post("/mock/faults", json={"rate_limited": 2, "expire_tokens": True})
    assert (await sync(connected, resources))["status"] == "succeeded"


async def test_cut_off_report_fails_without_removing_people(
    connected: Browser, resources: Resources, workday: AsyncClient
) -> None:
    await sync(connected, resources)
    await workday.post("/mock/faults", json={"truncate": True})
    run = await sync(connected, resources)
    assert run["status"] == "failed"
    assert await User.find({"active": False}).count() == 0
    # It waits for a retry, which "Sync now" starts at once.
    await workday.post("/mock/faults", json={})
    assert (await sync(connected, resources))["status"] == "succeeded"


async def test_people_already_known(
    connected: Browser, resources: Resources, workday: AsyncClient, acme: Org
) -> None:
    await make_user(acme, Role.EVENT_MANAGER, "manager@example.com")
    await workday.patch("/mock/workers/W00001", json={"Email": "manager@example.com"})
    await workday.patch("/mock/workers/W00003", json={"Email": "manager@example.com"})
    run = await sync(connected, resources)
    assert (run["counts"]["created"], run["counts"]["failed"]) == (498, 1)
    manager = await User.find_one({"email": "manager@example.com"})
    assert manager is not None
    assert (manager.external_id, manager.role) == ("W00001", Role.EVENT_MANAGER)

    # Switched off here: Workday must not switch them on again.
    off = {"role": "event_manager", "active": False}
    assert (await connected.put(f"/users/{manager.id}", json=off)).status_code == 200
    await sync(connected, resources)
    manager = await User.get(manager.oid)
    assert manager is not None and manager.active is False


async def test_rehired_under_a_new_id(
    connected: Browser, resources: Resources, workday: AsyncClient
) -> None:
    await sync(connected, resources)
    old = await User.find_one({"external_id": "W00001"})
    assert old is not None
    await workday.patch("/mock/workers/W00001", json={"Active_Status": "0"})
    await sync(connected, resources)
    await workday.patch("/mock/workers/W00001", json={"Worker_ID": "N1", "Active_Status": "1"})
    run = await sync(connected, resources)
    assert run["counts"]["failed"] == 0
    same = await User.get(old.oid)
    assert same is not None and same.external_id == "N1" and same.active


async def test_aliases_merge_tags_and_survive_the_next_sync(
    connected: Browser, resources: Resources
) -> None:
    await sync(connected, resources)
    tags = {tag["name"]: tag for tag in (await connected.get("/tags")).json()}
    ids = [PydanticObjectId(tags[name]["id"]) for name in ("JS", "JavaScript")]
    people = await User.find({"workday_tags": {"$in": ids}}).count()
    body = {"name": "JavaScript", "aliases": ["js", "ECMAScript"]}
    saved = await connected.put(f"/tags/{tags['JavaScript']['id']}", json=body)
    assert saved.json()["aliases"] == ["ECMAScript", "js"]

    assert (await sync(connected, resources))["counts"]["unchanged"] == 500
    after = {tag["name"]: tag for tag in (await connected.get("/tags")).json()}
    assert "JS" not in after
    assert after["JavaScript"]["people"] == people
    assert await Tag.find({"keys": "js"}).count() == 1


async def test_tags_cannot_change_during_a_sync(connected: Browser, resources: Resources) -> None:
    await sync(connected, resources)
    tag = (await connected.get("/tags")).json()[0]
    await connected.post("/workday/sync", json={})
    response = await connected.put(f"/tags/{tag['id']}", json={"name": "X"})
    assert response.status_code == 409
    await jobs.claim()  # now it is running, so it cannot be started again
    assert (await connected.post("/workday/sync", json={})).status_code == 409


async def test_only_admins_manage_workday(
    running_app: FastAPI, acme: Org, connected: Browser
) -> None:
    await make_user(acme, Role.EVENT_MANAGER, "manager@example.com")
    manager = await sign_in(running_app, acme, "manager@example.com")
    assert (await manager.get("/workday/connection")).status_code == 403
    assert (await manager.post("/workday/sync", json={})).status_code == 403
    assert (await manager.get("/tags")).status_code == 200


async def test_disconnect(connected: Browser) -> None:
    assert (await connected.delete("/workday/connection")).status_code == 204
    assert (await connected.get("/workday/connection")).json() is None
    assert (await connected.post("/workday/sync", json={})).status_code == 409


async def test_failing_connection_is_not_retried_every_minute(
    connected: Browser, resources: Resources
) -> None:
    await connected.put("/workday/connection", json={**CONNECTION, "client_secret": "wrong"})
    await schedule_due_syncs()
    await run_jobs(resources)
    assert (await last_run(connected))["status"] == "failed"
    await schedule_due_syncs()
    assert await Job.find({"status": "pending"}).count() == 0
    connection = await WorkdayConnection.find_one()
    assert connection is not None
    assert connection.next_sync_at > utcnow() + timedelta(hours=23)
