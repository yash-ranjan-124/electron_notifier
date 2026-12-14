from typing import Annotated

from beanie import PydanticObjectId
from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field, StringConstraints

from app.api.deps import AdminDep, EventManagerDep, ResourcesDep
from app.models.tag import Tag, TagKind
from app.models.user import User
from app.services.sync import sync_is_active
from app.services.tags import update_tag

router = APIRouter(prefix="/tags", tags=["tags"])

TagName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class TagUpdate(BaseModel):
    name: TagName
    aliases: list[TagName] = Field(default=[], max_length=50)


class TagOut(BaseModel):
    id: PydanticObjectId
    kind: TagKind
    name: str
    aliases: list[str]


class TagWithPeople(TagOut):
    people: int


@router.get("")
async def list_tags(tenant: EventManagerDep) -> list[TagWithPeople]:
    both = [{"$ifNull": ["$workday_tags", []]}, {"$ifNull": ["$self_tags", []]}]
    cursor = await User.get_pymongo_collection().aggregate(
        [
            {"$match": {"org_id": tenant.org_id, "active": True}},
            {"$project": {"tags": {"$setUnion": both}}},
            {"$unwind": "$tags"},
            {"$group": {"_id": "$tags", "people": {"$sum": 1}}},
        ]
    )
    people = {row["_id"]: row["people"] async for row in cursor}
    tags = await tenant.find(Tag).to_list()
    tags.sort(key=lambda tag: (tag.kind, tag.name.casefold()))
    return [
        TagWithPeople(
            id=tag.oid,
            kind=tag.kind,
            name=tag.name,
            aliases=tag.aliases,
            people=people.get(tag.oid, 0),
        )
        for tag in tags
    ]


@router.put("/{tag_id}")
async def update(
    tag_id: PydanticObjectId, body: TagUpdate, tenant: AdminDep, resources: ResourcesDep
) -> TagOut:
    """Rename a tag and set its aliases. Existing tags with those names are merged into it."""
    await tenant.get(Tag, tag_id)
    if await sync_is_active(tenant.org_id):
        # The running sync may still hand out a tag that this would merge away.
        raise HTTPException(status.HTTP_409_CONFLICT, "Wait for the Workday sync to finish")
    tag = await update_tag(resources.mongo, tenant, tag_id, body.name, body.aliases)
    return TagOut(id=tag.oid, kind=tag.kind, name=tag.name, aliases=tag.aliases)
