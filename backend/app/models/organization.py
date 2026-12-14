from typing import Annotated

from beanie import Indexed

from app.models.base import StoredDocument

DEFAULT_REMINDERS = [7 * 24 * 60, 24 * 60]


class Organization(StoredDocument):
    name: str
    slug: Annotated[str, Indexed(unique=True)]
    timezone: str = "UTC"
    default_reminder_minutes: list[int] = DEFAULT_REMINDERS
    weekly_announcements: int = 5  # emails and pushes per person; more arrive in-app only
    retention_months: int = 24  # how long we keep who did what after an event ends

    class Settings:
        name = "organizations"
