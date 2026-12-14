import asyncio
from datetime import datetime
from typing import Annotated, Self

from beanie import PydanticObjectId
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, SecretStr, StringConstraints, model_validator

from app.api.deps import AdminDep, ResourcesDep
from app.connectors.base import ConnectionResult, ConnectorError
from app.connectors.workday_raas import check_url
from app.core.crypto import encrypt
from app.core.tenancy import Tenant
from app.models.base import utcnow
from app.models.workday import (
    SyncCounts,
    SyncKind,
    SyncProblem,
    SyncRun,
    SyncStatus,
    WorkdayConnection,
)
from app.services.sync import build_connector, request_sync, sync_is_active

router = APIRouter(prefix="/workday", tags=["workday"])

TEST_SECONDS = 45
RECENT_RUNS = 20

Text = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1000)]
Secret = Annotated[SecretStr, Field(min_length=1, max_length=4000)]


class ConnectionIn(BaseModel):
    """Leave out both secrets to keep the stored ones."""

    token_url: Text
    report_url: Text
    client_id: Text
    client_secret: Secret | None = None
    refresh_token: Secret | None = None
    scheduled: bool = True
    incremental: bool = False

    @model_validator(mode="after")
    def check_pair(self) -> Self:
        if (self.client_secret is None) != (self.refresh_token is None):
            raise ValueError("Enter the client secret and the refresh token together")
        return self


class ConnectionOut(BaseModel):
    """Never includes the secrets."""

    token_url: str
    report_url: str
    client_id: str
    scheduled: bool
    incremental: bool
    last_sync_at: datetime | None


class SyncRequest(BaseModel):
    confirm_removals: bool = False


class SyncRunOut(BaseModel):
    id: PydanticObjectId
    kind: SyncKind
    status: SyncStatus
    counts: SyncCounts
    problems: list[SyncProblem]
    message: str | None
    started_at: datetime
    finished_at: datetime | None


class SyncHistory(BaseModel):
    active: bool
    items: list[SyncRunOut]


def _out(connection: WorkdayConnection) -> ConnectionOut:
    return ConnectionOut.model_validate(connection, from_attributes=True)


async def _connection(tenant: Tenant) -> WorkdayConnection:
    connection = await tenant.find(WorkdayConnection).first_or_none()
    if connection is None:
        raise HTTPException(status.HTTP_409_CONFLICT, "Connect Workday first")
    return connection


@router.get("/connection")
async def read_connection(tenant: AdminDep) -> ConnectionOut | None:
    connection = await tenant.find(WorkdayConnection).first_or_none()
    return _out(connection) if connection else None


@router.put("/connection")
async def save_connection(
    body: ConnectionIn, tenant: AdminDep, resources: ResourcesDep
) -> ConnectionOut:
    for url in (body.token_url, body.report_url):
        try:
            check_url(resources.settings, url)
        except ValueError as exc:
            raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc

    current = await tenant.find(WorkdayConnection).first_or_none()
    fields = body.model_dump(exclude={"client_secret", "refresh_token"})
    if body.client_secret is not None and body.refresh_token is not None:
        secrets = {
            "client_secret": body.client_secret.get_secret_value().strip(),
            "refresh_token": body.refresh_token.get_secret_value().strip(),
        }
        fields["credentials"] = encrypt(resources.settings, tenant.org_id, secrets)
    elif (
        current is None
        or current.token_url != body.token_url
        or current.client_id != body.client_id
    ):
        # Otherwise stored secrets could be sent to a different address.
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "Enter the client secret and refresh token for this client",
        )

    if current is None:
        connection = WorkdayConnection(org_id=tenant.org_id, **fields)
        await connection.insert()
    else:
        if current.report_url != body.report_url:
            # A different report needs a new full sync.
            fields |= {"last_sync_at": None, "last_full_sync_at": None, "next_sync_at": utcnow()}
        updated = await WorkdayConnection.find_and_update({"_id": current.oid}, {"$set": fields})
        connection = updated or current
    await tenant.audit("workday.connection.save", connection.oid)
    return _out(connection)


@router.delete("/connection", status_code=status.HTTP_204_NO_CONTENT)
async def delete_connection(tenant: AdminDep) -> None:
    """Forget the credentials. People already copied stay."""
    await tenant.find(WorkdayConnection).delete()
    await tenant.audit("workday.connection.delete")


@router.post("/test")
async def test(tenant: AdminDep, resources: ResourcesDep) -> ConnectionResult:
    connection = await _connection(tenant)
    try:
        async with asyncio.timeout(TEST_SECONDS):
            return await build_connector(resources, connection).test_connection()
    except ConnectorError as exc:
        return ConnectionResult(ok=False, message=str(exc))
    except TimeoutError:
        return ConnectionResult(
            ok=False,
            message=f"Workday did not answer within {TEST_SECONDS} seconds. Large reports can be "
            "slow; a sync waits longer.",
        )


@router.post("/sync", status_code=status.HTTP_202_ACCEPTED)
async def sync(body: SyncRequest, tenant: AdminDep) -> None:
    await _connection(tenant)
    if not await request_sync(tenant.org_id, SyncKind.FULL, confirm_removals=body.confirm_removals):
        raise HTTPException(status.HTTP_409_CONFLICT, "A sync is already running")
    await tenant.audit("workday.sync")


@router.get("/sync-runs")
async def sync_runs(tenant: AdminDep) -> SyncHistory:
    active = await sync_is_active(tenant.org_id)
    runs = await tenant.find(SyncRun).sort("-started_at").limit(RECENT_RUNS).to_list()
    items = [SyncRunOut.model_validate(run, from_attributes=True) for run in runs]
    return SyncHistory(active=active, items=items)
