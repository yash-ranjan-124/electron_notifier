from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import datetime
from typing import Protocol

from pydantic import BaseModel


class WorkerRecord(BaseModel):
    external_id: str
    email: str
    name: str
    active: bool
    department: str | None = None
    location: str | None = None
    job_title: str | None = None
    timezone: str | None = None
    locale: str | None = None
    skills: list[str] = []
    interests: list[str] = []
    groups: list[str] = []


@dataclass(frozen=True)
class RowProblem:
    """A row that could not be used. external_id is None if even that is missing."""

    row: int
    external_id: str | None
    message: str


class ConnectionResult(BaseModel):
    ok: bool
    message: str
    missing_columns: list[str] = []


class ConnectorError(Exception):
    """The source could not be read. The message is shown to administrators."""

    def __init__(self, message: str, *, retryable: bool = False) -> None:
        super().__init__(message)
        self.retryable = retryable


class HRConnector(Protocol):
    async def test_connection(self) -> ConnectionResult: ...

    def fetch_workers(
        self, updated_since: datetime | None
    ) -> AsyncIterator[WorkerRecord | RowProblem]: ...
