from datetime import datetime
from enum import StrEnum
from typing import Literal
from zoneinfo import ZoneInfo

from beanie import PydanticObjectId
from pydantic import BaseModel, Field
from pymongo import ASCENDING, IndexModel

from app.models.base import TenantDocument, utcnow


class EventStatus(StrEnum):
    DRAFT = "draft"
    PUBLISHED = "published"
    COMPLETED = "completed"
    CANCELLED = "cancelled"


class EventCategory(TenantDocument):
    name: str
    name_key: str  # case-folded, for uniqueness

    class Settings:
        name = "event_categories"
        indexes = [IndexModel([("org_id", ASCENDING), ("name_key", ASCENDING)], unique=True)]


class Audience(BaseModel):
    """Who is told about an event. Everyone in the organization can still find it."""

    # matching: shares a tag with the event
    # recommended: also people with related skills, or who liked similar events
    mode: Literal["matching", "recommended", "everyone"] = "matching"
    departments: list[str] = []  # empty means all
    locations: list[str] = []


class Event(TenantDocument):
    title: str
    description: str = ""
    category_id: PydanticObjectId | None = None
    tags: list[str] = []
    venue: str | None = None
    online_url: str | None = None
    starts_at: datetime  # UTC
    ends_at: datetime  # UTC
    timezone: str
    capacity: int | None = None
    audience: Audience = Field(default_factory=Audience)
    reminder_minutes: list[int] = []
    notify_at_start: bool = False

    status: EventStatus = EventStatus.DRAFT
    version: int = 1  # increases on every write; rejects stale edits
    schedule_version: int = 1  # increases when the time changes; makes old reminders no-ops
    change_version: int = 0  # the version that last changed the time or place
    going_count: int = 0
    check_in_code: str | None = None  # made when a manager first asks for it
    created_by: PydanticObjectId
    updated_at: datetime = Field(default_factory=utcnow)
    published_at: datetime | None = None
    cancelled_at: datetime | None = None

    @property
    def starts_at_local(self) -> datetime:
        return self.starts_at.astimezone(ZoneInfo(self.timezone)).replace(tzinfo=None)

    @property
    def ends_at_local(self) -> datetime:
        return self.ends_at.astimezone(ZoneInfo(self.timezone)).replace(tzinfo=None)

    class Settings:
        name = "events"
        indexes = [
            IndexModel([("org_id", ASCENDING), ("status", ASCENDING), ("starts_at", ASCENDING)]),
            IndexModel([("org_id", ASCENDING), ("starts_at", ASCENDING)]),
            IndexModel([("org_id", ASCENDING), ("category_id", ASCENDING)]),
            IndexModel([("status", ASCENDING), ("ends_at", ASCENDING)]),
        ]


class Response(StrEnum):
    INTERESTED = "interested"
    GOING = "going"
    DECLINED = "declined"


class EventResponse(TenantDocument):
    event_id: PydanticObjectId
    user_id: PydanticObjectId
    response: Response

    class Settings:
        name = "event_responses"
        indexes = [
            IndexModel([("event_id", ASCENDING), ("user_id", ASCENDING)], unique=True),
            IndexModel([("user_id", ASCENDING)]),
        ]


class CheckInMethod(StrEnum):
    CODE = "code"  # typed, or scanned as a QR code
    ONLINE = "online"  # opened the online link
    MANUAL = "manual"
    IMPORT = "import"


class Attendance(TenantDocument):
    """Someone who was there, whether or not they had responded. created_at is when they came."""

    event_id: PydanticObjectId
    user_id: PydanticObjectId
    method: CheckInMethod

    class Settings:
        name = "attendance"
        indexes = [
            IndexModel([("event_id", ASCENDING), ("user_id", ASCENDING)], unique=True),
            IndexModel([("user_id", ASCENDING)]),
        ]
