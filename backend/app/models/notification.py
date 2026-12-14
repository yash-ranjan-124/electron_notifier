from datetime import datetime
from enum import StrEnum
from typing import Literal

from beanie import PydanticObjectId
from pymongo import ASCENDING, DESCENDING, IndexModel

from app.models.base import TenantDocument


class MessageType(StrEnum):
    ANNOUNCEMENT = "announcement"
    REMINDER = "reminder"
    STARTING = "starting"
    CHANGED = "changed"
    CANCELLED = "cancelled"


class Topic(StrEnum):
    """What people switch on and off. Several message types can share one."""

    ANNOUNCEMENTS = "announcements"
    REMINDERS = "reminders"
    UPDATES = "updates"


TOPICS = {
    MessageType.ANNOUNCEMENT: Topic.ANNOUNCEMENTS,
    MessageType.REMINDER: Topic.REMINDERS,
    MessageType.STARTING: Topic.REMINDERS,
    MessageType.CHANGED: Topic.UPDATES,
    MessageType.CANCELLED: Topic.UPDATES,
}


class Channel(StrEnum):
    """Besides in-app: the notification itself is always kept and shown there."""

    EMAIL = "email"
    PUSH = "push"


class Basis(StrEnum):
    """Why an event was chosen for a person."""

    TAGS = "tags"  # they share tags, or it went to everyone
    RELATED = "related"  # their tags are close to the event's subject
    HISTORY = "history"  # they liked similar events
    EXPLORE = "explore"  # nearly suits them; keeps people from only hearing more of the same


class Notification(TenantDocument):
    """One message to one person. Its text is made from the event when it is read or sent."""

    user_id: PydanticObjectId
    event_id: PydanticObjectId
    type: MessageType
    occurrence: str  # tells apart messages of the same type; see services.notifications
    tags: list[str] = []  # the person's tags that led to it
    basis: Basis = Basis.TAGS
    read_at: datetime | None = None
    dedupe_key: str

    class Settings:
        name = "notifications"
        indexes = [
            IndexModel([("dedupe_key", ASCENDING)], unique=True),
            IndexModel([("user_id", ASCENDING), ("created_at", DESCENDING)]),
            # user_id lets analytics read the index alone
            IndexModel([("event_id", ASCENDING), ("type", ASCENDING), ("user_id", ASCENDING)]),
        ]


class DeliveryStatus(StrEnum):
    PENDING = "pending"
    SENT = "sent"
    SKIPPED = "skipped"
    FAILED = "failed"


class Delivery(TenantDocument):
    notification_id: PydanticObjectId
    event_id: PydanticObjectId
    user_id: PydanticObjectId
    channel: Channel
    status: DeliveryStatus = DeliveryStatus.PENDING
    detail: str | None = None  # why it was skipped or failed
    finished_at: datetime | None = None

    class Settings:
        name = "deliveries"
        indexes = [
            IndexModel([("notification_id", ASCENDING), ("channel", ASCENDING)], unique=True),
            IndexModel(
                [
                    ("event_id", ASCENDING),
                    ("status", ASCENDING),
                    ("channel", ASCENDING),
                    ("user_id", ASCENDING),
                ]
            ),
            IndexModel([("status", ASCENDING), ("finished_at", ASCENDING)]),  # for alerts
        ]


class Preferences(TenantDocument):
    """Stores only what someone switched off, so new topics start switched on."""

    user_id: PydanticObjectId
    email_off: list[Topic] = []
    push_off: list[Topic] = []
    muted_tags: list[PydanticObjectId] = []
    quiet_start: str | None = None  # "HH:MM" in the person's time zone
    quiet_end: str | None = None

    class Settings:
        name = "preferences"
        indexes = [IndexModel([("user_id", ASCENDING)], unique=True)]


class PushSubscription(TenantDocument):
    """One browser that agreed to receive push messages."""

    user_id: PydanticObjectId
    endpoint: str
    p256dh: str
    auth: str

    class Settings:
        name = "push_subscriptions"
        indexes = [
            IndexModel([("endpoint", ASCENDING)], unique=True),
            IndexModel([("user_id", ASCENDING)]),
        ]


class EngagementType(StrEnum):
    CLICK = "click"
    UNSUBSCRIBE = "unsubscribe"


class EngagementEvent(TenantDocument):
    type: EngagementType
    user_id: PydanticObjectId
    event_id: PydanticObjectId
    notification_id: PydanticObjectId
    channel: Channel | Literal["in_app"]
    topic: Topic | None = None  # for unsubscribe; None means every topic
    suspected_bot: bool = False  # for click; left out of figures

    class Settings:
        name = "engagement_events"
        indexes = [
            IndexModel([("notification_id", ASCENDING)]),
            IndexModel([("event_id", ASCENDING), ("type", ASCENDING)]),
        ]
