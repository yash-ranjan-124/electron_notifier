from beanie import PydanticObjectId
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from pymongo.errors import DuplicateKeyError

from app.api.deps import EventManagerDep
from app.api.types import Name
from app.models.event import Event, EventCategory

router = APIRouter(prefix="/categories", tags=["categories"])


class CategoryIn(BaseModel):
    name: Name


class CategoryOut(BaseModel):
    id: PydanticObjectId
    name: str


def _out(category: EventCategory) -> CategoryOut:
    return CategoryOut(id=category.oid, name=category.name)


def _duplicate() -> HTTPException:
    return HTTPException(status.HTTP_409_CONFLICT, "That category already exists")


@router.get("")
async def list_categories(tenant: EventManagerDep) -> list[CategoryOut]:
    found = await tenant.find(EventCategory).sort("name_key").to_list()
    return [_out(category) for category in found]


@router.post("", status_code=status.HTTP_201_CREATED)
async def create(body: CategoryIn, tenant: EventManagerDep) -> CategoryOut:
    category = EventCategory(org_id=tenant.org_id, name=body.name, name_key=body.name.casefold())
    try:
        await category.insert()
    except DuplicateKeyError as exc:
        raise _duplicate() from exc
    await tenant.audit("category.create", category.oid)
    return _out(category)


@router.put("/{category_id}")
async def rename(
    category_id: PydanticObjectId, body: CategoryIn, tenant: EventManagerDep
) -> CategoryOut:
    category = await tenant.get(EventCategory, category_id)
    category.name = body.name
    category.name_key = body.name.casefold()
    try:
        await category.save()
    except DuplicateKeyError as exc:
        raise _duplicate() from exc
    await tenant.audit("category.update", category.oid)
    return _out(category)


@router.delete("/{category_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete(category_id: PydanticObjectId, tenant: EventManagerDep) -> None:
    category = await tenant.get(EventCategory, category_id)
    if await tenant.find(Event, {"category_id": category_id}).count():
        raise HTTPException(status.HTTP_409_CONFLICT, "Events still use this category")
    await category.delete()
    await tenant.audit("category.delete", category_id)
