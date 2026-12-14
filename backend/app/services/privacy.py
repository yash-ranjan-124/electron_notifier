"""Export and deletion of personal data, and how long history is kept."""

import logging
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from beanie import PydanticObjectId
from pydantic import BaseModel

from app.models import DOCUMENT_MODELS
from app.models.audit import AuditLog
from app.models.base import TenantDocument, utcnow
from app.models.event import Attendance, Event, EventResponse, Response
from app.models.job import Job
from app.models.notification import (
    Delivery,
    EngagementEvent,
    Notification,
    Preferences,
    PushSubscription,
)
from app.models.organization import Organization
from app.models.tag import Tag
from app.models.user import EmailToken, Role, Session, User
from app.models.workday import SyncRun

logger = logging.getLogger(__name__)

BATCH_SIZE = 500
# Never exported: secrets, and fields that mean nothing outside the database.
HIDDEN = {"password_hash", "credentials", "token_hash", "p256dh", "auth", "dedupe_key"}
# Hold one person's data, under user_id.
PERSONAL: tuple[type[TenantDocument], ...] = (
    EventResponse,
    Attendance,
    Notification,
    Delivery,
    Preferences,
    PushSubscription,
    EngagementEvent,
)
# Deleted by age along with the event they belong to.
HISTORY: tuple[type[TenantDocument], ...] = (
    EventResponse,
    Attendance,
    Notification,
    Delivery,
    EngagementEvent,
)


def _plain(document: BaseModel) -> dict[str, Any]:
    return document.model_dump(mode="json", exclude=HIDDEN | {"revision_id"})


async def export_person(user: User) -> dict[str, Any]:
    """Everything we hold about one person, in readable form."""
    own = {"user_id": user.oid, "org_id": user.org_id}
    data: dict[str, Any] = {"exported_at": utcnow().isoformat(), "profile": _plain(user)}

    tag_ids = [*user.workday_tags, *user.self_tags]
    tags = await Tag.find({"_id": {"$in": tag_ids}, "org_id": user.org_id}).to_list()
    data["tag_names"] = {str(tag.oid): tag.name for tag in tags}

    events: set[PydanticObjectId] = set()
    for model in PERSONAL:
        documents = await model.find(own).to_list()
        data[model.Settings.name] = [_plain(document) for document in documents]
        events |= {d.event_id for d in documents if hasattr(d, "event_id")}
    found = await Event.find({"_id": {"$in": list(events)}, "org_id": user.org_id}).to_list()
    data["event_titles"] = {str(event.oid): event.title for event in found}

    sessions = await Session.find(own).to_list()
    data["sign_ins"] = [
        {"since": s.created_at.isoformat(), "until": s.expires_at.isoformat()} for s in sessions
    ]
    actions = await AuditLog.find({"actor_id": user.oid, "org_id": user.org_id}).to_list()
    data["actions_as_administrator"] = [_plain(entry) for entry in actions]
    return data


async def erase_person(user: User) -> None:
    """Delete a person and what they did. Safe to repeat if interrupted.

    Audit entries keep the bare ID, which no longer leads to anyone.
    """
    own = {"user_id": user.oid, "org_id": user.org_id}
    # Free their places at events that have not happened yet.
    going = await EventResponse.find({**own, "response": Response.GOING}).to_list()
    for response in going:
        await Event.find_one({"_id": response.event_id, "ends_at": {"$gt": utcnow()}}).update(
            {"$inc": {"going_count": -1}}
        )
        await response.delete()
    everything: tuple[type[TenantDocument], ...] = (*PERSONAL, Session, EmailToken)
    for model in everything:
        await model.find(own).delete()
    await User.find_one({"_id": user.oid, "org_id": user.org_id}).delete()


def may_erase(user: User) -> str | None:
    """Why this person cannot be deleted yet, if they cannot."""
    if user.role is Role.PLATFORM_ADMIN:
        return "Platform admins cannot be deleted here"
    if user.active:
        return "Deactivate the person first"
    if user.external_id is not None and user.disabled_by_admin:
        return (
            "Workday would add them again. Remove them there, or wait for them to leave, "
            "then sync and delete"
        )
    return None


async def apply_retention(now: datetime) -> None:
    """Forget who did what at events that ended longer ago than the organization keeps."""
    async for org in Organization.find_all():
        cutoff = now - timedelta(days=round(org.retention_months * 365.25 / 12))
        old = Event.get_pymongo_collection().find(
            {"org_id": org.oid, "ends_at": {"$lt": cutoff}}, {"_id": 1}
        )
        ids = [raw["_id"] async for raw in old]
        for start in range(0, len(ids), BATCH_SIZE):
            chunk = {"org_id": org.oid, "event_id": {"$in": ids[start : start + BATCH_SIZE]}}
            for model in HISTORY:
                await model.find(chunk).delete()
        logs: tuple[type[TenantDocument], ...] = (AuditLog, SyncRun)
        for log in logs:
            await log.find({"org_id": org.oid, "created_at": {"$lt": cutoff}}).delete()


async def export_organization(org: Organization, directory: Path) -> dict[str, int]:
    """One JSON Lines file per collection. Sessions, links and queued jobs are left out."""
    directory.mkdir(parents=True, exist_ok=True)  # noqa: ASYNC240 - a command, not a request
    counts = {}
    own = {"org_id": org.oid}
    for model in DOCUMENT_MODELS:
        if not issubclass(model, TenantDocument) or model in (Session, EmailToken, Job):
            continue
        name = model.Settings.name
        counts[name] = 0
        with (directory / f"{name}.jsonl").open("w", encoding="utf-8") as out:
            async for document in model.find(own):
                out.write(document.model_dump_json(exclude=HIDDEN | {"revision_id"}) + "\n")
                counts[name] += 1
    (directory / "organization.json").write_text(org.model_dump_json(), encoding="utf-8")
    return counts


async def delete_organization(org: Organization) -> None:
    """Delete the organization and everything that belongs to it."""
    if await User.find_one({"org_id": org.oid, "role": Role.PLATFORM_ADMIN}):
        raise ValueError("This organization holds a platform admin and cannot be deleted")
    # People first, so nobody can sign in and add data while the rest is removed.
    models = sorted(
        (m for m in DOCUMENT_MODELS if issubclass(m, TenantDocument)),
        key=lambda m: m not in (User, Session, EmailToken),
    )
    for model in models:
        await model.find({"org_id": org.oid}).delete()
    await org.delete()
