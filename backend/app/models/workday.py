from datetime import datetime
from enum import StrEnum

from pydantic import BaseModel, Field
from pymongo import ASCENDING, DESCENDING, IndexModel

from app.models.base import TenantDocument, utcnow


class SyncKind(StrEnum):
    FULL = "full"
    INCREMENTAL = "incremental"


class SyncStatus(StrEnum):
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    NEEDS_REVIEW = "needs_review"  # people were updated, but removals were held back
    FAILED = "failed"


class WorkdayConnection(TenantDocument):
    token_url: str
    report_url: str
    client_id: str
    credentials: str = Field(repr=False)  # encrypted client secret and refresh token
    scheduled: bool = True
    incremental: bool = False  # the report has an Updated_Since prompt
    next_sync_at: datetime = Field(default_factory=utcnow)
    last_sync_at: datetime | None = None
    last_full_sync_at: datetime | None = None

    class Settings:
        name = "workday_connections"
        indexes = [
            IndexModel([("org_id", ASCENDING)], unique=True),
            IndexModel([("scheduled", ASCENDING), ("next_sync_at", ASCENDING)]),
        ]


class SyncCounts(BaseModel):
    received: int = 0
    created: int = 0
    updated: int = 0
    unchanged: int = 0
    deactivated: int = 0
    failed: int = 0


class SyncProblem(BaseModel):
    row: int
    external_id: str | None
    message: str


class SyncRun(TenantDocument):
    kind: SyncKind
    status: SyncStatus = SyncStatus.RUNNING
    counts: SyncCounts = Field(default_factory=SyncCounts)
    problems: list[SyncProblem] = []  # the first ones only
    message: str | None = None
    started_at: datetime = Field(default_factory=utcnow)
    finished_at: datetime | None = None

    class Settings:
        name = "sync_runs"
        indexes = [
            IndexModel([("org_id", ASCENDING), ("started_at", DESCENDING)]),
            IndexModel([("status", ASCENDING), ("started_at", ASCENDING)]),  # for metrics
        ]
