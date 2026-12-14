from beanie import PydanticObjectId
from fastapi import APIRouter, BackgroundTasks, HTTPException, status
from pydantic import BaseModel, EmailStr, Field
from pymongo.errors import DuplicateKeyError

from app.api.deps import AdminDep, EventManagerDep, PlatformAdminDep, ResourcesDep
from app.api.types import Name, ReminderMinutes, Slug, Timezone
from app.models.organization import Organization
from app.models.user import TokenPurpose
from app.services.auth import send_link
from app.services.organizations import create_organization

router = APIRouter(tags=["organizations"])


class OrganizationCreate(BaseModel):
    name: Name
    slug: Slug
    timezone: Timezone = "UTC"
    admin_name: Name
    admin_email: EmailStr


class OrganizationUpdate(BaseModel):
    name: Name
    timezone: Timezone
    default_reminder_minutes: ReminderMinutes
    weekly_announcements: int = Field(ge=0, le=100)
    retention_months: int = Field(ge=1, le=120)


class OrganizationOut(BaseModel):
    id: PydanticObjectId
    name: str
    slug: str
    timezone: str
    default_reminder_minutes: list[int]
    weekly_announcements: int
    retention_months: int


def _out(org: Organization | None) -> OrganizationOut:
    if org is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Organization not found")
    return OrganizationOut.model_validate(org, from_attributes=True)


@router.post("/orgs", status_code=status.HTTP_201_CREATED)
async def create(
    body: OrganizationCreate,
    tenant: PlatformAdminDep,
    resources: ResourcesDep,
    tasks: BackgroundTasks,
) -> OrganizationOut:
    try:
        org, admin = await create_organization(resources.mongo, **body.model_dump())
    except DuplicateKeyError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "That short name is already taken") from exc
    await tenant.audit("organization.create", org.oid)
    tasks.add_task(send_link, resources, admin, TokenPurpose.SET_PASSWORD)
    return _out(org)


@router.get("/org")
async def read(tenant: EventManagerDep) -> OrganizationOut:
    return _out(await Organization.get(tenant.org_id))


@router.put("/org")
async def update(body: OrganizationUpdate, tenant: AdminDep) -> OrganizationOut:
    org = await Organization.find_and_update({"_id": tenant.org_id}, {"$set": body.model_dump()})
    await tenant.audit("organization.update", tenant.org_id)
    return _out(org)
