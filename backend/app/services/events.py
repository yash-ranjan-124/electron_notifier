from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from beanie import PydanticObjectId
from fastapi import HTTPException, status

from app.core.tenancy import Tenant
from app.models.base import utcnow
from app.models.event import Event, EventCategory, EventStatus


def local_to_utc(local: datetime, timezone: str) -> datetime:
    """Convert a wall-clock time. When clocks go back, the first occurrence is used."""
    zone = ZoneInfo(timezone)
    result = local.replace(tzinfo=zone).astimezone(UTC)
    if result.astimezone(zone).replace(tzinfo=None) != local:
        raise ValueError(f"{local:%Y-%m-%d %H:%M} does not exist in {timezone} (clocks change)")
    return result


def _unprocessable(message: str) -> HTTPException:
    return HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, message)


def _conflict(message: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, message)


def _check_publishable(fields: dict[str, Any]) -> None:
    if not fields["venue"] and not fields["online_url"]:
        raise _unprocessable("Add a venue or an online link before publishing")
    if fields["starts_at"] <= utcnow():
        raise _unprocessable("A published event must start in the future")


async def _check_category(tenant: Tenant, category_id: PydanticObjectId | None) -> None:
    if category_id is not None:
        await tenant.get(EventCategory, category_id)


async def create_event(tenant: Tenant, fields: dict[str, Any]) -> Event:
    await _check_category(tenant, fields["category_id"])
    event = Event(org_id=tenant.org_id, created_by=tenant.user.oid, **fields)
    await event.insert()
    await tenant.audit("event.create", event.oid)
    return event


async def update_event(
    tenant: Tenant, event_id: PydanticObjectId, version: int, fields: dict[str, Any]
) -> Event:
    event = await tenant.get(Event, event_id)
    if event.status not in (EventStatus.DRAFT, EventStatus.PUBLISHED):
        raise _conflict(f"A {event.status} event cannot be edited")
    await _check_category(tenant, fields["category_id"])
    if event.status is EventStatus.PUBLISHED:
        _check_publishable(fields)
    changes = dict(fields)
    if (event.starts_at, event.ends_at) != (fields["starts_at"], fields["ends_at"]):
        changes["schedule_version"] = event.schedule_version + 1
    return await _write(tenant, event, version, changes, "event.update")


async def publish_event(tenant: Tenant, event_id: PydanticObjectId, version: int) -> Event:
    event = await tenant.get(Event, event_id)
    if event.status is not EventStatus.DRAFT:
        raise _conflict(f"A {event.status} event cannot be published")
    _check_publishable(event.model_dump())
    changes = {"status": EventStatus.PUBLISHED, "published_at": utcnow()}
    return await _write(tenant, event, version, changes, "event.publish")


async def cancel_event(tenant: Tenant, event_id: PydanticObjectId, version: int) -> Event:
    event = await tenant.get(Event, event_id)
    if event.status is not EventStatus.PUBLISHED:
        raise _conflict(f"A {event.status} event cannot be cancelled")
    if event.ends_at <= utcnow():
        raise _conflict("This event has already ended")
    changes = {"status": EventStatus.CANCELLED, "cancelled_at": utcnow()}
    return await _write(tenant, event, version, changes, "event.cancel")


async def delete_event(tenant: Tenant, event_id: PydanticObjectId) -> None:
    await tenant.get(Event, event_id)
    result = await tenant.find(Event, {"_id": event_id, "status": EventStatus.DRAFT}).delete()
    if result is None or result.deleted_count == 0:
        raise _conflict("Only drafts can be deleted. Cancel a published event instead.")
    await tenant.audit("event.delete", event_id)


async def _write(
    tenant: Tenant, event: Event, version: int, changes: dict[str, Any], action: str
) -> Event:
    """Save only if nobody has changed the event since the caller read it.

    The checks made on `event` must hold for the version being replaced, so the
    caller's version has to match the one that was checked.
    """
    updated = None
    if event.version == version:
        updated = await Event.find_and_update(
            {"_id": event.oid, "org_id": tenant.org_id, "version": version},
            {"$set": {**changes, "updated_at": utcnow()}, "$inc": {"version": 1}},
        )
    if updated is None:
        raise _conflict("Someone else changed this event. Reload it and try again.")
    await tenant.audit(action, event.oid)
    return updated


async def complete_ended_events() -> int:
    """Run by the worker across all organizations."""
    now = utcnow()
    result = await Event.get_pymongo_collection().update_many(
        {"status": EventStatus.PUBLISHED.value, "ends_at": {"$lte": now}},
        {
            "$set": {"status": EventStatus.COMPLETED.value, "updated_at": now},
            "$inc": {"version": 1},
        },
    )
    return result.modified_count
