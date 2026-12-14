from datetime import datetime
from typing import Annotated, Any, Self

from beanie import PydanticObjectId
from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field, HttpUrl, NaiveDatetime, StringConstraints, model_validator

from app.api.deps import EventManagerDep, ResourcesDep
from app.api.types import Name, ReminderMinutes, Timezone
from app.core.rate_limit import limit
from app.models.event import Attendance, Audience, Event, EventResponse, EventStatus, Response
from app.models.notification import (
    Basis,
    Channel,
    Delivery,
    DeliveryStatus,
    EngagementEvent,
    EngagementType,
    MessageType,
    Notification,
)
from app.models.tag import Tag, TagKind
from app.models.user import User
from app.recommender.scoring import Subject, load_scorers, recommended_people
from app.recommender.suggest import Source, suggest_tags
from app.services import events
from app.services.analytics import too_few
from app.services.audience import Matcher, Recipient, matching_people

router = APIRouter(prefix="/events", tags=["events"])

SAMPLE_SIZE = 10

TagName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Venue = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]

Place = Annotated[str, StringConstraints(max_length=200)]


class AudienceIn(Audience):
    departments: list[Place] = Field(default=[], max_length=100)
    locations: list[Place] = Field(default=[], max_length=100)


class EventIn(BaseModel):
    """Times are wall-clock times in `timezone`; the server converts them to UTC."""

    title: Name
    description: str = Field(default="", max_length=10_000)
    category_id: PydanticObjectId | None = None
    tags: list[TagName] = Field(default=[], max_length=30)
    audience: AudienceIn = Field(default_factory=AudienceIn)
    venue: Venue | None = None
    online_url: HttpUrl | None = None
    starts_at_local: NaiveDatetime
    ends_at_local: NaiveDatetime
    timezone: Timezone
    capacity: int | None = Field(default=None, ge=1, le=1_000_000)
    reminder_minutes: ReminderMinutes = []
    notify_at_start: bool = False

    def times(self) -> tuple[datetime, datetime]:
        return (
            events.local_to_utc(self.starts_at_local, self.timezone),
            events.local_to_utc(self.ends_at_local, self.timezone),
        )

    @model_validator(mode="after")
    def check_times(self) -> Self:
        starts_at, ends_at = self.times()
        if ends_at <= starts_at:
            raise ValueError("The event must end after it starts")
        return self

    def fields(self) -> dict[str, Any]:
        starts_at, ends_at = self.times()
        unique_tags = {tag.casefold(): tag for tag in reversed(self.tags)}
        return self.model_dump(exclude={"starts_at_local", "ends_at_local", "version"}) | {
            "tags": sorted(unique_tags.values(), key=str.casefold),
            "venue": self.venue or None,
            "online_url": str(self.online_url) if self.online_url else None,
            "starts_at": starts_at,
            "ends_at": ends_at,
        }


class EventUpdate(EventIn):
    version: int


class VersionIn(BaseModel):
    version: int


class EventOut(BaseModel):
    id: PydanticObjectId
    title: str
    description: str
    category_id: PydanticObjectId | None
    tags: list[str]
    venue: str | None
    online_url: str | None
    starts_at: datetime
    ends_at: datetime
    starts_at_local: datetime
    ends_at_local: datetime
    timezone: str
    capacity: int | None
    audience: Audience
    reminder_minutes: list[int]
    notify_at_start: bool
    status: EventStatus
    version: int


class EventPage(BaseModel):
    items: list[EventOut]
    total: int


def _out(event: Event) -> EventOut:
    return EventOut.model_validate(event, from_attributes=True)


@router.get("")
async def list_events(
    tenant: EventManagerDep,
    event_status: Annotated[EventStatus | None, Query(alias="status")] = None,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 20,
) -> EventPage:
    found = tenant.find(Event, {"status": event_status} if event_status else None)
    total = await found.count()
    items = await found.sort("-starts_at", "-_id").skip((page - 1) * size).limit(size).to_list()
    return EventPage(items=[_out(event) for event in items], total=total)


@router.post("", status_code=status.HTTP_201_CREATED)
async def create(body: EventIn, tenant: EventManagerDep) -> EventOut:
    return _out(await events.create_event(tenant, body.fields()))


class AudienceOptions(BaseModel):
    departments: list[str]
    locations: list[str]
    tags: list[str]


@router.get("/audience-options")
async def audience_options(tenant: EventManagerDep) -> AudienceOptions:
    """Values the organization's people have, to choose from in the editor."""
    people = {"org_id": tenant.org_id, "active": True}
    users = User.get_pymongo_collection()
    departments, locations = [
        sorted(value for value in await users.distinct(name, people) if value)
        for name in ("department", "location")
    ]
    tags = {tag.name for tag in await tenant.find(Tag).to_list()}
    return AudienceOptions(
        departments=departments, locations=locations, tags=sorted(tags, key=str.casefold)
    )


class SuggestIn(BaseModel):
    title: Name
    description: str = Field(default="", max_length=10_000)


class Suggestions(BaseModel):
    tags: list[str]
    source: Source  # model, or a simpler way if the model is not available


@router.post("/suggest-tags")
async def suggest(body: SuggestIn, tenant: EventManagerDep, resources: ResourcesDep) -> Suggestions:
    """Tags the organization already has that suit the text. The manager decides."""
    await limit(resources.redis, f"suggest-tags:{tenant.user.oid}", 60)
    # A group such as "New Parents" says who people are, so only a person should pick one.
    tags = await tenant.find(Tag, {"kind": {"$ne": TagKind.GROUP}}).to_list()
    names = sorted({tag.name for tag in tags}, key=str.casefold)
    found, source = await suggest_tags(resources.ai, body.title, body.description, names)
    return Suggestions(tags=found, source=source)


class AudiencePreviewIn(BaseModel):
    title: str = Field(default="", max_length=200)  # these three are for recommending
    description: str = Field(default="", max_length=10_000)
    category_id: PydanticObjectId | None = None
    tags: list[TagName] = Field(default=[], max_length=30)
    audience: AudienceIn


class PreviewPerson(BaseModel):
    name: str
    department: str | None
    tags: list[str]
    basis: Basis


class AudiencePreview(BaseModel):
    count: int
    sample: list[PreviewPerson]
    unknown_tags: list[str]  # nobody in the organization has these
    without_ai: bool = False  # recommending fell back to tags and past events


def _preview_person(person: Recipient) -> PreviewPerson:
    return PreviewPerson(
        name=person.user.name,
        department=person.user.department,
        tags=person.tags,
        basis=person.basis,
    )


@router.post("/audience-preview")
async def audience_preview(
    body: AudiencePreviewIn, tenant: EventManagerDep, resources: ResourcesDep
) -> AudiencePreview:
    """Who would be told about an event, using the same rules as publishing."""
    if body.audience.mode == "recommended":
        topic = Subject(body.title, body.description, body.tags, body.audience, body.category_id)
        [scorer] = await load_scorers(resources.ai, tenant.org_id, [topic])
        people = await recommended_people(scorer, tenant.org_id)
        return AudiencePreview(
            count=len(people),
            sample=[_preview_person(person) for person in people[:SAMPLE_SIZE]],
            unknown_tags=scorer.matcher.unknown,
            without_ai=scorer.closeness is None,
        )
    matcher = await Matcher.load(tenant.org_id, body.tags, body.audience)
    result = AudiencePreview(count=0, sample=[], unknown_tags=matcher.unknown)
    async for batch in matching_people(tenant.org_id, matcher):
        room = SAMPLE_SIZE - len(result.sample)
        result.sample += [_preview_person(person) for person in batch[:room]]
        result.count += len(batch)
    return result


@router.get("/{event_id}")
async def read(event_id: PydanticObjectId, tenant: EventManagerDep) -> EventOut:
    return _out(await tenant.get(Event, event_id))


@router.put("/{event_id}")
async def update(
    event_id: PydanticObjectId,
    body: EventUpdate,
    tenant: EventManagerDep,
    resources: ResourcesDep,
) -> EventOut:
    event = await events.update_event(
        resources.mongo, tenant, event_id, body.version, body.fields()
    )
    return _out(event)


@router.delete("/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete(event_id: PydanticObjectId, tenant: EventManagerDep) -> None:
    await events.delete_event(tenant, event_id)


@router.post("/{event_id}/publish")
async def publish(
    event_id: PydanticObjectId, body: VersionIn, tenant: EventManagerDep, resources: ResourcesDep
) -> EventOut:
    return _out(await events.publish_event(resources.mongo, tenant, event_id, body.version))


@router.post("/{event_id}/cancel")
async def cancel(
    event_id: PydanticObjectId, body: VersionIn, tenant: EventManagerDep, resources: ResourcesDep
) -> EventOut:
    return _out(await events.cancel_event(resources.mongo, tenant, event_id, body.version))


class Activity(BaseModel):
    announced: int  # people told that the event exists
    responses: dict[Response, int]
    deliveries: dict[Channel, dict[DeliveryStatus, int]]
    clicked: int | None  # people who opened a message; None when too few were told
    attended: int


@router.get("/{event_id}/activity")
async def activity(event_id: PydanticObjectId, tenant: EventManagerDep) -> Activity:
    """Who was told and how they answered, in numbers."""
    event = await tenant.get(Event, event_id)
    match = {"$match": {"event_id": event.oid}}
    answers = await EventResponse.get_pymongo_collection().aggregate(
        [match, {"$group": {"_id": "$response", "count": {"$sum": 1}}}]
    )
    responses = dict.fromkeys(Response, 0)
    async for row in answers:
        responses[Response(row["_id"])] = row["count"]
    group = {"_id": {"channel": "$channel", "status": "$status"}, "count": {"$sum": 1}}
    sent = await Delivery.get_pymongo_collection().aggregate([match, {"$group": group}])
    deliveries = {channel: dict.fromkeys(DeliveryStatus, 0) for channel in Channel}
    async for row in sent:
        key = row["_id"]
        deliveries[Channel(key["channel"])][DeliveryStatus(key["status"])] = row["count"]
    announced = await tenant.find(
        Notification, {"event_id": event.oid, "type": MessageType.ANNOUNCEMENT}
    ).count()
    clicks = {"event_id": event.oid, "type": EngagementType.CLICK.value, "suspected_bot": False}
    clicked = await EngagementEvent.get_pymongo_collection().distinct("user_id", clicks)
    return Activity(
        announced=announced,
        responses=responses,
        deliveries=deliveries,
        clicked=None if too_few(announced) else len(clicked),
        attended=await tenant.find(Attendance, {"event_id": event.oid}).count(),
    )
