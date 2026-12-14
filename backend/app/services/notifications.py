"""Sends messages about events.

A change to an event queues fan-out jobs in the same transaction. A fan-out job finds the
people, stores one notification each, and queues one delivery job per channel. Both kinds
check that the message still holds, because the event can change while a job waits.

A message is identified by its type and `occurrence`:
    announcement, cancelled  ""                              once per event
    reminder                 "<schedule_version>:<minutes>"  once per reminder and schedule
    starting                 "<schedule_version>"
    changed                  "<change_version>"              only the latest change
"""

from collections.abc import AsyncIterator
from datetime import UTC, datetime, time, timedelta
from email.utils import parseaddr
from zoneinfo import ZoneInfo

from beanie import PydanticObjectId
from pymongo import UpdateOne

from app.channels.base import DeliveryRefusedError, SubscriptionGoneError
from app.core.jobs import NewJob, PermanentJobError, enqueue_many
from app.core.resources import Resources
from app.core.security import LinkPurpose, create_link_token
from app.models.base import utcnow
from app.models.event import Event, EventResponse, EventStatus, Response
from app.models.job import Job
from app.models.notification import (
    TOPICS,
    Channel,
    Delivery,
    DeliveryStatus,
    MessageType,
    Notification,
    Preferences,
    PushSubscription,
)
from app.models.organization import Organization
from app.models.user import User
from app.recommender.scoring import announcement_batches
from app.services.audience import (
    Matcher,
    Recipient,
    load_preferences,
    matching_people,
    responders,
)
from app.services.messages import Message, email_html, email_text, write_message

FANOUT_JOB = "notify.fanout"
DELIVER_JOB = "notify.deliver"

# Several edits in a row become one message.
CHANGE_DELAY = timedelta(minutes=1)
STARTING_WINDOW = timedelta(hours=1)
CAP_PERIOD = timedelta(days=7)
MAX_PUSH_AGE = timedelta(days=3)

INTERESTED = frozenset({Response.INTERESTED, Response.GOING})
GOING = frozenset({Response.GOING})


# --- Planning: called while an event is being saved ---


def _fanout(
    event: Event, type: MessageType, occurrence: str = "", run_at: datetime | None = None
) -> NewJob:
    return NewJob(
        type=FANOUT_JOB,
        payload={"event_id": str(event.oid), "type": type.value, "occurrence": occurrence},
        dedupe_key=f"notify:{event.oid}:{type}:{occurrence}",
        run_at=run_at,
    )


def scheduled_jobs(event: Event) -> list[NewJob]:
    """Reminders that are still ahead. Storing them leaves already queued ones alone."""
    now = utcnow()
    jobs = []
    for minutes in event.reminder_minutes:
        run_at = event.starts_at - timedelta(minutes=minutes)
        if run_at > now:
            occurrence = f"{event.schedule_version}:{minutes}"
            jobs.append(_fanout(event, MessageType.REMINDER, occurrence, run_at))
    if event.notify_at_start and event.starts_at > now:
        occurrence = str(event.schedule_version)
        jobs.append(_fanout(event, MessageType.STARTING, occurrence, event.starts_at))
    return jobs


def publish_jobs(event: Event) -> list[NewJob]:
    return [_fanout(event, MessageType.ANNOUNCEMENT), *scheduled_jobs(event)]


def update_jobs(event: Event) -> list[NewJob]:
    if event.status is not EventStatus.PUBLISHED:
        return []
    jobs = scheduled_jobs(event)
    if event.change_version == event.version:
        run_at = utcnow() + CHANGE_DELAY
        jobs.append(_fanout(event, MessageType.CHANGED, str(event.change_version), run_at))
    return jobs


def cancel_jobs(event: Event) -> list[NewJob]:
    return [_fanout(event, MessageType.CANCELLED)]


# --- Rules ---


def is_current(event: Event, type: MessageType, occurrence: str, now: datetime) -> bool:
    """Whether this message is still true and worth sending."""
    if type is MessageType.CANCELLED:
        return event.status is EventStatus.CANCELLED
    if event.status is not EventStatus.PUBLISHED:
        return False
    match type:
        case MessageType.ANNOUNCEMENT:
            return now < event.starts_at
        case MessageType.CHANGED:
            return occurrence == str(event.change_version) and now < event.ends_at
        case MessageType.STARTING:
            return (
                event.notify_at_start
                and occurrence == str(event.schedule_version)
                and now < min(event.ends_at, event.starts_at + STARTING_WINDOW)
            )
        case MessageType.REMINDER:
            version, minutes = (int(part) for part in occurrence.split(":"))
            # After an outage only the newest reminder that is due goes out.
            later_due = any(
                other < minutes and event.starts_at - timedelta(minutes=other) <= now
                for other in event.reminder_minutes
            )
            return (
                version == event.schedule_version
                and minutes in event.reminder_minutes
                and now < event.starts_at
                and not later_due
            )


def wanted_responses(type: MessageType) -> frozenset[Response] | None:
    """Who a message is for, by response. None means the event's whole audience."""
    if type is MessageType.ANNOUNCEMENT:
        return None
    return GOING if type is MessageType.STARTING else INTERESTED


def is_on(preferences: Preferences, channel: Channel, type: MessageType) -> bool:
    off = preferences.email_off if channel is Channel.EMAIL else preferences.push_off
    return TOPICS[type] not in off


def quiet_until(preferences: Preferences, zone: str, now: datetime) -> datetime | None:
    """When the person's quiet hours end, or None outside them."""
    if preferences.quiet_start is None or preferences.quiet_end is None:
        return None
    start = time.fromisoformat(preferences.quiet_start)
    end = time.fromisoformat(preferences.quiet_end)
    local = now.astimezone(ZoneInfo(zone))
    clock = local.time()
    overnight = start > end
    inside = (clock >= start or clock < end) if overnight else start <= clock < end
    if not inside:
        return None
    day = local.date() + timedelta(days=1 if clock >= end else 0)
    ends = datetime.combine(day, end, tzinfo=ZoneInfo(zone)).astimezone(UTC)
    if ends <= now:  # that clock time happens twice when the clocks go back; take the second
        ends = datetime.combine(day, end.replace(fold=1), tzinfo=ZoneInfo(zone)).astimezone(UTC)
    return ends


def send_time(preferences: Preferences, zone: str, event: Event, now: datetime) -> datetime:
    """Wait for quiet hours to end, unless the event would have started by then."""
    later = quiet_until(preferences, zone, now)
    return later if later is not None and later < event.starts_at else now


# --- Fan-out ---


async def handle_fanout(resources: Resources, job: Job) -> None:
    event = await Event.get(PydanticObjectId(job.payload["event_id"]))
    type, occurrence = MessageType(job.payload["type"]), job.payload["occurrence"]
    if event is None or not is_current(event, type, occurrence, utcnow()):
        return
    org = await Organization.get(event.org_id)
    if org is None:
        raise PermanentJobError("The organization no longer exists")
    async for batch in _people(resources, event, type):
        await _notify(org, event, type, occurrence, batch)
        await resources.live.changed([person.user.oid for person in batch])


async def _people(
    resources: Resources, event: Event, type: MessageType
) -> AsyncIterator[list[Recipient]]:
    responses = wanted_responses(type)
    if responses is None and event.audience.mode == "recommended":
        batches = announcement_batches(resources.ai, event)
    elif responses is None:
        matcher = await Matcher.load(event.org_id, event.tags, event.audience)
        batches = matching_people(event.org_id, matcher)
    else:
        batches = responders(event.oid, responses)
    async for batch in batches:
        yield batch


async def _notify(
    org: Organization,
    event: Event,
    type: MessageType,
    occurrence: str,
    people: list[Recipient],
) -> None:
    """Safe to repeat: everything has a unique key, and existing records stay as they are."""
    ids = await _store_notifications(event, type, occurrence, people)
    user_ids = list(ids)
    subscriptions = PushSubscription.get_pymongo_collection()
    with_push = set(await subscriptions.distinct("user_id", {"user_id": {"$in": user_ids}}))
    over_cap = set()
    if type is MessageType.ANNOUNCEMENT:
        over_cap = await _over_weekly_cap(org, event, user_ids)

    now = utcnow()
    deliveries: list[UpdateOne] = []
    jobs: list[NewJob] = []
    for person in people:
        user, preferences = person.user, person.preferences
        if user.oid in over_cap:
            continue
        channels = [channel for channel in Channel if is_on(preferences, channel, type)]
        if user.oid not in with_push and Channel.PUSH in channels:
            channels.remove(Channel.PUSH)
        if user.bounced_email == user.email and Channel.EMAIL in channels:
            channels.remove(Channel.EMAIL)
        run_at = send_time(preferences, user.timezone or org.timezone, event, now)
        for channel in channels:
            delivery = Delivery(
                org_id=event.org_id,
                notification_id=ids[user.oid],
                event_id=event.oid,
                user_id=user.oid,
                channel=channel,
            )
            key = {"notification_id": delivery.notification_id, "channel": channel.value}
            fields = delivery.model_dump(exclude={"id", *key})
            fields["status"] = delivery.status.value
            deliveries.append(UpdateOne(key, {"$setOnInsert": fields}, upsert=True))
            jobs.append(
                NewJob(
                    type=DELIVER_JOB,
                    payload={
                        "notification_id": str(delivery.notification_id),
                        "channel": channel.value,
                    },
                    dedupe_key=f"deliver:{delivery.notification_id}:{channel}",
                    run_at=run_at,
                )
            )
    if deliveries:
        await Delivery.get_pymongo_collection().bulk_write(deliveries, ordered=False)
        await enqueue_many(event.org_id, jobs)


async def _store_notifications(
    event: Event, type: MessageType, occurrence: str, people: list[Recipient]
) -> dict[PydanticObjectId, PydanticObjectId]:
    """Returns each person's notification id."""
    writes = []
    keys = []
    for person in people:
        notification = Notification(
            org_id=event.org_id,
            user_id=person.user.oid,
            event_id=event.oid,
            type=type,
            occurrence=occurrence,
            tags=person.tags,
            basis=person.basis,
            dedupe_key=f"{event.oid}:{type}:{occurrence}:{person.user.oid}",
        )
        fields = notification.model_dump(exclude={"id", "dedupe_key"}) | {
            "type": type.value,
            "basis": person.basis.value,
        }
        key = {"dedupe_key": notification.dedupe_key}
        writes.append(UpdateOne(key, {"$setOnInsert": fields}, upsert=True))
        keys.append(notification.dedupe_key)
    await Notification.get_pymongo_collection().bulk_write(writes, ordered=False)
    stored = await Notification.find({"dedupe_key": {"$in": keys}}).to_list()
    return {notification.user_id: notification.oid for notification in stored}


async def _over_weekly_cap(
    org: Organization, event: Event, user_ids: list[PydanticObjectId]
) -> set[PydanticObjectId]:
    cursor = await Notification.get_pymongo_collection().aggregate(
        [
            {
                "$match": {
                    "user_id": {"$in": user_ids},
                    "created_at": {"$gt": utcnow() - CAP_PERIOD},
                    "type": MessageType.ANNOUNCEMENT.value,
                    "event_id": {"$ne": event.oid},
                }
            },
            {"$group": {"_id": "$user_id", "count": {"$sum": 1}}},
        ]
    )
    counts = {row["_id"]: row["count"] async for row in cursor}
    return {i for i in user_ids if counts.get(i, 0) >= org.weekly_announcements}


# --- Delivery ---


async def _finish(delivery: Delivery, status: DeliveryStatus, detail: str | None = None) -> None:
    fields = {"status": status, "detail": detail, "finished_at": utcnow()}
    await Delivery.find_one({"_id": delivery.oid}).update({"$set": fields})


async def handle_deliver(resources: Resources, job: Job) -> None:
    """Send one message on one channel.

    If the worker dies between sending and recording it, the message is sent again.
    That is rare, and better than losing it.
    """
    notification_id = PydanticObjectId(job.payload["notification_id"])
    channel = Channel(job.payload["channel"])
    delivery = await Delivery.find_one({"notification_id": notification_id, "channel": channel})
    if delivery is None or delivery.status is not DeliveryStatus.PENDING:
        return
    notification = await Notification.get(notification_id)
    event = await Event.get(delivery.event_id)
    user = await User.get(delivery.user_id)
    org = await Organization.get(delivery.org_id)
    if notification is None or event is None or user is None or org is None:
        await _finish(delivery, DeliveryStatus.SKIPPED, "No longer exists")
        return
    if reason := await _reason_to_skip(notification, event, user, channel):
        await _finish(delivery, DeliveryStatus.SKIPPED, reason)
        return

    message = write_message(
        notification.type, event, notification.tags, org.name, notification.basis
    )
    sent = True
    try:
        if channel is Channel.EMAIL:
            await _send_email(resources, delivery, notification, user, message)
        else:
            sent = await _send_push(resources, delivery, notification, event, message)
    except DeliveryRefusedError as exc:
        if exc.bad_address:
            await User.find_one({"_id": user.oid}).update({"$set": {"bounced_email": user.email}})
        await _finish(delivery, DeliveryStatus.FAILED, str(exc))
        raise PermanentJobError(str(exc)) from exc
    except Exception as exc:
        if job.attempts >= job.max_attempts:
            await _finish(delivery, DeliveryStatus.FAILED, f"{type(exc).__name__}: {exc}")
        raise
    if sent:
        await _finish(delivery, DeliveryStatus.SENT)
    else:
        await _finish(delivery, DeliveryStatus.SKIPPED, "No browser is subscribed any more")


async def _reason_to_skip(
    notification: Notification, event: Event, user: User, channel: Channel
) -> str | None:
    if not user.active:
        return "The person is no longer active"
    if not is_current(event, notification.type, notification.occurrence, utcnow()):
        return "The message is out of date"
    preferences = (await load_preferences([user]))[user.oid]
    if not is_on(preferences, channel, notification.type):
        return "Switched off by the person"
    responses = wanted_responses(notification.type)
    if responses is not None:
        answer = await EventResponse.find_one({"event_id": event.oid, "user_id": user.oid})
        if answer is None or answer.response not in responses:
            return "The person is no longer interested"
    return None


def _click_path(resources: Resources, delivery: Delivery) -> str:
    token = create_link_token(resources.settings, LinkPurpose.CLICK, delivery.oid)
    return f"/api/v1/t/{token}"


async def _send_email(
    resources: Resources,
    delivery: Delivery,
    notification: Notification,
    user: User,
    message: Message,
) -> None:
    settings = resources.settings
    base = settings.app_url.rstrip("/")
    topic = TOPICS[notification.type]
    token = create_link_token(settings, LinkPurpose.UNSUBSCRIBE, delivery.oid)
    event_url = f"{base}{_click_path(resources, delivery)}"
    domain = parseaddr(settings.email_from)[1].rpartition("@")[2]
    stop_url = f"{base}/unsubscribe#{token}"
    await resources.mailer.send(
        user.email,
        message.title,
        email_text(message, event_url, stop_url, topic),
        email_html(message, event_url, stop_url, topic),
        {
            # Bounce reports quote it, see channels.email_reports.
            "Message-ID": f"<{delivery.oid}@{domain}>",
            # One-click unsubscribe in the mail program, RFC 8058.
            "List-Unsubscribe": f"<{base}/api/v1/unsubscribe/{token}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
        },
    )


async def _send_push(
    resources: Resources,
    delivery: Delivery,
    notification: Notification,
    event: Event,
    message: Message,
) -> bool:
    """Send to each of the person's browsers. Returns False if none is left.

    Once one browser has the message, a problem with another is not retried:
    that would show it twice on the first.
    """
    payload = {
        "title": message.title[:200],
        "body": message.body[:500],
        "url": f"/events/{event.oid}",
        "track": _click_path(resources, delivery),
        "tag": str(notification.oid),
    }
    started = notification.type is MessageType.STARTING
    age = min((event.ends_at if started else event.starts_at) - utcnow(), MAX_PUSH_AGE)
    ttl = max(60, int(age.total_seconds()))
    sent, problem = False, None
    for browser in await PushSubscription.find({"user_id": notification.user_id}).to_list():
        try:
            await resources.pusher.send(
                browser.endpoint, browser.p256dh, browser.auth, payload, ttl
            )
            sent = True
        except SubscriptionGoneError:
            await browser.delete()
        except Exception as exc:
            problem = exc
    if not sent and problem is not None:
        raise problem
    return sent
