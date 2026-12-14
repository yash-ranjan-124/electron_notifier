"""Field types shared by request bodies."""

from typing import Annotated
from zoneinfo import available_timezones

from pydantic import AfterValidator, Field, StringConstraints

MAX_REMINDER_MINUTES = 60 * 24 * 60
TIMEZONES = frozenset(available_timezones())


def _timezone(value: str) -> str:
    if value not in TIMEZONES:
        raise ValueError("Unknown time zone")
    return value


def _reminders(values: list[int]) -> list[int]:
    return sorted(set(values), reverse=True)


Timezone = Annotated[str, AfterValidator(_timezone)]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Slug = Annotated[str, StringConstraints(pattern=r"^[a-z0-9](?:[a-z0-9-]{0,48}[a-z0-9])?$")]
Password = Annotated[str, StringConstraints(min_length=12, max_length=128)]
ReminderMinutes = Annotated[
    list[Annotated[int, Field(ge=5, le=MAX_REMINDER_MINUTES)]],
    Field(max_length=5),
    AfterValidator(_reminders),
]
