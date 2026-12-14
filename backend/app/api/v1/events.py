from datetime import datetime
from typing import Annotated, Any, Self

from beanie import PydanticObjectId
from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field, HttpUrl, NaiveDatetime, StringConstraints, model_validator

from app.api.deps import EventManagerDep
from app.api.types import Name, ReminderMinutes, Timezone
from app.models.event import Event, EventStatus
from app.services import events

router = APIRouter(prefix="/events", tags=["events"])

Tag = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=60)]
Venue = Annotated[str, StringConstraints(strip_whitespace=True, max_length=300)]


class EventIn(BaseModel):
    """Times are wall-clock times in `timezone`; the server converts them to UTC."""

    title: Name
    description: str = Field(default="", max_length=10_000)
    category_id: PydanticObjectId | None = None
    tags: list[Tag] = Field(default=[], max_length=30)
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


@router.get("/{event_id}")
async def read(event_id: PydanticObjectId, tenant: EventManagerDep) -> EventOut:
    return _out(await tenant.get(Event, event_id))


@router.put("/{event_id}")
async def update(
    event_id: PydanticObjectId, body: EventUpdate, tenant: EventManagerDep
) -> EventOut:
    return _out(await events.update_event(tenant, event_id, body.version, body.fields()))


@router.delete("/{event_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete(event_id: PydanticObjectId, tenant: EventManagerDep) -> None:
    await events.delete_event(tenant, event_id)


@router.post("/{event_id}/publish")
async def publish(event_id: PydanticObjectId, body: VersionIn, tenant: EventManagerDep) -> EventOut:
    return _out(await events.publish_event(tenant, event_id, body.version))


@router.post("/{event_id}/cancel")
async def cancel(event_id: PydanticObjectId, body: VersionIn, tenant: EventManagerDep) -> EventOut:
    return _out(await events.cancel_event(tenant, event_id, body.version))
