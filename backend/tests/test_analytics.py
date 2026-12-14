"""Every expected number here was counted by hand from the table in `history`."""

import csv
import io
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from beanie import PydanticObjectId
from fastapi import FastAPI

from app.models.base import utcnow
from app.models.event import (
    Attendance,
    CheckInMethod,
    Event,
    EventCategory,
    EventResponse,
    EventStatus,
    Response,
)
from app.models.notification import (
    Channel,
    Delivery,
    DeliveryStatus,
    EngagementEvent,
    EngagementType,
    MessageType,
    Notification,
    Topic,
)
from app.models.tag import Tag, TagKind
from app.models.user import Role, User
from tests.conftest import Browser, Org, make_user, sign_in

pytestmark = pytest.mark.integration

NONE = dict.fromkeys(
    [
        *("told", "clicked", "interested", "told_attended", "going"),
        *("going_held", "kept", "attended", "walk_ins", "unsubscribed"),
    ],
    0,
)


async def add_event(org: Org, title: str, starts_at: datetime, **changes: Any) -> Event:
    fields: dict[str, Any] = {
        "org_id": org.organization.oid,
        "title": title,
        "starts_at": starts_at,
        "ends_at": starts_at + timedelta(hours=2),
        "timezone": "UTC",
        "created_by": org.admin.oid,
        "status": EventStatus.COMPLETED,
        **changes,
    }
    event = Event(**fields)
    await event.insert()
    return event


async def add_person(
    event: Event,
    user: User,
    marks: str,
    channel: Channel = Channel.EMAIL,
    status: DeliveryStatus = DeliveryStatus.SENT,
) -> None:
    """Marks: T told, C clicked, B bot click, A opened in the app, G going, I interested,
    D declined, P present, U unsubscribed from reminders, X from everything."""
    ids: dict[str, Any] = {"org_id": event.org_id, "event_id": event.oid, "user_id": user.oid}
    note = PydanticObjectId()
    if "T" in marks:
        kind = MessageType.ANNOUNCEMENT
        told = Notification(**ids, type=kind, occurrence="", dedupe_key=str(note))
        await told.insert()
        note = told.oid
        await Delivery(**ids, notification_id=note, channel=channel, status=status).insert()
    ids_and_note = {**ids, "notification_id": note}
    for mark, engagement in {
        "C": {"type": EngagementType.CLICK, "channel": channel},
        "B": {"type": EngagementType.CLICK, "channel": channel, "suspected_bot": True},
        "A": {"type": EngagementType.CLICK, "channel": "in_app"},
        "U": {"type": EngagementType.UNSUBSCRIBE, "channel": "email", "topic": Topic.REMINDERS},
        "X": {"type": EngagementType.UNSUBSCRIBE, "channel": "email"},
    }.items():
        if mark in marks:
            await EngagementEvent(**ids_and_note, **engagement).insert()
    for mark, answer in {
        "G": Response.GOING,
        "I": Response.INTERESTED,
        "D": Response.DECLINED,
    }.items():
        if mark in marks:
            await EventResponse(**ids, response=answer).insert()
    if "P" in marks:
        await Attendance(**ids, method=CheckInMethod.CODE).insert()


async def person(number: int) -> User:
    user = await User.find_one({"email": f"p{number}@example.com"})
    assert user is not None
    return user


@pytest.fixture
async def history(acme: Org) -> dict[str, Any]:
    """
    Person  Department   Alpha, 2 Mar  Beta, 20 May   Soon, tomorrow
    0       Engineering  T C G P       T push C G     T G
    1       Engineering  T C A G P     T push         T
    2       Engineering  T C G         T push failed  T
    3       Engineering  T B I P U     T              T
    4       Engineering  T D           T I X          T
    5       Engineering  T             T              -
    6       Sales        T G P         -              -
    7       Sales        P             -              -
    8       Sales        T A           -              -
    """
    org_id = acme.organization.oid
    category = EventCategory(org_id=org_id, name="Tech", name_key="tech")
    await category.insert()
    python = Tag(
        org_id=org_id, kind=TagKind.SKILL, name="Python", aliases=["py"], keys=["python", "py"]
    )
    await python.insert()
    people = [await make_user(acme, Role.EMPLOYEE, f"p{n}@example.com") for n in range(9)]
    for number, user in enumerate(people):
        user.department = "Engineering" if number < 6 else "Sales"
        await user.save()
    march, may = datetime(2026, 3, 2, 10, tzinfo=UTC), datetime(2026, 5, 20, 10, tzinfo=UTC)
    alpha = await add_event(acme, "=Alpha", march, category_id=category.oid, tags=["py"])
    beta = await add_event(acme, "Beta", may, tags=["Python", "Chess"])
    cancelled = await add_event(acme, "Off", may, status=EventStatus.CANCELLED)
    soon = await add_event(acme, "Soon", utcnow() + timedelta(days=1), status=EventStatus.PUBLISHED)
    for user, marks in zip(
        people, ("TCGP", "TCAGP", "TCG", "TBIPU", "TD", "T", "TGP", "P", "TA"), strict=True
    ):
        await add_person(alpha, user, marks)
        await add_person(cancelled, user, "TCG")
    failed = DeliveryStatus.FAILED
    await add_person(beta, people[0], "TCG", Channel.PUSH)
    await add_person(beta, people[1], "T", Channel.PUSH)
    await add_person(beta, people[2], "T", Channel.PUSH, failed)
    await add_person(beta, people[3], "T")
    await add_person(beta, people[4], "TIX")
    await add_person(beta, people[5], "T")
    for user, marks in zip(people, ("TG", "T", "T", "T", "T"), strict=False):
        await add_person(soon, user, marks)
    return {"category": str(category.oid), "alpha": alpha}


SPRING = {"from": "2026-03-01", "to": "2026-05-31"}

ALPHA = NONE | {
    "told": 8,
    "clicked": 4,  # 0, 1, 2 and 8, but not the scanner that opened 3's link
    "interested": 5,  # 0, 1, 2, 3, 6
    "told_attended": 4,  # 0, 1, 3, 6
    "going": 4,  # 0, 1, 2, 6
    "going_held": 4,
    "kept": 3,  # 0, 1, 6
    "attended": 5,  # 0, 1, 3, 6, 7
    "walk_ins": 2,  # 3, 7
    "unsubscribed": 1,
}
BETA = NONE | {
    "told": 6,
    "clicked": 1,
    "interested": 2,
    "going": 1,
    "going_held": 1,
    "unsubscribed": 1,
}


async def overview(browser: Browser, **params: str) -> dict[str, Any]:
    response = await browser.get("/analytics/overview", params={**SPRING, **params})
    assert response.status_code == 200, response.text
    found: dict[str, Any] = response.json()
    return found


async def test_figures_match_hand_counts(admin: Browser, history: dict[str, Any]) -> None:
    found = await overview(admin)
    both = {name: ALPHA[name] + BETA[name] for name in NONE}
    assert found["total"] == both
    assert found["event_count"] == 2
    assert [(row["title"], row["category"], row["figures"]) for row in found["events"]] == [
        ("Beta", None, BETA),
        ("=Alpha", "Tech", ALPHA),
    ]
    assert found["channels"] == [
        {"channel": "email", "delivered": 11, "clicked": 3},
        {"channel": "push", "delivered": 2, "clicked": 1},
        {"channel": "in_app", "delivered": 14, "clicked": 2},
    ]
    assert found["unsubscribed_topics"] == {"reminders": 1, "all": 1}
    assert [(row["name"], row["events"], row["figures"]) for row in found["tags"]] == [
        ("Python", 2, both),
        ("Chess", 1, BETA),
    ]
    assert found["period"] == "week"
    weeks = {row["start"]: row["figures"] for row in found["trend"]}
    assert len(weeks) == 14 and next(iter(weeks)) == "2026-02-23"
    assert weeks["2026-03-02"] == ALPHA and weeks["2026-05-18"] == BETA
    assert weeks["2026-03-09"] == NONE


async def test_small_groups_are_hidden(admin: Browser, acme: Org, history: dict[str, Any]) -> None:
    # Three people in Sales. Engineering is hidden too, or a subtraction would reveal them.
    found = await overview(admin)
    assert (found["departments"], found["hidden_departments"]) == ([], 2)

    sales = await overview(admin, department="Sales")
    assert sales["total"] is None
    assert (sales["channels"], sales["unsubscribed_topics"], sales["tags"]) == ([], {}, [])
    assert [row["figures"] for row in sales["events"]] == [NONE, None]
    assert all(row["figures"] in (NONE, None) for row in sales["trend"])

    for number in (9, 10):
        user = await make_user(acme, Role.EMPLOYEE, f"p{number}@example.com")
        user.department = "Sales"
        await user.save()
        await add_person(history["alpha"], user, "T")
    found = await overview(admin)
    assert found["hidden_departments"] == 0
    assert [
        (row["name"], row["figures"]["told"], row["figures"]["attended"])
        for row in found["departments"]
    ] == [("Engineering", 12, 3), ("Sales", 4, 2)]


async def test_filters(admin: Browser, history: dict[str, Any]) -> None:
    assert (await overview(admin, category_id=history["category"]))["total"] == ALPHA
    engineering = (await overview(admin, department="Engineering"))["total"]
    assert (engineering["told"], engineering["clicked"], engineering["attended"]) == (12, 4, 3)
    assert (await overview(admin, **{"from": "2026-05-20", "to": "2026-05-20"}))["total"] == BETA
    empty = await overview(admin, **{"from": "2026-05-21", "to": "2026-05-22"})
    assert (empty["event_count"], empty["total"]) == (0, NONE)
    assert (await overview(admin, **{"from": "2026-01-01"}))["period"] == "month"

    # Nobody can have come to an event that has not begun.
    today = utcnow().date()
    ahead = {"from": today.isoformat(), "to": (today + timedelta(days=3)).isoformat()}
    soon = (await overview(admin, **ahead))["total"]
    assert (soon["told"], soon["going"], soon["going_held"]) == (5, 1, 0)

    for bad in ({"from": "2026-06-01"}, {"to": "2036-01-01"}, {"to": "x"}, {"from": "0001-01-01"}):
        response = await admin.get("/analytics/overview", params={**SPRING, **bad})
        assert response.status_code == 422


async def test_days_follow_the_organizations_time_zone(admin: Browser, acme: Org) -> None:
    await add_event(acme, "Late", datetime(2026, 6, 30, 23, 30, tzinfo=UTC))  # 1 July in London
    june = await overview(admin, **{"from": "2026-06-30", "to": "2026-06-30"})
    july = await overview(admin, **{"from": "2026-07-01", "to": "2026-07-01"})
    assert (june["event_count"], july["event_count"]) == (0, 1)


async def test_export(admin: Browser, history: dict[str, Any]) -> None:
    response = await admin.get("/analytics/export", params=SPRING)
    assert "events-2026-03-01-to-2026-05-31.csv" in response.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
    assert [row["Event"] for row in rows] == ["Beta", "'=Alpha"]
    assert (rows[1]["Told"], rows[1]["Click rate %"]) == ("8", "50.0")
    assert (rows[1]["Attended of going"], rows[1]["Attendance rate %"]) == ("3", "75.0")
    hidden = await admin.get("/analytics/export", params={**SPRING, "department": "Sales"})
    assert "Hidden: fewer than 5 people" in hidden.text


async def test_who_can_see_it(
    running_app: FastAPI, acme: Org, rival: Browser, history: dict[str, Any]
) -> None:
    assert (await overview(rival))["event_count"] == 0
    stolen = await overview(rival, category_id=history["category"], department="Engineering")
    assert stolen["total"] == NONE
    await make_user(acme, Role.EVENT_MANAGER, "manager@example.com")
    manager = await sign_in(running_app, acme, "manager@example.com")
    assert (await overview(manager))["event_count"] == 2
    employee = await sign_in(running_app, acme, "p0@example.com")
    for path in ("overview", "export"):
        response = await employee.get(f"/analytics/{path}", params=SPRING)
        assert response.status_code == 403


async def test_an_events_clicks_are_hidden_when_few_were_told(
    admin: Browser, acme: Org, history: dict[str, Any]
) -> None:
    small = await add_event(acme, "Small", utcnow())
    for number in range(4):
        await add_person(small, await person(number), "TC")
    activity = (await admin.get(f"/events/{small.oid}/activity")).json()
    assert (activity["announced"], activity["clicked"]) == (4, None)
    activity = (await admin.get(f"/events/{history['alpha'].oid}/activity")).json()
    assert activity["clicked"] == 4
