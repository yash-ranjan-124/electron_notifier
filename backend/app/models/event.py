from datetime import datetime
from enum import StrEnum
from zoneinfo import ZoneInfo

from beanie import PydanticObjectId
from pydantic import Field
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
    reminder_minutes: list[int] = []
    notify_at_start: bool = False

    status: EventStatus = EventStatus.DRAFT
    version: int = 1  # increases on every write; rejects stale edits
    schedule_version: int = 1  # increases when the time changes; makes old reminders no-ops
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
