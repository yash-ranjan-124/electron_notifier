from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any
from zoneinfo import ZoneInfo

from beanie import PydanticObjectId
from fastapi import HTTPException, status
from pymongo import AsyncMongoClient, ReturnDocument
from pymongo.asynchronous.client_session import AsyncClientSession

from app.core.jobs import NewJob, enqueue_many
from app.core.tenancy import Tenant
from app.models.base import utcnow
from app.models.event import Event, EventCategory, EventStatus
from app.services.notifications import cancel_jobs, publish_jobs, update_jobs

Mongo = AsyncMongoClient[dict[str, Any]]
# Interested people are told when one of these changes.
ANNOUNCED_FIELDS = ("starts_at", "ends_at", "timezone", "venue", "online_url")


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
    if fields["audience"]["mode"] != "everyone" and not fields["tags"]:
        raise _unprocessable("Add a tag, or choose to notify everyone")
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
    mongo: Mongo,
    tenant: Tenant,
    event_id: PydanticObjectId,
    version: int,
    fields: dict[str, Any],
) -> Event:
    event = await tenant.get(Event, event_id)
    if event.status not in (EventStatus.DRAFT, EventStatus.PUBLISHED):
        raise _conflict(f"A {event.status} event cannot be edited")
    await _check_category(tenant, fields["category_id"])
    changes = dict(fields)
    if event.status is EventStatus.PUBLISHED:
        _check_publishable(fields)
        if any(getattr(event, name) != fields[name] for name in ANNOUNCED_FIELDS):
            changes["change_version"] = version + 1
    if (event.starts_at, event.ends_at) != (fields["starts_at"], fields["ends_at"]):
        changes["schedule_version"] = event.schedule_version + 1
    return await _write(mongo, tenant, event, version, changes, "event.update", update_jobs)


async def publish_event(
    mongo: Mongo, tenant: Tenant, event_id: PydanticObjectId, version: int
) -> Event:
    event = await tenant.get(Event, event_id)
    if event.status is not EventStatus.DRAFT:
        raise _conflict(f"A {event.status} event cannot be published")
    _check_publishable(event.model_dump())
    changes = {"status": EventStatus.PUBLISHED.value, "published_at": utcnow()}
    return await _write(mongo, tenant, event, version, changes, "event.publish", publish_jobs)


async def cancel_event(
    mongo: Mongo, tenant: Tenant, event_id: PydanticObjectId, version: int
) -> Event:
    event = await tenant.get(Event, event_id)
    if event.status is not EventStatus.PUBLISHED:
        raise _conflict(f"A {event.status} event cannot be cancelled")
    if event.ends_at <= utcnow():
        raise _conflict("This event has already ended")
    changes = {"status": EventStatus.CANCELLED.value, "cancelled_at": utcnow()}
    return await _write(mongo, tenant, event, version, changes, "event.cancel", cancel_jobs)


async def delete_event(tenant: Tenant, event_id: PydanticObjectId) -> None:
    await tenant.get(Event, event_id)
    result = await tenant.find(Event, {"_id": event_id, "status": EventStatus.DRAFT}).delete()
    if result is None or result.deleted_count == 0:
        raise _conflict("Only drafts can be deleted. Cancel a published event instead.")
    await tenant.audit("event.delete", event_id)


async def _write(
    mongo: Mongo,
    tenant: Tenant,
    event: Event,
    version: int,
    changes: dict[str, Any],
    action: str,
    jobs: Callable[[Event], list[NewJob]],
) -> Event:
    """Save only if nobody has changed the event since the caller read it.

    The checks made on `event` must hold for the version being replaced, so the
    caller's version has to match the one that was checked. The jobs are stored in the
    same transaction, so a saved change always sends its messages.
    """

    async def save(session: AsyncClientSession) -> Event | None:
        raw = await Event.get_pymongo_collection().find_one_and_update(
            {"_id": event.oid, "org_id": tenant.org_id, "version": version},
            {"$set": {**changes, "updated_at": utcnow()}, "$inc": {"version": 1}},
            return_document=ReturnDocument.AFTER,
            session=session,
        )
        if raw is None:
            return None
        saved: Event = Event.model_validate(raw)
        await enqueue_many(tenant.org_id, jobs(saved), session)
        await tenant.audit(action, event.oid, session)
        return saved

    updated: Event | None = None
    if event.version == version:
        async with mongo.start_session() as session:
            updated = await session.with_transaction(save)
    if updated is None:
        raise _conflict("Someone else changed this event. Reload it and try again.")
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
