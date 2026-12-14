from datetime import timedelta
from typing import Any

import pytest

from app.models.audit import AuditLog
from app.models.base import utcnow
from app.models.event import Event
from app.services.events import complete_ended_events
from tests.conftest import Browser

pytestmark = pytest.mark.integration


def event_body(**changes: Any) -> dict[str, Any]:
    return {
        "title": "Python meetup",
        "description": "Talks and pizza",
        "tags": ["Python", "python", "Community"],
        "venue": "Room 4",
        "starts_at_local": "2099-07-15T18:00",
        "ends_at_local": "2099-07-15T20:00",
        "timezone": "Europe/London",
        "reminder_minutes": [1440, 10080],
        **changes,
    }


async def create(admin: Browser, **changes: Any) -> dict[str, Any]:
    response = await admin.post("/events", json=event_body(**changes))
    assert response.status_code == 201, response.text
    event: dict[str, Any] = response.json()
    return event


async def test_create_draft(admin: Browser) -> None:
    event = await create(admin)
    assert event["status"] == "draft"
    assert event["starts_at"] == "2099-07-15T17:00:00Z"
    assert event["starts_at_local"] == "2099-07-15T18:00:00"
    assert event["tags"] == ["Community", "Python"]
    assert event["reminder_minutes"] == [10080, 1440]
    assert (await admin.get(f"/events/{event['id']}")).json() == event


@pytest.mark.parametrize(
    "change",
    [
        {"title": "  "},
        {"ends_at_local": "2099-07-15T18:00"},
        {"timezone": "Nowhere"},
        {"online_url": "javascript:alert(1)"},
        {"capacity": 0},
        {"reminder_minutes": [1]},
        {"starts_at_local": "2099-07-15T18:00Z"},
    ],
)
async def test_invalid_events(admin: Browser, change: dict[str, Any]) -> None:
    assert (await admin.post("/events", json=event_body(**change))).status_code == 422


async def test_publish_edit_cancel(admin: Browser) -> None:
    event = await create(admin)
    url = f"/events/{event['id']}"
    published = (await admin.post(f"{url}/publish", json={"version": 1})).json()
    assert (published["status"], published["version"]) == ("published", 2)
    assert (await admin.delete(url)).status_code == 409
    assert (await admin.post(f"{url}/publish", json={"version": 2})).status_code == 409

    # Renaming keeps the schedule; moving the event replaces it.
    await admin.put(url, json=event_body(title="Renamed", version=2))
    stored = await Event.find_one()
    assert stored is not None and stored.schedule_version == 1
    moved = event_body(ends_at_local="2099-07-15T21:00", version=3)
    assert (await admin.put(url, json=moved)).status_code == 200
    stored = await Event.find_one()
    assert stored is not None and stored.schedule_version == 2

    no_place = event_body(venue=None, version=4)
    assert (await admin.put(url, json=no_place)).status_code == 422

    assert (await admin.post(f"{url}/cancel", json={"version": 4})).json()["status"] == "cancelled"
    assert (await admin.put(url, json=event_body(version=5))).status_code == 409
    actions = [log.action for log in await AuditLog.find_all().sort("_id").to_list()]
    assert actions == [
        "event.create",
        "event.publish",
        "event.update",
        "event.update",
        "event.cancel",
    ]


async def test_publish_needs_a_place_and_a_future_start(admin: Browser) -> None:
    nowhere = await create(admin, venue=" ")
    past = await create(admin, starts_at_local="2020-01-01T10:00")
    for event in (nowhere, past):
        response = await admin.post(f"/events/{event['id']}/publish", json={"version": 1})
        assert response.status_code == 422


async def test_stale_edit_is_rejected(admin: Browser) -> None:
    url = f"/events/{(await create(admin))['id']}"
    assert (await admin.put(url, json=event_body(title="First", version=1))).status_code == 200
    assert (await admin.put(url, json=event_body(title="Second", version=1))).status_code == 409
    assert (await admin.get(url)).json()["title"] == "First"


async def test_delete_draft(admin: Browser) -> None:
    url = f"/events/{(await create(admin))['id']}"
    assert (await admin.delete(url)).status_code == 204
    assert (await admin.get(url)).status_code == 404


async def test_list_filters_and_pages(admin: Browser) -> None:
    for day in (1, 2, 3):
        await create(
            admin,
            title=f"Day {day}",
            starts_at_local=f"2099-08-0{day}T10:00",
            ends_at_local=f"2099-08-0{day}T11:00",
        )
    page = (await admin.get("/events", params={"size": 2, "page": 2})).json()
    assert page["total"] == 3
    assert [event["title"] for event in page["items"]] == ["Day 1"]
    assert (await admin.get("/events", params={"status": "published"})).json()["total"] == 0


async def test_worker_completes_ended_events(admin: Browser) -> None:
    ended, upcoming = await create(admin), await create(admin)
    for event in (ended, upcoming):
        await admin.post(f"/events/{event['id']}/publish", json={"version": 1})
    await Event.get_pymongo_collection().update_one(
        {"status": "published"}, {"$set": {"ends_at": utcnow() - timedelta(minutes=1)}}
    )
    assert await complete_ended_events() == 1
    assert await complete_ended_events() == 0
    assert (await admin.get("/events", params={"status": "completed"})).json()["total"] == 1


async def test_categories(admin: Browser) -> None:
    tech = (await admin.post("/categories", json={"name": "Tech"})).json()
    assert (await admin.post("/categories", json={"name": "TECH"})).status_code == 409
    event = await create(admin, category_id=tech["id"])
    url = f"/categories/{tech['id']}"
    assert (await admin.put(url, json={"name": "Technology"})).json()["name"] == "Technology"
    assert (await admin.delete(url)).status_code == 409
    await admin.delete(f"/events/{event['id']}")
    assert (await admin.delete(url)).status_code == 204
