"""Emails an organization's administrators when syncing or delivery goes wrong."""

import logging
from datetime import datetime, timedelta

from beanie import PydanticObjectId

from app.core.resources import Resources
from app.models.job import Job, JobStatus
from app.models.notification import Delivery, DeliveryStatus
from app.models.user import ADMINS, User
from app.models.workday import SyncRun, SyncStatus

logger = logging.getLogger(__name__)

HEARTBEAT_KEY = "worker:heartbeat"  # the worker writes the time here on every tick

WINDOW = timedelta(days=1)
# A few bad addresses are normal. This many in a day points at something broken.
FAILED_DELIVERIES = 10


async def _problems(now: datetime) -> list[tuple[PydanticObjectId, str, str]]:
    """(organization, kind, what happened) for the last day."""
    since = now - WINDOW
    found = []

    latest = await SyncRun.get_pymongo_collection().aggregate(
        [
            {"$sort": {"org_id": 1, "created_at": -1}},
            {"$group": {"_id": "$org_id", "run": {"$first": "$$ROOT"}}},
        ]
    )
    async for row in latest:
        run = row["run"]
        bad = run["status"] in (SyncStatus.FAILED, SyncStatus.NEEDS_REVIEW)
        if bad and run["created_at"] >= since:
            message = run.get("message") or "No details"
            found.append((row["_id"], "sync", f"The last Workday sync needs attention: {message}"))

    deliveries = await Delivery.get_pymongo_collection().aggregate(
        [
            {"$match": {"status": DeliveryStatus.FAILED, "finished_at": {"$gte": since}}},
            {"$group": {"_id": "$org_id", "count": {"$sum": 1}}},
        ]
    )
    async for row in deliveries:
        if row["count"] >= FAILED_DELIVERIES:
            text = f"{row['count']} messages could not be delivered in the last day."
            found.append((row["_id"], "delivery", text))

    # A failed announcement job means a whole event was not sent out.
    jobs = await Job.get_pymongo_collection().aggregate(
        [
            {
                "$match": {
                    "status": JobStatus.FAILED,
                    "finished_at": {"$gte": since},
                    "type": "notify.fanout",
                }
            },
            {"$group": {"_id": "$org_id", "count": {"$sum": 1}}},
        ]
    )
    async for row in jobs:
        text = f"{row['count']} announcements or reminders could not be processed."
        found.append((row["_id"], "fanout", text))
    return found


async def send_alerts(resources: Resources, now: datetime) -> None:
    """Each kind of problem is reported to an organization at most once a day."""
    link = resources.settings.app_url.rstrip("/") + "/admin/events"
    for org_id, kind, text in await _problems(now):
        key = f"alert:{org_id}:{kind}"
        if not await resources.redis.set(key, "1", nx=True, ex=int(WINDOW.total_seconds())):
            continue
        logger.warning("Alert for organization %s: %s", org_id, text)
        query = {"org_id": org_id, "active": True, "role": {"$in": list(ADMINS)}}
        try:
            for admin in await User.find(query).to_list():
                body = f"Hello {admin.name},\n\n{text}\n\nSign in to check: {link}\n"
                await resources.mailer.send(admin.email, "Event Notifier needs attention", body)
        except Exception:
            logger.exception("Could not send an alert")
            await resources.redis.delete(key)  # try again on the next tick
