from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import Field
from pymongo import ASCENDING, IndexModel

from app.models.base import TenantDocument, utcnow

KEEP_FINISHED_SECONDS = 30 * 24 * 60 * 60


class JobStatus(StrEnum):
    PENDING = "pending"
    RUNNING = "running"
    DONE = "done"
    FAILED = "failed"


class Job(TenantDocument):
    type: str
    payload: dict[str, Any] = {}
    status: JobStatus = JobStatus.PENDING
    run_at: datetime = Field(default_factory=utcnow)
    attempts: int = 0
    max_attempts: int = 5
    dedupe_key: str | None = None
    release_key: bool = False  # allow the same key again once this job has finished
    lease_token: str | None = None
    lease_until: datetime | None = None
    last_error: str | None = None
    finished_at: datetime | None = None

    class Settings:
        name = "jobs"
        indexes = [
            IndexModel([("status", ASCENDING), ("run_at", ASCENDING)]),
            IndexModel([("status", ASCENDING), ("lease_until", ASCENDING)]),
            IndexModel(
                [("dedupe_key", ASCENDING)],
                unique=True,
                partialFilterExpression={"dedupe_key": {"$type": "string"}},
            ),
            IndexModel([("finished_at", ASCENDING)], expireAfterSeconds=KEEP_FINISHED_SECONDS),
        ]
