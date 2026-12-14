from typing import Annotated, Literal

from beanie import PydanticObjectId
from fastapi import APIRouter, BackgroundTasks, HTTPException, Query, status
from pydantic import BaseModel, EmailStr
from pymongo.errors import DuplicateKeyError

from app.api.deps import AdminDep, ResourcesDep
from app.api.types import Name
from app.models.user import Role, TokenPurpose, User
from app.services.auth import normalize_email, revoke_access, send_link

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


class UserOut(BaseModel):
    id: PydanticObjectId
    name: str
    email: str
    role: Role
    active: bool


class UserPage(BaseModel):
    items: list[UserOut]
    total: int


def _out(user: User) -> UserOut:
    return UserOut.model_validate(user, from_attributes=True)


@router.get("")
async def list_users(
    tenant: AdminDep,
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> UserPage:
    found = tenant.find(User)
    total = await found.count()
    users = await found.sort("name", "_id").skip((page - 1) * size).limit(size).to_list()
    return UserPage(items=[_out(user) for user in users], total=total)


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
    return _out(user)


@router.put("/{user_id}")
async def update(user_id: PydanticObjectId, body: UserUpdate, tenant: AdminDep) -> UserOut:
    user = await tenant.get(User, user_id)
    if user.oid == tenant.user.oid:
        raise HTTPException(status.HTTP_409_CONFLICT, "You cannot change your own access")
    if user.role is Role.PLATFORM_ADMIN:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Platform admins cannot be changed here")
    await User.find_one({"_id": user.oid}).update({"$set": body.model_dump()})
    if not body.active:
        await revoke_access(user)
    await tenant.audit("user.update", user.oid)
    return _out(await tenant.get(User, user_id))
