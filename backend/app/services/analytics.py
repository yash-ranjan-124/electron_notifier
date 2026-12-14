"""Figures about events: who was told, opened a message, showed interest and came.

Everything is counted from the same sets of people per event, so the parts of the
dashboard add up. Someone told about three events counts three times.
"""

import asyncio
import csv
import io
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field, fields
from datetime import UTC, date, datetime, time, timedelta
from typing import Any, Literal
from zoneinfo import ZoneInfo

from beanie import PydanticObjectId

from app.core.tenancy import Tenant
from app.models.base import TenantDocument, utcnow
from app.models.event import Attendance, Event, EventCategory, EventResponse, EventStatus, Response
from app.models.notification import (
    Channel,
    Delivery,
    DeliveryStatus,
    EngagementEvent,
    EngagementType,
    MessageType,
    Notification,
    Topic,
)
from app.models.tag import Tag, tag_key
from app.models.user import User

# Figures about fewer people than this would say what single people did.
MIN_GROUP = 5
MAX_DAYS_BY_WEEK = 92
MAX_TAGS = 10

type ChannelName = Channel | Literal["in_app"]
type PeriodName = Literal["week", "month"]


def too_few(people: int) -> bool:
    return 0 < people < MIN_GROUP


@dataclass
class Figures:
    told: int = 0  # got the announcement
    clicked: int = 0  # of those told, opened a message
    interested: int = 0  # of those told, answered Going or Interested
    told_attended: int = 0  # of those told, came
    going: int = 0  # told or not
    going_held: int = 0  # answered Going to an event that has started
    kept: int = 0  # of going_held, came
    attended: int = 0  # told or not
    walk_ins: int = 0  # came without having answered Going
    unsubscribed: int = 0  # switched emails off from a message about the event

    def add(self, other: "Figures") -> None:
        for item in fields(self):
            setattr(self, item.name, getattr(self, item.name) + getattr(other, item.name))


@dataclass
class Group:
    """Figures is None when the group is too small to show."""

    people: int
    figures: Figures | None


@dataclass
class EventRow(Group):
    event: Event
    category: str | None


@dataclass
class DepartmentRow(Group):
    name: str | None


@dataclass
class TagRow(Group):
    name: str
    events: int


@dataclass
class Period(Group):
    start: date
    events: int


@dataclass
class ChannelRow:
    channel: ChannelName
    delivered: int
    clicked: int


@dataclass
class Report:
    total: Group
    events: list[EventRow]
    departments: list[DepartmentRow]
    tags: list[TagRow]
    period: PeriodName
    trend: list[Period]
    channels: list[ChannelRow] = field(default_factory=list)
    unsubscribed_topics: dict[str, int] = field(default_factory=dict)


@dataclass(frozen=True)
class Slice:
    """The days are in the organization's time zone, both included."""

    start: date
    end: date
    category_id: PydanticObjectId | None = None
    department: str | None = None


def _group(people: int, figures: Figures) -> Group:
    return Group(people, None if too_few(people) else figures)


# --- Reading ---


async def _events(tenant: Tenant, chosen: Slice, zone: ZoneInfo) -> list[Event]:
    def midnight(day: date) -> datetime:
        return datetime.combine(day, time(), zone).astimezone(UTC)

    query: dict[str, Any] = {
        "status": {"$in": [EventStatus.PUBLISHED, EventStatus.COMPLETED]},
        "starts_at": {
            "$gte": midnight(chosen.start),
            "$lt": midnight(chosen.end + timedelta(days=1)),
        },
    }
    if chosen.category_id:
        query["category_id"] = chosen.category_id
    return await tenant.find(Event, query).sort("-starts_at", "-_id").to_list()


type People = set[PydanticObjectId]
type Counts[K] = dict[K, tuple[int, Figures]]  # number of people, and their figures


async def _people(
    model: type[TenantDocument], match: dict[str, Any], by: str | None = None
) -> dict[tuple[PydanticObjectId, Any], People]:
    """Who has such a record, by event and one more field."""
    group = {
        "_id": {"event": "$event_id", "by": f"${by}" if by else None},
        "users": {"$push": "$user_id"},
    }
    # Whole sets are much faster than having the database pair up every person and event.
    cursor = await model.get_pymongo_collection().aggregate(
        [{"$match": match}, {"$group": group}], allowDiskUse=True
    )
    return {(row["_id"]["event"], row["_id"].get("by")): set(row["users"]) async for row in cursor}


@dataclass
class Tally:
    events: Counts[PydanticObjectId]
    departments: Counts[str | None]
    channels: list[ChannelRow]
    unsubscribed_topics: dict[str, int]


async def _tally(tenant: Tenant, events: list[Event], department: str | None) -> Tally:
    found = {"event_id": {"$in": [event.oid for event in events]}}
    click = {"type": EngagementType.CLICK, "suspected_bot": False}
    told, sent, clicks, stops, answers, present = await asyncio.gather(
        _people(Notification, {**found, "type": MessageType.ANNOUNCEMENT}),
        _people(Delivery, {**found, "status": DeliveryStatus.SENT}, "channel"),
        _people(EngagementEvent, {**found, **click}, "channel"),
        _people(EngagementEvent, {**found, "type": EngagementType.UNSUBSCRIBE}, "topic"),
        _people(EventResponse, found, "response"),
        _people(Attendance, found),
    )
    users = User.get_pymongo_collection().find({"org_id": tenant.org_id}, {"department": 1})
    departments = {user["_id"]: user.get("department") async for user in users}
    chosen = {user for user, name in departments.items() if name == department}

    def pick(source: dict[tuple[PydanticObjectId, Any], People], key: Any, by: Any) -> People:
        people = source.get((key, by), set())
        return people if department is None else people & chosen

    result = Tally({}, {}, [], {})
    order: list[ChannelName] = [Channel.EMAIL, Channel.PUSH, "in_app"]
    rows = {name: ChannelRow(name, 0, 0) for name in order}
    topics: dict[str | None, People] = {}
    by_department: dict[str | None, Figures] = {}
    members: dict[str | None, People] = {}
    now = utcnow()
    for event in events:
        key = event.oid
        informed, came = pick(told, key, None), pick(present, key, None)
        opened: People = set()
        for channel, row in rows.items():
            clicked = pick(clicks, key, channel)
            opened |= clicked
            # In-app always arrives.
            reached = informed if channel == "in_app" else pick(sent, key, channel)
            row.delivered += len(reached)
            row.clicked += len(reached & clicked)
        stopped: People = set()
        for topic in (*Topic, None):
            people = pick(stops, key, topic)
            stopped |= people
            topics.setdefault(topic, set()).update(people)
        going = pick(answers, key, Response.GOING)
        interested = going | pick(answers, key, Response.INTERESTED)
        going_held = going if event.starts_at <= now else set()
        groups = {
            "told": informed,
            "clicked": informed & opened,
            "interested": informed & interested,
            "told_attended": informed & came,
            "going": going,
            "going_held": going_held,
            "kept": going_held & came,
            "attended": came,
            "walk_ins": came - going,
            "unsubscribed": stopped,
        }
        involved = informed | opened | interested | came | stopped
        figures = Figures(**{name: len(people) for name, people in groups.items()})
        result.events[key] = len(involved), figures
        for user in involved:
            members.setdefault(departments.get(user), set()).add(user)
        for name, people in groups.items():
            for place, count in Counter(departments.get(user) for user in people).items():
                total = by_department.setdefault(place, Figures())
                setattr(total, name, getattr(total, name) + count)
        await asyncio.sleep(0)  # let other requests in
    result.departments = {
        place: (len(people), by_department.get(place, Figures()))
        for place, people in members.items()
    }
    result.channels = list(rows.values())
    result.unsubscribed_topics = {
        topic or "all": len(people) for topic, people in topics.items() if people
    }
    return result


# --- Grouping ---


def _departments(counts: Counts[str | None]) -> list[DepartmentRow]:
    rows = sorted(counts.items(), key=lambda item: (-item[1][0], item[0] or ""))
    hidden = {name for name, (people, _) in rows if too_few(people)}
    # The total is shown, so subtracting the visible rows must not give a small group away.
    if too_few(sum(counts[name][0] for name in hidden)):
        visible = [name for name, _ in rows if name not in hidden]
        hidden.update(visible[-1:])
    return [
        DepartmentRow(people, None if name in hidden else figures, name)
        for name, (people, figures) in rows
    ]


def _combine(rows: Iterable[EventRow], counts: Counts[PydanticObjectId]) -> Group:
    """Events can share people, so only the largest event says how many there are at least."""
    total, most = Figures(), 0
    for row in rows:
        people, figures = counts.get(row.event.oid, (0, Figures()))
        total.add(figures)
        most = max(most, people)
    return _group(most, total)


async def _tags(
    tenant: Tenant, rows: list[EventRow], counts: Counts[PydanticObjectId]
) -> list[TagRow]:
    """The tags that drew the most interest. Aliases count as the tag they stand for."""
    names = {key: tag.name for tag in await tenant.find(Tag).to_list() for key in tag.keys}
    by_tag: dict[str, list[EventRow]] = {}
    for row in rows:
        for name in {names.get(tag_key(tag), tag) for tag in row.event.tags}:
            by_tag.setdefault(name, []).append(row)
    found = []
    for name, tagged in by_tag.items():
        group = _combine(tagged, counts)
        if group.figures and group.figures.told:
            found.append((group.figures, TagRow(group.people, group.figures, name, len(tagged))))
    found.sort(key=lambda item: (-item[0].interested, item[1].name.casefold()))
    return [row for _, row in found[:MAX_TAGS]]


def _period_start(day: date, period: PeriodName) -> date:
    return day - timedelta(days=day.weekday()) if period == "week" else day.replace(day=1)


def _trend(
    chosen: Slice,
    zone: ZoneInfo,
    period: PeriodName,
    rows: list[EventRow],
    counts: Counts[PydanticObjectId],
) -> list[Period]:
    days = (chosen.end - chosen.start).days + 1
    starts = {_period_start(chosen.start + timedelta(days=n), period) for n in range(days)}
    grouped: dict[date, list[EventRow]] = {start: [] for start in sorted(starts)}
    for row in rows:
        grouped[_period_start(row.event.starts_at.astimezone(zone).date(), period)].append(row)
    found = []
    for start, members in grouped.items():
        group = _combine(members, counts)
        found.append(Period(group.people, group.figures, start, len(members)))
    return found


async def build_report(tenant: Tenant, chosen: Slice, timezone: str) -> Report:
    zone = ZoneInfo(timezone)
    events = await _events(tenant, chosen, zone)
    tally = await _tally(tenant, events, chosen.department)

    categories = {item.oid: item.name for item in await tenant.find(EventCategory).to_list()}
    rows = []
    for event in events:
        group = _group(*tally.events.get(event.oid, (0, Figures())))
        category = categories.get(event.category_id) if event.category_id else None
        rows.append(EventRow(group.people, group.figures, event, category))

    total = Figures()
    for _, figures in tally.events.values():
        total.add(figures)
    days = (chosen.end - chosen.start).days + 1
    period: PeriodName = "week" if days <= MAX_DAYS_BY_WEEK else "month"
    report = Report(
        total=_group(sum(people for people, _ in tally.departments.values()), total),
        events=rows,
        departments=_departments(tally.departments),
        tags=await _tags(tenant, rows, tally.events),
        period=period,
        trend=_trend(chosen, zone, period, rows, tally.events),
    )
    if report.total.figures:
        report.channels = tally.channels
        report.unsubscribed_topics = tally.unsubscribed_topics
    return report


# --- Export ---

COLUMNS = [
    *("Event", "Starts", "Time zone", "Category", "Status"),
    *("Told", "Opened a message", "Click rate %", "Interested or going", "Interest rate %"),
    *("Going", "Attended", "Attended of going", "Attendance rate %"),
    *("Came without answering Going", "Unsubscribed"),
]


def _percent(part: int, whole: int) -> str:
    return f"{100 * part / whole:.1f}" if whole else ""


def _safe(text: str) -> str:
    """Spreadsheets run text that starts like a formula."""
    return f"'{text}" if text.startswith(("=", "+", "-", "@", "\t", "\r")) else text


def to_csv(report: Report) -> str:
    """One row per event."""
    out = io.StringIO(newline="")
    writer = csv.writer(out)
    writer.writerow(COLUMNS)
    for row in report.events:
        event, figures = row.event, row.figures
        about = [
            _safe(event.title),
            event.starts_at_local.isoformat(" ", "minutes"),
            event.timezone,
            _safe(row.category or ""),
            event.status.value,
        ]
        if figures is None:
            writer.writerow([*about, f"Hidden: fewer than {MIN_GROUP} people"])
            continue
        writer.writerow(
            [
                *about,
                figures.told,
                figures.clicked,
                _percent(figures.clicked, figures.told),
                figures.interested,
                _percent(figures.interested, figures.told),
                figures.going,
                figures.attended,
                figures.kept,
                _percent(figures.kept, figures.going_held),
                figures.walk_ins,
                figures.unsubscribed,
            ]
        )
    return out.getvalue()
