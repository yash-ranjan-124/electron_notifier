import re
from typing import Annotated, Any, Literal

from beanie import PydanticObjectId
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, EmailStr
from pymongo.errors import DuplicateKeyError

from app.api.deps import AdminDep, ResourcesDep
from app.api.types import Name
from app.core.tenancy import Tenant
from app.models.tag import Tag, TagKind
from app.models.user import Role, TokenPurpose, User
from app.services.auth import normalize_email, revoke_access, send_link
from app.services.privacy import erase_person, export_person, may_erase

router = APIRouter(prefix="/users", tags=["users"])

# Platform admins are created only from the command line.
AssignableRole = Literal[Role.ORG_ADMIN, Role.EVENT_MANAGER, Role.EMPLOYEE]


class UserCreate(BaseModel):
    name: Name
    email: EmailStr
    role: AssignableRole


class UserUpdate(BaseModel):
    role: AssignableRole
    active: bool


class UserTag(BaseModel):
    kind: TagKind
    name: str


class UserOut(BaseModel):
    id: PydanticObjectId
    name: str
    email: str
    role: Role
    active: bool
    department: str | None
    location: str | None
    job_title: str | None
    from_workday: bool
    can_delete: bool
    tags: list[UserTag]


class UserPage(BaseModel):
    items: list[UserOut]
    total: int


async def _out(tenant: Tenant, users: list[User]) -> list[UserOut]:
    ids = {tag_id for user in users for tag_id in (*user.workday_tags, *user.self_tags)}
    found = await tenant.find(Tag, {"_id": {"$in": list(ids)}}).to_list()
    tags = {tag.oid: UserTag(kind=tag.kind, name=tag.name) for tag in found}
    result = []
    for user in users:
        own = [tags[i] for i in {*user.workday_tags, *user.self_tags} if i in tags]
        result.append(
            UserOut(
                id=user.oid,
                name=user.name,
                email=user.email,
                role=user.role,
                active=user.active,
                department=user.department,
                location=user.location,
                job_title=user.job_title,
                from_workday=user.external_id is not None,
                can_delete=may_erase(user) is None,
                tags=sorted(own, key=lambda tag: (tag.kind, tag.name.casefold())),
            )
        )
    return result


@router.get("")
async def list_users(
    tenant: AdminDep,
    search: Annotated[str, Query(max_length=100)] = "",
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> UserPage:
    query: dict[str, Any] = {}
    if text := search.strip():
        pattern = {"$regex": re.escape(text), "$options": "i"}
        query["$or"] = [{"name": pattern}, {"email": pattern}, {"department": pattern}]
    found = tenant.find(User, query)
    total = await found.count()
    users = await found.sort("name", "_id").skip((page - 1) * size).limit(size).to_list()
    return UserPage(items=await _out(tenant, users), total=total)


@router.post("", status_code=status.HTTP_201_CREATED)
async def invite(
    body: UserCreate, tenant: AdminDep, resources: ResourcesDep, tasks: BackgroundTasks
) -> UserOut:
    user = User(
        org_id=tenant.org_id, name=body.name, email=normalize_email(body.email), role=body.role
    )
    try:
        await user.insert()
    except DuplicateKeyError as exc:
        raise HTTPException(status.HTTP_409_CONFLICT, "That email is already in use") from exc
    await tenant.audit("user.create", user.oid)
    if user.role is not Role.EMPLOYEE:
        tasks.add_task(send_link, resources, user, TokenPurpose.SET_PASSWORD)
    return (await _out(tenant, [user]))[0]


@router.put("/{user_id}")
async def update(user_id: PydanticObjectId, body: UserUpdate, tenant: AdminDep) -> UserOut:
    user = await tenant.get(User, user_id)
    if user.oid == tenant.user.oid:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot change your own access")
    if user.role is Role.PLATFORM_ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Platform admins cannot be changed here")
    changes = {**body.model_dump(), "disabled_by_admin": not body.active}
    await User.find_one({"_id": user.oid}).update({"$set": changes})
    if not body.active:
        await revoke_access(user)
    await tenant.audit("user.update", user.oid)
    return (await _out(tenant, [await tenant.get(User, user_id)]))[0]


@router.get("/{user_id}/export")
async def export(user_id: PydanticObjectId, tenant: AdminDep) -> JSONResponse:
    """A copy of one person's data, for an access request."""
    user = await tenant.get(User, user_id)
    await tenant.audit("user.export", user.oid)
    return JSONResponse(
        await export_person(user),
        headers={"Content-Disposition": f'attachment; filename="person-{user.oid}.json"'},
    )


@router.delete("/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def erase(user_id: PydanticObjectId, tenant: AdminDep) -> None:
    user = await tenant.get(User, user_id)
    if reason := may_erase(user):
        raise HTTPException(status.HTTP_409_CONFLICT, reason)
    await erase_person(user)
    await tenant.audit("user.delete", user.oid)
