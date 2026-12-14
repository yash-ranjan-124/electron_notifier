"""What employees see and control: their events, notifications and settings."""

from datetime import datetime, time
from typing import Annotated, Literal, Self

from beanie import PydanticObjectId
from fastapi import APIRouter, HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints, field_validator, model_validator
from pymongo import DESCENDING

from app.api.deps import ResourcesDep, TenantDep
from app.channels.web_push import check_subscription
from app.core.ai import Ai
from app.core.rate_limit import limit
from app.core.tenancy import Tenant
from app.models.base import utcnow
from app.models.event import (
    Attendance,
    Event,
    EventCategory,
    EventResponse,
    EventStatus,
    Response,
)
from app.models.notification import (
    Basis,
    MessageType,
    Notification,
    Preferences,
    PushSubscription,
    Topic,
)
from app.models.organization import Organization
from app.models.tag import Tag, TagKind
from app.models.user import User
from app.recommender.scoring import Match, Subject, load_scorers
from app.services import attendance
from app.services.audience import load_preferences
from app.services.engagement import record_click
from app.services.messages import write_message
from app.services.privacy import export_person
from app.services.responses import respond, visible_event
from app.services.tags import TagIndex

router = APIRouter(prefix="/me", tags=["me"])

MAX_FEED = 500
MAX_BROWSERS = 20


# --- Events ---


class MyEvent(BaseModel):
    id: PydanticObjectId
    title: str
    description: str
    category: str | None
    tags: list[str]
    venue: str | None
    online_url: str | None
    starts_at: datetime
    ends_at: datetime
    starts_at_local: datetime
    ends_at_local: datetime
    timezone: str
    status: EventStatus
    places_left: int | None
    response: Response | None
    matching_tags: list[str]  # the person's tags behind the suggestion
    basis: Basis | None  # why it is suggested
    attended: bool
    check_in_open: bool


class MyEventPage(BaseModel):
    items: list[MyEvent]
    total: int


async def _with_matches(
    ai: Ai, tenant: Tenant, events: list[Event]
) -> list[tuple[Event, Match | None]]:
    """Each event with how well it suits the person, or None if it is not for them."""
    preferences = (await load_preferences([tenant.user]))[tenant.user.oid]
    topics = [Subject.of(event) for event in events]
    # The worker prepares the vectors, so a page never waits for the model.
    scorers = await load_scorers(ai, tenant.org_id, topics, user=tenant.user, ask=False)
    return [
        (event, scorer.score(tenant.user, preferences.muted_tags))
        for event, scorer in zip(events, scorers, strict=True)
    ]


async def _answers(tenant: Tenant, events: list[Event]) -> dict[PydanticObjectId, Response]:
    query = {"user_id": tenant.user.oid, "event_id": {"$in": [event.oid for event in events]}}
    return {
        item.event_id: item.response for item in await tenant.find(EventResponse, query).to_list()
    }


async def _out(
    tenant: Tenant,
    found: list[tuple[Event, Match | None]],
    answers: dict[PydanticObjectId, Response],
) -> list[MyEvent]:
    categories = {item.oid: item.name for item in await tenant.find(EventCategory).to_list()}
    ids = [event.oid for event, _ in found]
    present = await tenant.find(
        Attendance, {"user_id": tenant.user.oid, "event_id": {"$in": ids}}
    ).to_list()
    attended = {item.event_id for item in present}
    result = []
    for event, match in found:
        left = None if event.capacity is None else max(0, event.capacity - event.going_count)
        result.append(
            MyEvent(
                **event.model_dump(include=set(MyEvent.model_fields) - {"id"}),
                id=event.oid,
                starts_at_local=event.starts_at_local,
                ends_at_local=event.ends_at_local,
                category=categories.get(event.category_id) if event.category_id else None,
                places_left=left,
                response=answers.get(event.oid),
                matching_tags=match.tags if match else [],
                basis=match.basis if match else None,
                attended=event.oid in attended,
                check_in_open=attendance.check_in_open(event),
            )
        )
    return result


@router.get("/events")
async def my_events(
    tenant: TenantDep,
    resources: ResourcesDep,
    view: Literal["for_you", "mine", "all"] = "for_you",
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> MyEventPage:
    """Events that have not ended, soonest first. `mine` are those the person said yes to,
    `for_you` those that suit them, best first."""
    query = {"status": EventStatus.PUBLISHED, "ends_at": {"$gt": utcnow()}}
    events = await tenant.find(Event, query).sort("starts_at", "_id").limit(MAX_FEED).to_list()
    answers = await _answers(tenant, events)
    found = await _with_matches(resources.ai, tenant, events)
    if view == "for_you":
        suited = [
            (event, match)
            for event, match in found
            if match and (match.basis or event.audience.mode == "everyone")
        ]
        # Rounded, so that among events that suit about equally the next one comes first.
        found = [*sorted(suited, key=lambda item: -round(item[1].score, 1))]
    elif view == "mine":
        yes = (Response.INTERESTED, Response.GOING)
        found = [item for item in found if answers.get(item[0].oid) in yes]
    start = (page - 1) * size
    return MyEventPage(
        items=await _out(tenant, found[start : start + size], answers), total=len(found)
    )


@router.get("/events/{event_id}")
async def my_event(
    event_id: PydanticObjectId, tenant: TenantDep, resources: ResourcesDep
) -> MyEvent:
    event = await visible_event(tenant, event_id)
    found = await _with_matches(resources.ai, tenant, [event])
    return (await _out(tenant, found, await _answers(tenant, [event])))[0]


class ResponseIn(BaseModel):
    response: Response | None  # None withdraws the answer


@router.put("/events/{event_id}/response")
async def answer(
    event_id: PydanticObjectId, body: ResponseIn, tenant: TenantDep, resources: ResourcesDep
) -> MyEvent:
    await respond(resources.mongo, tenant, event_id, body.response)
    return await my_event(event_id, tenant, resources)


class CheckInBody(BaseModel):
    code: str = Field(max_length=20)


@router.post("/events/{event_id}/check-in")
async def check_in(
    event_id: PydanticObjectId, body: CheckInBody, tenant: TenantDep, resources: ResourcesDep
) -> MyEvent:
    event = await visible_event(tenant, event_id)
    await limit(resources.redis, f"check-in:{tenant.user.oid}:{event_id}", 10)
    await attendance.check_in(tenant, event, body.code)
    return await my_event(event_id, tenant, resources)


@router.post("/events/{event_id}/join")
async def join(event_id: PydanticObjectId, tenant: TenantDep, resources: ResourcesDep) -> MyEvent:
    await attendance.join_online(tenant, await visible_event(tenant, event_id))
    return await my_event(event_id, tenant, resources)


# --- Notifications ---


class NotificationOut(BaseModel):
    id: PydanticObjectId
    event_id: PydanticObjectId
    type: MessageType
    title: str
    body: str
    reason: str
    created_at: datetime
    read: bool


class NotificationPage(BaseModel):
    items: list[NotificationOut]
    total: int
    unread: int


@router.get("/notifications")
async def notifications(
    tenant: TenantDep,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> NotificationPage:
    mine = {"user_id": tenant.user.oid}
    newest_first = [("created_at", DESCENDING), ("_id", DESCENDING)]
    found = (
        await tenant.find(Notification, mine)
        .sort(newest_first)  # type: ignore[arg-type]
        .skip((page - 1) * size)
        .limit(size)
        .to_list()
    )
    event_ids = list({item.event_id for item in found})
    events = {
        event.oid: event
        for event in await tenant.find(Event, {"_id": {"$in": event_ids}}).to_list()
    }
    org = await Organization.get(tenant.org_id)
    items = []
    for item in found:
        if item.event_id not in events:
            continue
        message = write_message(
            item.type, events[item.event_id], item.tags, org.name if org else "", item.basis
        )
        items.append(
            NotificationOut(
                id=item.oid,
                event_id=item.event_id,
                type=item.type,
                title=message.title,
                body=message.body,
                reason=message.reason,
                created_at=item.created_at,
                read=item.read_at is not None,
            )
        )
    return NotificationPage(
        items=items,
        total=await tenant.find(Notification, mine).count(),
        unread=await tenant.find(Notification, {**mine, "read_at": None}).count(),
    )


@router.post("/notifications/read", status_code=status.HTTP_204_NO_CONTENT)
async def read_all(tenant: TenantDep) -> None:
    unread = {"user_id": tenant.user.oid, "read_at": None}
    await tenant.find(Notification, unread).update({"$set": {"read_at": utcnow()}})


@router.post("/notifications/{notification_id}/read", status_code=status.HTTP_204_NO_CONTENT)
async def read(notification_id: PydanticObjectId, tenant: TenantDep) -> None:
    """Called when someone opens a notification."""
    notification = await tenant.get(Notification, notification_id)
    if notification.user_id != tenant.user.oid:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Notification not found")
    await Notification.find_one({"_id": notification_id, "read_at": None}).update(
        {"$set": {"read_at": utcnow()}}
    )
    await record_click(
        tenant.org_id, tenant.user.oid, notification.event_id, notification_id, "in_app"
    )


# --- Profile ---

Interest = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]


class ProfileTag(BaseModel):
    id: PydanticObjectId
    kind: TagKind
    name: str


class Profile(BaseModel):
    timezone: str  # used for quiet hours
    workday_tags: list[ProfileTag]
    interests: list[ProfileTag]
    suggestions: list[str]


class InterestsIn(BaseModel):
    names: list[Interest] = Field(max_length=50)


async def _profile(tenant: Tenant, user: User) -> Profile:
    tags = await tenant.find(Tag).to_list()
    tags.sort(key=lambda tag: tag.name.casefold())

    def own(ids: list[PydanticObjectId]) -> list[ProfileTag]:
        return [
            ProfileTag(id=tag.oid, kind=tag.kind, name=tag.name) for tag in tags if tag.oid in ids
        ]

    org = await Organization.get(tenant.org_id)
    return Profile(
        timezone=user.timezone or (org.timezone if org else "UTC"),
        workday_tags=own(user.workday_tags),
        interests=own(user.self_tags),
        suggestions=list(dict.fromkeys(tag.name for tag in tags if tag.kind is not TagKind.GROUP)),
    )


@router.get("/profile")
async def profile(tenant: TenantDep) -> Profile:
    return await _profile(tenant, tenant.user)


@router.put("/interests")
async def save_interests(body: InterestsIn, tenant: TenantDep) -> Profile:
    """Kept apart from Workday's tags, so a sync never removes them."""
    index = TagIndex(tenant.org_id)
    await index.load()
    ids = sorted(await index.resolve(TagKind.INTEREST, body.names))
    user = await User.find_and_update({"_id": tenant.user.oid}, {"$set": {"self_tags": ids}})
    return await _profile(tenant, user or tenant.user)


# --- Preferences ---


class PreferencesBody(BaseModel):
    email_off: list[Topic] = []
    push_off: list[Topic] = []
    muted_tags: list[PydanticObjectId] = Field(default=[], max_length=500)
    quiet_start: str | None = None
    quiet_end: str | None = None

    @field_validator("quiet_start", "quiet_end")
    @classmethod
    def check_time(cls, value: str | None) -> str | None:
        if value is None:
            return None
        try:
            return f"{time.fromisoformat(value).replace(tzinfo=None):%H:%M}"
        except ValueError:
            raise ValueError("Use a time like 22:00") from None

    @model_validator(mode="after")
    def check_quiet_hours(self) -> Self:
        if (self.quiet_start is None) != (self.quiet_end is None):
            raise ValueError("Set both the start and the end of quiet hours")
        if self.quiet_start is not None and self.quiet_start == self.quiet_end:
            raise ValueError("Quiet hours must start and end at different times")
        return self


class MutedTag(BaseModel):
    id: PydanticObjectId
    name: str


class PreferencesOut(PreferencesBody):
    muted: list[MutedTag]


async def _preferences_out(tenant: Tenant) -> PreferencesOut:
    saved = (await load_preferences([tenant.user]))[tenant.user.oid]
    tags = await tenant.find(Tag, {"_id": {"$in": saved.muted_tags}}).to_list()
    return PreferencesOut(
        **saved.model_dump(include=set(PreferencesBody.model_fields)),
        muted=[MutedTag(id=tag.oid, name=tag.name) for tag in tags],
    )


@router.get("/preferences")
async def preferences(tenant: TenantDep) -> PreferencesOut:
    return await _preferences_out(tenant)


@router.put("/preferences")
async def save_preferences(body: PreferencesBody, tenant: TenantDep) -> PreferencesOut:
    known = await tenant.find(Tag, {"_id": {"$in": body.muted_tags}}).to_list()
    fields = body.model_dump(mode="json") | {"muted_tags": [tag.oid for tag in known]}
    await Preferences.get_pymongo_collection().update_one(
        {"user_id": tenant.user.oid},
        {"$set": fields, "$setOnInsert": {"org_id": tenant.org_id, "created_at": utcnow()}},
        upsert=True,
    )
    return await _preferences_out(tenant)


# --- Browser push ---


class PushKey(BaseModel):
    public_key: str | None  # None: push is switched off


class SubscriptionKeys(BaseModel):
    p256dh: str = Field(max_length=200)
    auth: str = Field(max_length=100)


class SubscriptionIn(BaseModel):
    endpoint: str = Field(max_length=2000)
    keys: SubscriptionKeys


class EndpointIn(BaseModel):
    endpoint: str = Field(max_length=2000)


@router.get("/push-key")
async def push_key(tenant: TenantDep, resources: ResourcesDep) -> PushKey:
    return PushKey(public_key=resources.pusher.public_key)


@router.post("/push-subscriptions", status_code=status.HTTP_204_NO_CONTENT)
async def subscribe(body: SubscriptionIn, tenant: TenantDep, resources: ResourcesDep) -> None:
    try:
        check_subscription(resources.settings, body.endpoint, body.keys.p256dh, body.keys.auth)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    others = {"user_id": tenant.user.oid, "endpoint": {"$ne": body.endpoint}}
    if await tenant.find(PushSubscription, others).count() >= MAX_BROWSERS:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Push is already on in too many browsers. Switch one off."
        )
    # A browser has one subscription, so it moves to whoever signed in there last.
    await PushSubscription.get_pymongo_collection().update_one(
        {"endpoint": body.endpoint},
        {
            "$set": {
                "org_id": tenant.org_id,
                "user_id": tenant.user.oid,
                "p256dh": body.keys.p256dh,
                "auth": body.keys.auth,
            },
            "$setOnInsert": {"created_at": utcnow()},
        },
        upsert=True,
    )


@router.delete("/push-subscriptions", status_code=status.HTTP_204_NO_CONTENT)
async def unsubscribe(body: EndpointIn, tenant: TenantDep) -> None:
    mine = {"user_id": tenant.user.oid, "endpoint": body.endpoint}
    await tenant.find(PushSubscription, mine).delete()


@router.get("/export")
async def export(tenant: TenantDep, resources: ResourcesDep) -> JSONResponse:
    """A copy of everything we hold about the person signed in."""
    await limit(resources.redis, f"export:{tenant.user.oid}", 10)
    return JSONResponse(
        await export_person(tenant.user),
        headers={"Content-Disposition": 'attachment; filename="my-data.json"'},
    )
