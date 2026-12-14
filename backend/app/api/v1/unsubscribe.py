"""Unsubscribe links in emails. They work without signing in."""

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel

from app.api.deps import ResourcesDep
from app.core.resources import Resources
from app.core.security import LinkPurpose, read_link_token
from app.models.notification import TOPICS, Delivery, Notification, Topic
from app.models.organization import Organization
from app.services.engagement import unsubscribe as stop_emails

router = APIRouter(prefix="/unsubscribe", tags=["unsubscribe"])


class UnsubscribeInfo(BaseModel):
    organization: str
    topic: Topic


async def _find(resources: Resources, token: str) -> tuple[Delivery, Topic]:
    delivery_id = read_link_token(resources.settings, LinkPurpose.UNSUBSCRIBE, token)
    delivery = await Delivery.get(delivery_id) if delivery_id else None
    notification = await Notification.get(delivery.notification_id) if delivery else None
    if delivery is None or notification is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This link is not valid")
    return delivery, TOPICS[notification.type]


@router.get("/{token}")
async def read(token: str, resources: ResourcesDep) -> UnsubscribeInfo:
    """Changes nothing, because mail scanners open links."""
    delivery, topic = await _find(resources, token)
    org = await Organization.get(delivery.org_id)
    return UnsubscribeInfo(organization=org.name if org else "", topic=topic)


@router.post("/{token}", status_code=status.HTTP_204_NO_CONTENT)
async def unsubscribe(token: str, resources: ResourcesDep, all_topics: bool = False) -> None:
    """Also called by mail programs (RFC 8058), which send a form body that is ignored."""
    delivery, topic = await _find(resources, token)
    await stop_emails(delivery, None if all_topics else topic)
