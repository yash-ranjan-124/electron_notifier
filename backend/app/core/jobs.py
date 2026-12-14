"""Durable background jobs stored in MongoDB.

A worker claims a job by taking a lease and renews it while working. If the
worker dies, the lease runs out and another worker takes the job. A job can
therefore run more than once, so handlers must be safe to repeat.
"""

import asyncio
import contextlib
import logging
import secrets
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from beanie import PydanticObjectId
from pymongo import ASCENDING, ReturnDocument, UpdateOne
from pymongo.asynchronous.client_session import AsyncClientSession

from app.core.resources import Resources
from app.models.base import utcnow
from app.models.job import Job, JobStatus

logger = logging.getLogger(__name__)

LEASE = timedelta(seconds=60)
IDLE_SECONDS = 1.0
MAX_BACKOFF = timedelta(hours=1)
NO_LEASE = {"lease_token": "", "lease_until": ""}

Handler = Callable[[Resources, Job], Awaitable[None]]


class PermanentJobError(Exception):
    """Retrying cannot help."""


async def enqueue(
    org_id: PydanticObjectId,
    type: str,
    payload: dict[str, Any] | None = None,
    *,
    run_at: datetime | None = None,
    dedupe_key: str | None = None,
    release_key: bool = False,
    max_attempts: int = 5,
    session: AsyncClientSession | None = None,
) -> bool:
    """Add a job. Returns False if one with the same dedupe_key exists."""
    job = Job(
        org_id=org_id,
        type=type,
        payload=payload or {},
        run_at=run_at or utcnow(),
        dedupe_key=dedupe_key,
        release_key=release_key,
        max_attempts=max_attempts,
    )
    if dedupe_key is None:
        await job.insert(session=session)
        return True
    # An upsert, because a duplicate key error would abort the caller's transaction.
    fields = job.model_dump(exclude={"id", "dedupe_key"}) | {"status": job.status.value}
    result = await Job.get_pymongo_collection().update_one(
        {"dedupe_key": dedupe_key}, {"$setOnInsert": fields}, upsert=True, session=session
    )
    return result.upserted_id is not None


@dataclass(frozen=True)
class NewJob:
    type: str
    payload: dict[str, Any]
    dedupe_key: str
    run_at: datetime | None = None


async def enqueue_many(
    org_id: PydanticObjectId,
    jobs: Iterable[NewJob],
    session: AsyncClientSession | None = None,
) -> None:
    """Add several jobs, leaving out those whose dedupe_key exists."""
    writes = []
    for new in jobs:
        job = Job(org_id=org_id, type=new.type, payload=new.payload, run_at=new.run_at or utcnow())
        fields = job.model_dump(exclude={"id", "dedupe_key"}) | {"status": job.status.value}
        writes.append(
            UpdateOne({"dedupe_key": new.dedupe_key}, {"$setOnInsert": fields}, upsert=True)
        )
    if writes:
        await Job.get_pymongo_collection().bulk_write(writes, ordered=False, session=session)


async def claim() -> Job | None:
    now = utcnow()
    raw = await Job.get_pymongo_collection().find_one_and_update(
        {
            "$or": [
                {"status": JobStatus.PENDING.value, "run_at": {"$lte": now}},
                {"status": JobStatus.RUNNING.value, "lease_until": {"$lte": now}},
            ]
        },
        {
            "$set": {
                "status": JobStatus.RUNNING.value,
                "lease_token": secrets.token_hex(8),
                "lease_until": now + LEASE,
            },
            "$inc": {"attempts": 1},
        },
        sort=[("run_at", ASCENDING)],
        return_document=ReturnDocument.AFTER,
    )
    return Job.model_validate(raw) if raw else None


async def _update_claimed(job: Job, update: dict[str, Any]) -> bool:
    """Write only while this worker still holds the lease."""
    result = await Job.get_pymongo_collection().update_one(
        {"_id": job.id, "lease_token": job.lease_token}, update
    )
    return result.matched_count == 1


async def _finish(job: Job, status: JobStatus, error: str | None = None) -> None:
    unset = NO_LEASE | ({"dedupe_key": ""} if job.release_key else {})
    fields = {"status": status.value, "last_error": error, "finished_at": utcnow()}
    await _update_claimed(job, {"$set": fields, "$unset": unset})


async def _retry(job: Job, error: str) -> None:
    delay = min(timedelta(seconds=30) * 2 ** (job.attempts - 1), MAX_BACKOFF)
    fields = {
        "status": JobStatus.PENDING.value,
        "run_at": utcnow() + delay,
        "last_error": error,
    }
    await _update_claimed(job, {"$set": fields, "$unset": NO_LEASE})


async def _keep_lease(job: Job, work: asyncio.Task[None]) -> None:
    """Renew the lease, and stop the work if another worker has taken over."""
    while True:
        await asyncio.sleep(LEASE.total_seconds() / 3)
        try:
            held = await _update_claimed(job, {"$set": {"lease_until": utcnow() + LEASE}})
        except Exception:
            logger.exception("Could not renew the lease of job %s", job.id)
            continue
        if not held:
            logger.warning("Job %s was taken over by another worker", job.id)
            work.cancel()
            return


async def run(resources: Resources, job: Job, handlers: dict[str, Handler]) -> None:
    if job.attempts > job.max_attempts:
        await _finish(job, JobStatus.FAILED, "The worker stopped during every attempt")
        return
    handler = handlers.get(job.type)
    if handler is None:
        await _finish(job, JobStatus.FAILED, f"Unknown job type {job.type}")
        return

    async def work() -> None:
        await handler(resources, job)

    task = asyncio.create_task(work())
    lease = asyncio.create_task(_keep_lease(job, task))
    try:
        await asyncio.wait([task])
    except asyncio.CancelledError:  # this worker is shutting down
        task.cancel()
        raise
    finally:
        lease.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await lease

    if task.cancelled():
        return
    error = task.exception()
    if error is None:
        await _finish(job, JobStatus.DONE)
    elif isinstance(error, PermanentJobError) or job.attempts >= job.max_attempts:
        logger.error("Job %s (%s) failed: %s", job.id, job.type, error)
        await _finish(job, JobStatus.FAILED, str(error))
    else:
        logger.warning("Job %s (%s) will be retried: %s", job.id, job.type, error)
        await _retry(job, str(error))


async def run_next(resources: Resources, handlers: dict[str, Handler]) -> bool:
    """Run one due job. Returns False if there was none."""
    job = await claim()
    if job is None:
        return False
    await run(resources, job, handlers)
    return True


async def run_forever(resources: Resources, handlers: dict[str, Handler]) -> None:
    while True:
        try:
            worked = await run_next(resources, handlers)
        except Exception:
            logger.exception("Could not process a job")
            worked = False
        if not worked:
            await asyncio.sleep(IDLE_SECONDS)
