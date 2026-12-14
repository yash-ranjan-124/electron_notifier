from typing import Any

from beanie import PydanticObjectId
from fastapi import HTTPException, status
from pymongo import AsyncMongoClient, ReturnDocument
from pymongo.asynchronous.client_session import AsyncClientSession

from app.core.tenancy import Tenant
from app.models.base import utcnow
from app.models.event import Event, EventResponse, EventStatus, Response


async def visible_event(tenant: Tenant, event_id: PydanticObjectId) -> Event:
    """Employees cannot see drafts, not even that they exist."""
    event = await tenant.get(Event, event_id)
    if event.status is EventStatus.DRAFT:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Event not found")
    return event


async def respond(
    mongo: AsyncMongoClient[dict[str, Any]],
    tenant: Tenant,
    event_id: PydanticObjectId,
    response: Response | None,
) -> None:
    """Record or withdraw the signed-in person's answer, keeping within the capacity."""
    event = await visible_event(tenant, event_id)
    if event.status is not EventStatus.PUBLISHED or event.ends_at <= utcnow():
        raise HTTPException(status.HTTP_409_CONFLICT, "This event no longer takes responses")
    key = {"event_id": event_id, "user_id": tenant.user.oid}

    async def save(session: AsyncClientSession) -> None:
        answers = EventResponse.get_pymongo_collection()
        if response is None:
            previous = await answers.find_one_and_delete(key, session=session)
        else:
            previous = await answers.find_one_and_update(
                key,
                {
                    "$set": {"response": response.value},
                    "$setOnInsert": {"org_id": tenant.org_id, "created_at": utcnow()},
                },
                upsert=True,
                return_document=ReturnDocument.BEFORE,
                session=session,
            )
        was_going = previous is not None and previous["response"] == Response.GOING.value
        change = (response is Response.GOING) - was_going
        if change == 0:
            return
        # One step, so two people cannot both take the last place.
        query: dict[str, Any] = {"_id": event_id, "org_id": tenant.org_id}
        if change > 0:
            has_room = {"$lt": ["$going_count", "$capacity"]}
            query["$or"] = [{"capacity": None}, {"$expr": has_room}]
        result = await Event.get_pymongo_collection().update_one(
            query, {"$inc": {"going_count": change}}, session=session
        )
        if result.matched_count == 0:
            raise HTTPException(status.HTTP_409_CONFLICT, "This event is full")

    async with mongo.start_session() as session:
        await session.with_transaction(save)
