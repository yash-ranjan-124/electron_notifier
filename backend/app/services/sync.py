"""Copies workers from Workday into an organization's users."""

from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from beanie import PydanticObjectId
from pymongo import InsertOne, UpdateOne
from pymongo.errors import BulkWriteError

from app.connectors.base import ConnectorError, HRConnector, RowProblem, WorkerRecord
from app.connectors.workday_raas import WorkdayConfig, WorkdayRaasConnector
from app.core.crypto import DecryptionError, decrypt
from app.core.jobs import PermanentJobError, enqueue
from app.core.resources import Resources
from app.models.base import utcnow
from app.models.job import Job, JobStatus
from app.models.tag import TagKind
from app.models.user import Role, Session, User
from app.models.workday import (
    SyncCounts,
    SyncKind,
    SyncProblem,
    SyncRun,
    SyncStatus,
    WorkdayConnection,
)
from app.services.tags import TagIndex

JOB_TYPE = "workday.sync"
BATCH_SIZE = 500
MAX_PROBLEMS = 100
DUPLICATE_KEY = 11000
# A full sync that would remove this share of people looks like a broken report.
MAX_REMOVED_SHARE = 0.2
SYNC_EVERY = timedelta(days=1)
FULL_SYNC_EVERY = timedelta(days=7)
# Read a little further back, in case Workday's clock or a late correction differs.
OVERLAP = timedelta(days=1)


def build_connector(resources: Resources, connection: WorkdayConnection) -> HRConnector:
    try:
        secrets = decrypt(resources.settings, connection.org_id, connection.credentials)
    except DecryptionError as exc:
        raise ConnectorError(f"{exc}. Enter the credentials again.") from exc
    config = WorkdayConfig(
        token_url=connection.token_url,
        report_url=connection.report_url,
        client_id=connection.client_id,
        client_secret=secrets["client_secret"],
        refresh_token=secrets["refresh_token"],
    )
    return WorkdayRaasConnector(resources.http, resources.settings, config)


def _job_key(org_id: PydanticObjectId) -> str:
    return f"{JOB_TYPE}:{org_id}"


async def sync_is_active(org_id: PydanticObjectId) -> bool:
    """Whether a sync is queued or running."""
    return await Job.find({"dedupe_key": _job_key(org_id)}).count() > 0


async def request_sync(
    org_id: PydanticObjectId, kind: SyncKind, *, confirm_removals: bool = False
) -> bool:
    """Queue a sync. An organization has at most one queued or running."""
    payload = {"kind": kind.value, "confirm_removals": confirm_removals}
    key = _job_key(org_id)
    if await enqueue(org_id, JOB_TYPE, payload, dedupe_key=key, release_key=True, max_attempts=3):
        return True
    # One that is only waiting to be retried can start now instead.
    result = await Job.get_pymongo_collection().update_one(
        {"dedupe_key": key, "status": JobStatus.PENDING.value},
        {"$set": {"run_at": utcnow(), "payload": payload, "attempts": 0}},
    )
    return result.matched_count == 1


async def schedule_due_syncs() -> None:
    """Run by the worker. Daily if the report supports it, otherwise weekly."""
    now = utcnow()
    while connection := await WorkdayConnection.find_one(
        {"scheduled": True, "next_sync_at": {"$lte": now}}
    ):
        # Moving next_sync_at first means a failing organization waits a day, not a minute.
        taken = await WorkdayConnection.find_and_update(
            {"_id": connection.oid, "next_sync_at": connection.next_sync_at},
            {"$set": {"next_sync_at": now + SYNC_EVERY}},
        )
        if taken is None:
            continue
        last_full = connection.last_full_sync_at
        # The hour keeps a weekly sync from slipping a day when one started late.
        if last_full is None or now - last_full >= FULL_SYNC_EVERY - timedelta(hours=1):
            await request_sync(connection.org_id, SyncKind.FULL)
        elif connection.incremental:
            await request_sync(connection.org_id, SyncKind.INCREMENTAL)


async def handle_sync_job(resources: Resources, job: Job) -> None:
    connection = await WorkdayConnection.find_one({"org_id": job.org_id})
    if connection is None:
        raise PermanentJobError("Workday is not connected")
    kind = SyncKind(job.payload["kind"])
    try:
        await run_sync(
            resources, connection, kind, confirm_removals=job.payload["confirm_removals"]
        )
    except ConnectorError as exc:
        if exc.retryable:
            raise
        raise PermanentJobError(str(exc)) from exc


async def run_sync(
    resources: Resources,
    connection: WorkdayConnection,
    kind: SyncKind,
    *,
    confirm_removals: bool = False,
) -> SyncRun:
    org_id = connection.org_id
    if connection.last_sync_at is None:
        kind = SyncKind.FULL
    # An organization has one sync job at a time, so an unfinished run was interrupted.
    interrupted = {
        "status": SyncStatus.FAILED,
        "message": "The sync was interrupted",
        "finished_at": utcnow(),
    }
    await SyncRun.find({"org_id": org_id, "status": SyncStatus.RUNNING}).update(
        {"$set": interrupted}
    )
    run = SyncRun(org_id=org_id, kind=kind)
    await run.insert()
    try:
        connector = build_connector(resources, connection)
        await _Sync(run, connector).execute(connection, confirm_removals)
    except Exception as exc:
        run.status = SyncStatus.FAILED
        known = isinstance(exc, ConnectorError)
        run.message = str(exc) if known else "Something went wrong on our side"
        run.finished_at = utcnow()
        await run.save()
        raise
    run.finished_at = utcnow()
    await run.save()

    done = {"last_sync_at": run.started_at}
    if kind is SyncKind.FULL:
        done["last_full_sync_at"] = run.started_at
    # Skipped if the report was changed meanwhile: that needs a new full sync.
    await WorkdayConnection.find_and_update(
        {"_id": connection.oid, "report_url": connection.report_url}, {"$set": done}
    )
    return run


@dataclass
class _Sync:
    run: SyncRun
    connector: HRConnector
    seen: set[str] = field(default_factory=set)
    unidentified_rows: bool = False

    def __post_init__(self) -> None:
        self.org_id: PydanticObjectId = self.run.org_id
        self.counts: SyncCounts = self.run.counts
        self.tags = TagIndex(self.org_id)

    async def execute(self, connection: WorkdayConnection, confirm_removals: bool) -> None:
        await self.tags.load()
        active_before = await self._active_workers()
        since = None
        if self.run.kind is SyncKind.INCREMENTAL and connection.last_sync_at is not None:
            since = connection.last_sync_at - OVERLAP

        batch: list[tuple[int, WorkerRecord]] = []
        async for row in self.connector.fetch_workers(since):
            self.counts.received += 1
            number = self.counts.received
            if isinstance(row, RowProblem):
                self._problem(number, row.external_id, row.message)
                if row.external_id is None:
                    self.unidentified_rows = True
                else:
                    self.seen.add(row.external_id)  # still in Workday, so not a leaver
            elif row.external_id in self.seen:
                self._problem(number, row.external_id, "This Worker_ID appears more than once")
            else:
                self.seen.add(row.external_id)
                batch.append((number, row))
                if len(batch) == BATCH_SIZE:
                    await self._apply(batch)
                    batch = []
        if batch:
            await self._apply(batch)

        self.run.status = SyncStatus.SUCCEEDED
        if self.run.kind is SyncKind.FULL:
            await self._remove_missing(active_before, confirm_removals)

    def _problem(self, row: int, external_id: str | None, message: str) -> None:
        self.counts.failed += 1
        if len(self.run.problems) < MAX_PROBLEMS:
            problem = SyncProblem(row=row, external_id=external_id, message=message)
            self.run.problems.append(problem)

    async def _active_workers(self) -> dict[str, PydanticObjectId]:
        cursor = User.get_pymongo_collection().find(
            {"org_id": self.org_id, "active": True, "external_id": {"$type": "string"}},
            {"external_id": 1},
        )
        return {raw["external_id"]: raw["_id"] async for raw in cursor}

    async def _apply(self, batch: list[tuple[int, WorkerRecord]]) -> None:
        ids = [record.external_id for _, record in batch]
        emails = [record.email for _, record in batch]
        matches = {"$or": [{"external_id": {"$in": ids}}, {"email": {"$in": emails}}]}
        existing = await User.find({"org_id": self.org_id, **matches}).to_list()
        by_id = {user.external_id: user for user in existing if user.external_id}
        by_email = {user.email: user for user in existing}
        claimed_emails: set[str] = set()

        writes: list[InsertOne[dict[str, Any]] | UpdateOne] = []
        sources: list[tuple[int, WorkerRecord, str]] = []
        deactivated: list[PydanticObjectId] = []
        for number, record in batch:
            user = by_id.get(record.external_id)
            holder = by_email.get(record.email)
            if user is None and holder is not None:
                # An invited admin who is also in Workday, or someone rehired under a new ID.
                if holder.external_id is None or (record.active and not holder.active):
                    user = holder
            if user is None and not record.active:
                self.counts.unchanged += 1  # already gone, and never known here
                continue
            if record.email in claimed_emails or (holder is not None and holder is not user):
                self._problem(number, record.external_id, "Another worker uses this email")
                continue

            fields = await self._fields(record)
            if user is None:
                created = User(org_id=self.org_id, role=Role.EMPLOYEE, **fields)
                document = created.model_dump(exclude={"id"}) | {"role": created.role.value}
                writes.append(InsertOne(document))
                outcome = "created"
            else:
                fields["active"] = record.active and not user.disabled_by_admin
                changes = _changes(user, fields)
                if not changes:
                    self.counts.unchanged += 1
                    continue
                writes.append(UpdateOne({"_id": user.oid}, {"$set": changes}))
                outcome = "updated"
                if changes.get("active") is False:
                    outcome = "deactivated"
                    deactivated.append(user.oid)
            claimed_emails.add(record.email)
            sources.append((number, record, outcome))
            setattr(self.counts, outcome, getattr(self.counts, outcome) + 1)

        if writes:
            try:
                await User.get_pymongo_collection().bulk_write(writes, ordered=False)
            except BulkWriteError as exc:
                for error in exc.details["writeErrors"]:
                    if error["code"] != DUPLICATE_KEY:
                        raise
                    number, record, outcome = sources[error["index"]]
                    setattr(self.counts, outcome, getattr(self.counts, outcome) - 1)
                    self._problem(number, record.external_id, "Another worker uses this email")
        await _end_sessions(deactivated)
        await self.run.save()  # lets the dashboard show progress

    async def _fields(self, record: WorkerRecord) -> dict[str, Any]:
        tags = await self.tags.resolve(TagKind.SKILL, record.skills)
        tags |= await self.tags.resolve(TagKind.INTEREST, record.interests)
        tags |= await self.tags.resolve(TagKind.GROUP, record.groups)
        return {
            "external_id": record.external_id,
            "email": record.email,
            "name": record.name,
            "department": record.department,
            "location": record.location,
            "job_title": record.job_title,
            "timezone": record.timezone,
            "locale": record.locale,
            "workday_tags": sorted(tags),
        }

    async def _remove_missing(
        self, active_before: dict[str, PydanticObjectId], confirmed: bool
    ) -> None:
        missing = [user_id for key, user_id in active_before.items() if key not in self.seen]
        if not missing:
            return
        if self.unidentified_rows:
            self._hold_back(
                f"{len(missing)} people are no longer in the report. They were kept, because "
                "some rows have no Worker_ID and could be them. Fix those rows and sync again."
            )
            return
        if len(missing) >= MAX_REMOVED_SHARE * len(active_before) and not confirmed:
            self._hold_back(
                f"{len(missing)} of {len(active_before)} people are no longer in the report. "
                "They were kept in case the report is wrong. If they left, confirm the removal."
            )
            return
        for start in range(0, len(missing), BATCH_SIZE):
            chunk = missing[start : start + BATCH_SIZE]
            await User.find({"_id": {"$in": chunk}}).update({"$set": {"active": False}})
            await _end_sessions(chunk)
        self.counts.deactivated += len(missing)

    def _hold_back(self, message: str) -> None:
        self.run.status = SyncStatus.NEEDS_REVIEW
        self.run.message = message


def _changes(user: User, fields: dict[str, Any]) -> dict[str, Any]:
    current = {name: getattr(user, name) for name in fields}
    current["workday_tags"] = sorted(user.workday_tags)
    return {name: value for name, value in fields.items() if current[name] != value}


async def _end_sessions(user_ids: list[PydanticObjectId]) -> None:
    if user_ids:
        await Session.find({"user_id": {"$in": user_ids}}).delete()
