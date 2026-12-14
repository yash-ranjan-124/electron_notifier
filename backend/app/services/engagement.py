"""Records what people do with messages: clicks, opt-outs and bounces."""

import re
from datetime import timedelta
from typing import Literal

from beanie import PydanticObjectId

from app.channels.email_reports import EmailReport
from app.models.base import utcnow
from app.models.notification import (
    Channel,
    Delivery,
    DeliveryStatus,
    EngagementEvent,
    EngagementType,
    Preferences,
    Topic,
)
from app.models.user import User

# Mail security products open links to check them, usually within moments of delivery.
HUMAN_DELAY = timedelta(seconds=5)
SCANNER = re.compile(
    r"bot|crawl|spider|scan|preview|headless|proofpoint|mimecast|barracuda|curl|wget|python|java/",
    re.IGNORECASE,
)


def looks_automated(delivery: Delivery, user_agent: str) -> bool:
    if delivery.channel is Channel.PUSH:
        return False  # only a person can click one
    too_fast = delivery.finished_at is None or utcnow() - delivery.finished_at < HUMAN_DELAY
    return too_fast or not user_agent or SCANNER.search(user_agent) is not None


async def record_click(
    org_id: PydanticObjectId,
    user_id: PydanticObjectId,
    event_id: PydanticObjectId,
    notification_id: PydanticObjectId,
    channel: Channel | Literal["in_app"],
    *,
    suspected_bot: bool = False,
) -> None:
    """Keeps the first click per message and channel, so repeating one cannot fill the database."""
    key = {
        "type": EngagementType.CLICK.value,
        "notification_id": notification_id,
        "channel": str(channel),
        "suspected_bot": suspected_bot,
    }
    fields = {"org_id": org_id, "user_id": user_id, "event_id": event_id, "created_at": utcnow()}
    await EngagementEvent.get_pymongo_collection().update_one(
        key, {"$setOnInsert": fields}, upsert=True
    )


async def record_delivery_click(delivery: Delivery, user_agent: str) -> None:
    await record_click(
        delivery.org_id,
        delivery.user_id,
        delivery.event_id,
        delivery.notification_id,
        delivery.channel,
        suspected_bot=looks_automated(delivery, user_agent),
    )


async def _switch_email_off(
    org_id: PydanticObjectId, user_id: PydanticObjectId, topics: list[Topic]
) -> bool:
    """Returns False if it was off already."""
    result = await Preferences.get_pymongo_collection().update_one(
        {"user_id": user_id},
        {
            "$addToSet": {"email_off": {"$each": [topic.value for topic in topics]}},
            "$setOnInsert": {"org_id": org_id, "created_at": utcnow()},
        },
        upsert=True,
    )
    return bool(result.modified_count or result.upserted_id)


async def unsubscribe(delivery: Delivery, topic: Topic | None) -> None:
    """Stop emails about one topic, or all of them, and note which message led to it."""
    topics = [topic] if topic else list(Topic)
    if await _switch_email_off(delivery.org_id, delivery.user_id, topics):
        await EngagementEvent(
            org_id=delivery.org_id,
            type=EngagementType.UNSUBSCRIBE,
            user_id=delivery.user_id,
            event_id=delivery.event_id,
            notification_id=delivery.notification_id,
            channel=Channel.EMAIL,
            topic=topic,
        ).insert()


async def apply_report(report: EmailReport) -> None:
    """Safe to repeat: providers send reports again when unsure that we got them."""
    address = report.address.strip().lower()
    delivery = await Delivery.get(report.delivery_id) if report.delivery_id else None
    if delivery is not None and not report.complaint:
        await Delivery.find_one({"_id": delivery.oid}).update(
            {
                "$set": {
                    "status": DeliveryStatus.FAILED,
                    "detail": f"Bounced: {report.reason}"[:500],
                }
            }
        )
    if report.bad_address:
        # The address is wrong in every organization that uses it.
        await User.find({"email": address}).update({"$set": {"bounced_email": address}})
    if report.complaint:
        if delivery is not None:
            await unsubscribe(delivery, None)
            return
        for user in await User.find({"email": address}).to_list():
            await _switch_email_off(user.org_id, user.oid, list(Topic))
