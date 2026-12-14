"""Who was at an event: check-in by code or join link, marking by hand, and CSV import."""

import csv
import hmac
import io
import secrets
from dataclasses import dataclass, field
from datetime import datetime, timedelta

from beanie import PydanticObjectId
from fastapi import HTTPException, status
from pymongo import UpdateOne

from app.core.tenancy import Tenant
from app.models.base import utcnow
from app.models.event import Attendance, CheckInMethod, Event, EventStatus
from app.models.user import User
from app.services.auth import normalize_email

CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # without characters that look alike
CODE_LENGTH = 6
# People arrive early, and forget to check in until they leave.
MARGIN = timedelta(hours=1)
MAX_UNKNOWN = 100
EMAIL_COLUMNS = {"email", "e-mail", "email address"}
ID_COLUMNS = {"worker_id", "worker id", "employee id", "employee_id"}


def check_in_open(event: Event, now: datetime | None = None) -> bool:
    held = event.status in (EventStatus.PUBLISHED, EventStatus.COMPLETED)
    return held and event.starts_at - MARGIN <= (now or utcnow()) <= event.ends_at + MARGIN


def _conflict(message: str) -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, message)


def check_can_record(event: Event) -> None:
    """Managers can record attendance from shortly before the start, with no end."""
    if event.status not in (EventStatus.PUBLISHED, EventStatus.COMPLETED):
        raise _conflict(f"A {event.status} event has no attendance")
    if utcnow() < event.starts_at - MARGIN:
        raise _conflict("Attendance opens one hour before the event starts")


async def check_in_code(tenant: Tenant, event_id: PydanticObjectId, *, replace: bool) -> str:
    """The event's code, made on first use. Replacing it ends the old one."""
    event = await tenant.get(Event, event_id)
    if event.status not in (EventStatus.PUBLISHED, EventStatus.COMPLETED):
        raise _conflict("Publish the event first")
    code = "".join(secrets.choice(CODE_ALPHABET) for _ in range(CODE_LENGTH))
    unset = {} if replace else {"check_in_code": None}
    updated = await Event.find_and_update(
        {"_id": event_id, "org_id": tenant.org_id, **unset}, {"$set": {"check_in_code": code}}
    )
    if updated is None:  # it had one already
        updated = await tenant.get(Event, event_id)
    elif replace:
        await tenant.audit("event.check_in_code.replace", event_id)
    return updated.check_in_code or code


async def record(event: Event, users: list[User], method: CheckInMethod) -> int:
    """Returns how many were new. The first record of someone stays."""
    if not users:
        return 0
    writes = [
        UpdateOne(
            {"event_id": event.oid, "user_id": user.oid},
            {
                "$setOnInsert": {
                    "org_id": event.org_id,
                    "method": method.value,
                    "created_at": utcnow(),
                }
            },
            upsert=True,
        )
        for user in users
    ]
    result = await Attendance.get_pymongo_collection().bulk_write(writes, ordered=False)
    return result.upserted_count


async def check_in(tenant: Tenant, event: Event, code: str) -> None:
    if not check_in_open(event):
        raise _conflict("Check-in is open from one hour before the event until one hour after it")
    entered = "".join(code.split()).replace("-", "").upper()
    expected = event.check_in_code
    if expected is None or not hmac.compare_digest(entered.encode(), expected.encode()):
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "That code is not right")
    await record(event, [tenant.user], CheckInMethod.CODE)


async def join_online(tenant: Tenant, event: Event) -> None:
    """Opening the online link while the event is on counts as attending."""
    if event.online_url is None:
        raise _conflict("This event has no online link")
    if not check_in_open(event):
        raise _conflict("This event is not on right now")
    await record(event, [tenant.user], CheckInMethod.ONLINE)


@dataclass
class ImportResult:
    added: int = 0
    already: int = 0
    unknown_count: int = 0
    unknown: list[str] = field(default_factory=list)  # the first ones


def _read_people(text: str) -> tuple[str, list[str]]:
    """Returns which field the file identifies people by, and the values."""
    text = text.removeprefix("﻿")  # Excel starts its CSV files with this
    first_line = text.split("\n", 1)[0]
    delimiter = max(",;\t", key=first_line.count)
    rows = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        header = [name.strip().casefold() for name in next(rows, [])]
        for field_name, names in (("email", EMAIL_COLUMNS), ("external_id", ID_COLUMNS)):
            column = next((i for i, name in enumerate(header) if name in names), None)
            if column is None:
                continue
            values = [row[column].strip() for row in rows if len(row) > column]
            return field_name, list(dict.fromkeys(value for value in values if value))
    except csv.Error as exc:
        raise ValueError(f"The file is not valid CSV: {exc}") from exc
    raise ValueError("The first row must name a column Email or Worker_ID")


async def import_csv(tenant: Tenant, event: Event, text: str) -> ImportResult:
    try:
        field_name, values = _read_people(text)
    except ValueError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc
    by_key = {normalize_email(v) if field_name == "email" else v: v for v in values}
    users = await tenant.find(User, {field_name: {"$in": list(by_key)}}).to_list()
    found = {str(getattr(user, field_name)) for user in users}
    unknown = [value for key, value in by_key.items() if key not in found]
    added = await record(event, users, CheckInMethod.IMPORT)
    await tenant.audit("event.attendance.import", event.oid)
    return ImportResult(
        added=added,
        already=len(users) - added,
        unknown_count=len(unknown),
        unknown=unknown[:MAX_UNKNOWN],
    )
