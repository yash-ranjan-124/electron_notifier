import asyncio
import re
from datetime import UTC, datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest
from beanie import PydanticObjectId
from fastapi import FastAPI
from pymongo.errors import PyMongoError

from app.channels.base import DeliveryRefusedError, SubscriptionGoneError
from app.channels.web_push import TemporaryPushError
from app.core import jobs
from app.core.resources import Resources
from app.models.base import utcnow
from app.models.event import Event, EventResponse, Response
from app.models.job import Job, JobStatus
from app.models.notification import (
    Delivery,
    DeliveryStatus,
    EngagementEvent,
    MessageType,
    Notification,
    Preferences,
    PushSubscription,
)
from app.models.organization import Organization
from app.models.tag import Tag, TagKind
from app.models.user import Role, User
from app.services import notifications
from app.services.notifications import quiet_until, scheduled_jobs
from app.worker import HANDLERS
from tests.conftest import (
    Browser,
    FakeMailer,
    FakePusher,
    Org,
    make_user,
    new_browser,
    sign_in,
)

pytestmark = pytest.mark.integration

DAY = timedelta(days=1)
ANN, BEN, CAL = "ann@example.com", "ben@example.com", "cal@example.com"


@pytest.fixture
async def people(acme: Org) -> dict[str, User]:
    """Ann knows Python (as JS's friend, from Workday), Ben likes chess, Cal has no tags."""
    org_id = acme.organization.oid
    python = Tag(
        org_id=org_id, kind=TagKind.SKILL, name="Python", aliases=["Py"], keys=["python", "py"]
    )
    chess = Tag(org_id=org_id, kind=TagKind.INTEREST, name="Chess", keys=["chess"])
    await python.insert()
    await chess.insert()
    found = {email: await make_user(acme, Role.EMPLOYEE, email) for email in (ANN, BEN, CAL)}
    await change(found[ANN], workday_tags=[python.oid], department="Engineering", location="Pune")
    await change(found[BEN], self_tags=[chess.oid], department="Finance", location="Pune")
    return found


async def change(user: User, **fields: Any) -> None:
    await User.find_one({"_id": user.oid}).update({"$set": fields})


def event_body(days: float = 10, **changes: Any) -> dict[str, Any]:
    start = (utcnow() + timedelta(days=days)).replace(tzinfo=None, second=0, microsecond=0)
    return {
        "title": "Python meetup",
        "tags": ["py"],  # an alias
        "venue": "Room 4",
        "starts_at_local": start.isoformat(),
        "ends_at_local": (start + timedelta(hours=2)).isoformat(),
        "timezone": "UTC",
        "reminder_minutes": [7 * 1440, 1440],
        **changes,
    }


async def publish(admin: Browser, days: float = 10, **changes: Any) -> dict[str, Any]:
    event = (await admin.post("/events", json=event_body(days, **changes))).json()
    response = await admin.post(f"/events/{event['id']}/publish", json={"version": 1})
    assert response.status_code == 200, response.text
    published: dict[str, Any] = response.json()
    return published


async def work(resources: Resources) -> None:
    """Run every job that is due."""
    while await jobs.run_next(resources, HANDLERS):
        pass


async def pass_time(amount: timedelta) -> None:
    """Move everything stored into the past, which looks the same as waiting."""
    milliseconds = int(amount.total_seconds() * 1000)
    for model, names in (
        (Event, ("starts_at", "ends_at")),
        (Job, ("run_at",)),
        (Notification, ("created_at",)),
    ):
        moved = {
            name: {"$dateSubtract": {"startDate": f"${name}", "unit": "millisecond",
                                     "amount": milliseconds}}
            for name in names
        }  # fmt: skip
        await model.get_pymongo_collection().update_many({}, [{"$set": moved}])


async def answer(event: dict[str, Any], user: User, response: Response) -> None:
    await EventResponse(
        org_id=user.org_id,
        user_id=user.oid,
        event_id=PydanticObjectId(event["id"]),
        response=response,
    ).insert()


async def test_publishing_tells_only_matching_people(
    resources: Resources, admin: Browser, mailer: FakeMailer, people: dict[str, User]
) -> None:
    event = await publish(admin)
    await work(resources)
    assert [(to, subject) for to, subject, _ in mailer.sent] == [(ANN, "New event: Python meetup")]
    text = mailer.sent[0][2]
    assert "Room 4" in text and "Matches your profile: Python." in text
    assert re.search(r"http://test/api/v1/t/\S+", text)

    activity = (await admin.get(f"/events/{event['id']}/activity")).json()
    assert activity["announced"] == 1
    assert activity["deliveries"]["email"]["sent"] == 1


@pytest.mark.parametrize(
    ("changes", "expected"),
    [
        ({"tags": ["Chess", "Python"]}, [ANN, BEN]),
        ({"tags": ["Nothing"]}, []),
        ({"audience": {"mode": "everyone"}}, ["admin@example.com", ANN, BEN, CAL]),
        ({"audience": {"mode": "everyone", "departments": ["Finance"]}}, [BEN]),
        ({"audience": {"mode": "matching", "locations": ["Pune"]}}, [ANN]),
        ({"audience": {"mode": "matching", "locations": ["Delhi"]}}, []),
    ],
)
async def test_preview_and_announcement_agree(
    resources: Resources,
    admin: Browser,
    mailer: FakeMailer,
    people: dict[str, User],
    changes: dict[str, Any],
    expected: list[str],
) -> None:
    body = {"tags": ["py"], "audience": {"mode": "matching"}, **changes}
    preview = (await admin.post("/events/audience-preview", json=body)).json()
    assert preview["count"] == len(expected) == len(preview["sample"])
    assert preview["unknown_tags"] == (["Nothing"] if body["tags"] == ["Nothing"] else [])
    await publish(admin, **changes)
    await work(resources)
    assert sorted(to for to, _, _ in mailer.sent) == sorted(expected)


async def test_matching_needs_a_tag(admin: Browser) -> None:
    event = (await admin.post("/events", json=event_body(tags=[]))).json()
    response = await admin.post(f"/events/{event['id']}/publish", json={"version": 1})
    assert response.status_code == 422


async def test_publishing_is_all_or_nothing(
    admin: Browser, people: dict[str, User], monkeypatch: pytest.MonkeyPatch
) -> None:
    async def broken(*_: object) -> None:
        raise PyMongoError("no jobs today")

    monkeypatch.setattr("app.services.events.enqueue_many", broken)
    with pytest.raises(PyMongoError):
        await publish(admin)
    event = await Event.find_one()
    assert event is not None and event.status == "draft"


async def test_reminders_reach_only_interested_people_once(
    resources: Resources, admin: Browser, mailer: FakeMailer, people: dict[str, User]
) -> None:
    event = await publish(admin)
    await work(resources)
    await answer(event, people[BEN], Response.INTERESTED)  # found it without being told
    await answer(event, people[CAL], Response.DECLINED)
    mailer.sent.clear()

    await pass_time(2 * DAY)
    await work(resources)
    assert mailer.sent == []  # eight days left

    await pass_time(1 * DAY + timedelta(hours=1))
    await work(resources)
    assert [(to, subject) for to, subject, _ in mailer.sent] == [(BEN, "Reminder: Python meetup")]

    # Someone who becomes interested later still gets the last reminder.
    await answer(event, people[ANN], Response.GOING)
    mailer.sent.clear()
    await pass_time(6 * DAY)
    await work(resources)
    assert sorted(to for to, _, _ in mailer.sent) == [ANN, BEN]


async def test_repeating_a_fan_out_sends_nothing_twice(
    resources: Resources, admin: Browser, mailer: FakeMailer, people: dict[str, User]
) -> None:
    await publish(admin)
    job = await Job.find_one({"payload.type": "announcement"})
    assert job is not None
    for _ in range(2):
        await notifications.handle_fanout(resources, job)
    await work(resources)
    await work(resources)
    assert len(mailer.sent) == 1
    assert await Notification.count() == 1


async def test_late_publishing_skips_passed_reminders(
    admin: Browser, people: dict[str, User]
) -> None:
    await publish(admin, days=3)
    occurrences = [
        job.payload["occurrence"] async for job in Job.find({"run_at": {"$gt": utcnow()}})
    ]
    assert occurrences == ["1:1440"]


async def test_after_an_outage_only_the_newest_reminder_goes_out(
    resources: Resources, admin: Browser, mailer: FakeMailer, people: dict[str, User]
) -> None:
    event = await publish(admin)
    await answer(event, people[ANN], Response.GOING)
    await pass_time(9 * DAY + timedelta(hours=1))
    await work(resources)
    assert mailer.subjects(ANN).count("Reminder: Python meetup") == 1


async def test_moving_an_event(
    resources: Resources, admin: Browser, mailer: FakeMailer, people: dict[str, User]
) -> None:
    event = await publish(admin)
    await work(resources)
    await answer(event, people[ANN], Response.GOING)
    mailer.sent.clear()
    url = f"/events/{event['id']}"
    # Two edits within a minute make one message, with the final details.
    for version, venue in ((2, "Room 5"), (3, "Room 6")):
        body = event_body(days=20, venue=venue, version=version)
        assert (await admin.put(url, json=body)).status_code == 200
    await work(resources)
    assert mailer.sent == []
    await pass_time(timedelta(minutes=2))
    await work(resources)
    assert mailer.subjects(ANN) == ["Changed: Python meetup"]
    assert "Room 6" in mailer.sent[0][2]

    # The old schedule's reminders are dead. The new one's work.
    mailer.sent.clear()
    await pass_time(9 * DAY + timedelta(hours=1))
    await work(resources)
    assert mailer.sent == []
    await pass_time(4 * DAY)
    await work(resources)
    assert mailer.subjects(ANN) == ["Reminder: Python meetup"]


async def test_rewording_an_event_tells_nobody(
    resources: Resources, admin: Browser, mailer: FakeMailer, people: dict[str, User]
) -> None:
    body = event_body()
    event = (await admin.post("/events", json=body)).json()
    url = f"/events/{event['id']}"
    await admin.post(f"{url}/publish", json={"version": 1})
    await answer(event, people[ANN], Response.GOING)
    await admin.put(url, json={**body, "title": "Python evening", "version": 2})
    await pass_time(timedelta(minutes=2))
    await work(resources)
    # The announcement had not gone out yet, so it has the new title.
    assert mailer.subjects(ANN) == ["New event: Python evening"]


async def test_cancelling(
    resources: Resources, admin: Browser, mailer: FakeMailer, people: dict[str, User]
) -> None:
    event = await publish(admin)
    await answer(event, people[BEN], Response.INTERESTED)
    await admin.post(f"/events/{event['id']}/cancel", json={"version": 2})
    await pass_time(9 * DAY + timedelta(hours=1))
    await work(resources)
    # No announcement and no reminder of an event that will not happen.
    assert [(to, subject) for to, subject, _ in mailer.sent] == [(BEN, "Cancelled: Python meetup")]


async def test_starting_now_is_for_people_who_are_going(
    resources: Resources, admin: Browser, mailer: FakeMailer, people: dict[str, User]
) -> None:
    event = await publish(admin, days=0.5, notify_at_start=True)
    await work(resources)
    mailer.sent.clear()
    await answer(event, people[ANN], Response.GOING)
    await answer(event, people[BEN], Response.INTERESTED)
    await pass_time(timedelta(hours=12, minutes=5))
    await work(resources)
    assert [(to, subject) for to, subject, _ in mailer.sent] == [
        (ANN, "Starting now: Python meetup")
    ]


# --- Preferences ---


async def test_switched_off_topics_and_muted_tags(
    running_app: FastAPI,
    resources: Resources,
    admin: Browser,
    mailer: FakeMailer,
    people: dict[str, User],
) -> None:
    ann = await sign_in(running_app, await _org(), ANN)
    profile = (await ann.get("/me/profile")).json()
    python = profile["workday_tags"][0]
    saved = await ann.put("/me/preferences", json={"email_off": ["announcements"]})
    assert saved.json()["email_off"] == ["announcements"]
    await publish(admin)
    await work(resources)
    assert mailer.sent == []
    assert (await ann.get("/me/notifications")).json()["unread"] == 1  # still listed in the app

    saved = await ann.put("/me/preferences", json={"muted_tags": [python["id"]]})
    assert saved.json()["muted"] == [{"id": python["id"], "name": "Python"}]
    await publish(admin, title="Second")
    await publish(admin, title="Third", audience={"mode": "everyone"})
    await work(resources)
    assert mailer.subjects(ANN) == []
    assert (await ann.get("/me/events")).json()["total"] == 0
    assert (await ann.get("/me/events", params={"view": "all"})).json()["total"] == 3


async def _org() -> Org:
    org = await Organization.find_one({"slug": "acme"})
    admin = await User.find_one({"email": "admin@example.com"})
    assert org and admin
    return Org(org, admin)


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        # 22:00 to 08:00 in Kolkata, which is five and a half hours ahead of UTC.
        (datetime(2027, 1, 10, 16, 0, tzinfo=UTC), None),
        (datetime(2027, 1, 10, 17, 0, tzinfo=UTC), datetime(2027, 1, 11, 2, 30, tzinfo=UTC)),
        (datetime(2027, 1, 10, 23, 0, tzinfo=UTC), datetime(2027, 1, 11, 2, 30, tzinfo=UTC)),
        (datetime(2027, 1, 11, 2, 30, tzinfo=UTC), None),
    ],
)
async def test_quiet_hours(resources: Resources, now: datetime, expected: datetime | None) -> None:
    some_id = PydanticObjectId()
    preferences = Preferences(
        org_id=some_id, user_id=some_id, quiet_start="22:00", quiet_end="08:00"
    )
    assert quiet_until(preferences, "Asia/Kolkata", now) == expected


@pytest.mark.parametrize(("days", "waits"), [(10, True), (0.02, False)])
async def test_email_waits_for_quiet_hours_unless_the_event_starts_first(
    resources: Resources,
    admin: Browser,
    mailer: FakeMailer,
    people: dict[str, User],
    days: float,
    waits: bool,
) -> None:
    now = utcnow()
    await Preferences(
        org_id=people[ANN].org_id,
        user_id=people[ANN].oid,
        quiet_start=f"{now - timedelta(hours=1):%H:%M}",
        quiet_end=f"{now + timedelta(hours=1):%H:%M}",
    ).insert()
    await change(people[ANN], timezone="UTC")
    await publish(admin, days=days)
    await work(resources)
    assert await Notification.count() == 1  # in-app is immediate
    assert len(mailer.sent) == (0 if waits else 1)
    await pass_time(timedelta(hours=1, minutes=1))
    await work(resources)
    assert len(mailer.sent) == 1


@pytest.mark.parametrize(
    "body",
    [
        {"quiet_start": "22:00"},
        {"quiet_start": "22:00", "quiet_end": "22:00"},
        {"quiet_start": "late", "quiet_end": "08:00"},
        {"email_off": ["everything"]},
    ],
)
async def test_invalid_preferences(admin: Browser, body: dict[str, Any]) -> None:
    assert (await admin.put("/me/preferences", json=body)).status_code == 422


async def test_weekly_limit(
    resources: Resources, admin: Browser, mailer: FakeMailer, people: dict[str, User]
) -> None:
    await Organization.find_all().update({"$set": {"weekly_announcements": 2}})
    for number in range(3):
        await publish(admin, title=f"Event {number}")
        await work(resources)
    assert len(mailer.subjects(ANN)) == 2
    assert await Notification.find({"user_id": people[ANN].oid}).count() == 3
    await pass_time(8 * DAY)
    await publish(admin, title="Next week")
    await work(resources)
    assert mailer.subjects(ANN)[-1] == "New event: Next week"


# --- Delivery problems ---


async def test_email_failures(
    resources: Resources, admin: Browser, mailer: FakeMailer, people: dict[str, User]
) -> None:
    mailer.error = ConnectionError("mail server down")
    await publish(admin)
    for _ in range(5):
        await work(resources)
        delivery = await Delivery.find_one()
        assert delivery is not None
        await Job.find_all().update({"$set": {"run_at": utcnow()}})
    delivery = await Delivery.find_one()
    assert delivery is not None and delivery.status is DeliveryStatus.FAILED
    assert "mail server down" in (delivery.detail or "")


async def test_a_bounced_address_gets_no_more_event_email(
    resources: Resources, admin: Browser, mailer: FakeMailer, people: dict[str, User]
) -> None:
    mailer.error = DeliveryRefusedError("5.1.1 no such user", bad_address=True)
    await publish(admin)
    await work(resources)
    assert await Job.find({"status": JobStatus.FAILED}).count() == 1  # not retried
    mailer.error = None
    await publish(admin, title="Second")
    await work(resources)
    assert mailer.sent == []
    await change(people[ANN], email="ann.new@example.com")
    await publish(admin, title="Third")
    await work(resources)
    assert mailer.subjects("ann.new@example.com") == ["New event: Third"]


async def test_people_who_left_hear_nothing(
    resources: Resources, admin: Browser, mailer: FakeMailer, people: dict[str, User]
) -> None:
    await publish(admin)
    await jobs.run_next(resources, HANDLERS)  # the fan-out
    await change(people[ANN], active=False)
    await work(resources)
    assert mailer.sent == []


async def subscribe(user: User, endpoint: str) -> None:
    await PushSubscription(
        org_id=user.org_id, user_id=user.oid, endpoint=endpoint, p256dh="p", auth="a"
    ).insert()


async def test_push(
    resources: Resources, admin: Browser, pusher: FakePusher, people: dict[str, User]
) -> None:
    for endpoint in ("works", "gone", "busy"):
        await subscribe(people[ANN], endpoint)
    pusher.errors = {"gone": SubscriptionGoneError(), "busy": TemporaryPushError()}
    event = await publish(admin)
    await work(resources)
    [(endpoint, payload)] = pusher.sent
    assert endpoint == "works"
    assert payload["title"] == "New event: Python meetup"
    assert payload["url"] == f"/events/{event['id']}"
    left = {item.endpoint for item in await PushSubscription.find_all().to_list()}
    assert left == {"works", "busy"}
    activity = (await admin.get(f"/events/{event['id']}/activity")).json()
    assert activity["deliveries"]["push"]["sent"] == 1


async def test_push_is_retried_when_no_browser_got_it(
    resources: Resources, admin: Browser, pusher: FakePusher, people: dict[str, User]
) -> None:
    await subscribe(people[ANN], "busy")
    pusher.errors = {"busy": TemporaryPushError()}
    await publish(admin)
    await work(resources)
    pusher.errors = {}
    await Job.find_all().update({"$set": {"run_at": utcnow()}})
    await work(resources)
    assert len(pusher.sent) == 1


SUBSCRIPTION = {
    "endpoint": "https://fcm.googleapis.com/fcm/send/abc",
    "keys": {
        "p256dh": "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4",  # noqa: E501
        "auth": "BTBZMqHH6r4Tts7J_aSIgg",
    },
}


async def test_a_browser_belongs_to_whoever_signed_in_last(
    admin: Browser, rival: Browser, acme: Org, globex: Org
) -> None:
    internal = {**SUBSCRIPTION, "endpoint": "https://10.0.0.1/admin"}
    assert (await admin.post("/me/push-subscriptions", json=internal)).status_code == 422
    for browser in (admin, rival):
        response = await browser.post("/me/push-subscriptions", json=SUBSCRIPTION)
        assert response.status_code == 204, response.text
    [stored] = await PushSubscription.find_all().to_list()
    assert (stored.org_id, stored.user_id) == (globex.organization.oid, globex.admin.oid)
    body = {"endpoint": SUBSCRIPTION["endpoint"]}
    await admin.request("DELETE", "/me/push-subscriptions", json=body)
    assert await PushSubscription.count() == 1  # not theirs any more
    await rival.request("DELETE", "/me/push-subscriptions", json=body)
    assert await PushSubscription.count() == 0


# --- Unsubscribe ---


async def test_unsubscribe_links(
    running_app: FastAPI,
    resources: Resources,
    admin: Browser,
    mailer: FakeMailer,
    people: dict[str, User],
) -> None:
    await publish(admin)
    await work(resources)
    token = mailer.token()
    header = mailer.headers[-1]["List-Unsubscribe"]
    assert re.fullmatch(rf"<http://test/api/v1/unsubscribe/{re.escape(token)}>", header)
    assert mailer.headers[-1]["List-Unsubscribe-Post"] == "List-Unsubscribe=One-Click"

    nobody = new_browser(running_app)
    url = f"/unsubscribe/{token}"
    assert (await nobody.get(url)).json() == {"organization": "Acme", "topic": "announcements"}
    assert await Preferences.count() == 0  # opening the link changes nothing
    for _ in range(2):
        response = await nobody.post(url, data={"List-Unsubscribe": "One-Click"})
        assert response.status_code == 204
    [record] = await EngagementEvent.find_all().to_list()
    assert record.topic == "announcements"
    assert record.user_id == people[ANN].oid
    assert (await nobody.post(f"{url}x")).status_code == 404

    mailer.sent.clear()
    await publish(admin, title="Second")
    await work(resources)
    assert mailer.sent == []

    await nobody.post(url, params={"all_topics": True})
    preferences = await Preferences.find_one()
    assert preferences is not None and len(preferences.email_off) == 3


# --- The employee's side ---


async def test_feed_and_responses(
    running_app: FastAPI, admin: Browser, acme: Org, people: dict[str, User]
) -> None:
    ann, ben = await sign_in(running_app, acme, ANN), await sign_in(running_app, acme, BEN)
    event = await publish(admin, capacity=1)
    draft = (await admin.post("/events", json=event_body(title="Secret"))).json()
    assert (await ann.get(f"/me/events/{draft['id']}")).status_code == 404

    [item] = (await ann.get("/me/events")).json()["items"]
    assert (item["title"], item["matching_tags"], item["places_left"]) == (
        "Python meetup",
        ["Python"],
        1,
    )
    assert (await ben.get("/me/events")).json()["total"] == 0
    assert (await ben.get("/me/events", params={"view": "all"})).json()["total"] == 1

    url = f"/me/events/{event['id']}/response"
    results = await asyncio.gather(
        *(one.put(url, json={"response": "going"}) for one in (ann, ben))
    )
    assert sorted(result.status_code for result in results) == [200, 409]
    first, second = (ann, ben) if results[0].status_code == 200 else (ben, ann)
    assert (await first.put(url, json={"response": "going"})).json()["places_left"] == 0
    assert (await second.put(url, json={"response": "interested"})).status_code == 200
    assert (await first.put(url, json={"response": None})).json()["places_left"] == 1
    assert (await second.put(url, json={"response": "going"})).json()["response"] == "going"
    assert (await second.get("/me/events", params={"view": "mine"})).json()["total"] == 1
    assert (await first.get("/me/events", params={"view": "mine"})).json()["total"] == 0

    await admin.post(f"/events/{event['id']}/cancel", json={"version": 2})
    assert (await ann.put(url, json={"response": "going"})).status_code == 409
    assert (await ann.get(f"/me/events/{event['id']}")).json()["status"] == "cancelled"


async def test_interests(running_app: FastAPI, acme: Org, people: dict[str, User]) -> None:
    ann = await sign_in(running_app, acme, ANN)
    body = {"names": ["chess", "Chess ", "Salsa"]}
    profile = (await ann.put("/me/interests", json=body)).json()
    assert [tag["name"] for tag in profile["interests"]] == ["Chess", "Salsa"]
    assert [tag["name"] for tag in profile["workday_tags"]] == ["Python"]
    assert profile["timezone"] == "Europe/London"


async def test_notification_list(
    running_app: FastAPI,
    resources: Resources,
    admin: Browser,
    acme: Org,
    people: dict[str, User],
) -> None:
    await publish(admin, title="First")
    await publish(admin, title="Second")
    await work(resources)
    ann, ben = await sign_in(running_app, acme, ANN), await sign_in(running_app, acme, BEN)
    listed = (await ann.get("/me/notifications")).json()
    assert [item["title"] for item in listed["items"]] == ["New event: Second", "New event: First"]
    assert listed["unread"] == 2
    assert listed["items"][0]["type"] == MessageType.ANNOUNCEMENT

    url = f"/me/notifications/{listed['items'][0]['id']}/read"
    assert (await ben.post(url)).status_code == 404
    assert (await ann.post(url)).status_code == 204
    assert (await ann.get("/me/notifications")).json()["unread"] == 1
    await ann.post("/me/notifications/read")
    assert (await ann.get("/me/notifications")).json()["unread"] == 0


@pytest.mark.parametrize(
    ("window", "now", "expected"),
    [
        # London's clocks go forward on 28 March 2027 and back on 31 October 2027.
        (("22:00", "08:00"), datetime(2027, 3, 27, 23, 0), datetime(2027, 3, 28, 7, 0)),
        (("22:00", "08:00"), datetime(2027, 10, 30, 22, 0), datetime(2027, 10, 31, 8, 0)),
        # 01:30 does not exist on the spring night.
        (("22:00", "01:30"), datetime(2027, 3, 28, 0, 0), datetime(2027, 3, 28, 1, 30)),
        # 01:30 happens twice on the autumn night, and this is between the two.
        (("22:00", "01:30"), datetime(2027, 10, 31, 1, 0), datetime(2027, 10, 31, 1, 30)),
    ],
)
async def test_quiet_hours_when_the_clocks_change(
    resources: Resources, window: tuple[str, str], now: datetime, expected: datetime
) -> None:
    some_id = PydanticObjectId()
    preferences = Preferences(
        org_id=some_id, user_id=some_id, quiet_start=window[0], quiet_end=window[1]
    )
    found = quiet_until(preferences, "Europe/London", now.replace(tzinfo=UTC))
    assert found == expected.replace(tzinfo=UTC)


async def test_reminders_count_real_hours_across_a_clock_change(resources: Resources) -> None:
    london = ZoneInfo("Europe/London")
    event = Event(
        id=PydanticObjectId(),
        org_id=PydanticObjectId(),
        title="Spring",
        starts_at=datetime(2099, 3, 29, 12, 0, tzinfo=london).astimezone(UTC),  # summer time
        ends_at=datetime(2099, 3, 29, 13, 0, tzinfo=london).astimezone(UTC),
        timezone="Europe/London",
        reminder_minutes=[1440],
        created_by=PydanticObjectId(),
    )
    (job,) = scheduled_jobs(event)
    assert job.run_at is not None
    # 24 real hours earlier, so an hour earlier by the clock the day before.
    assert job.run_at.astimezone(london).hour == 11
