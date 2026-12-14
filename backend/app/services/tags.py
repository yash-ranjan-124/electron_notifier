from typing import Any

from beanie import PydanticObjectId
from fastapi import HTTPException, status
from pymongo import AsyncMongoClient
from pymongo.errors import DuplicateKeyError

from app.core.tenancy import Tenant
from app.models.tag import Tag, TagKind, tag_key
from app.models.user import User


class TagIndex:
    """Turns free-text names into an organization's tags, creating missing ones."""

    def __init__(self, org_id: PydanticObjectId) -> None:
        self.org_id = org_id
        self.ids: dict[tuple[TagKind, str], PydanticObjectId] = {}

    async def load(self) -> None:
        async for tag in Tag.find({"org_id": self.org_id}):
            self._remember(tag)

    def _remember(self, tag: Tag) -> None:
        for key in tag.keys:
            self.ids[(tag.kind, key)] = tag.oid

    async def resolve(self, kind: TagKind, names: list[str]) -> set[PydanticObjectId]:
        found = set()
        for name in names:
            key = tag_key(name)
            if (kind, key) not in self.ids:
                self._remember(await self._create(kind, name, key))
            found.add(self.ids[(kind, key)])
        return found

    async def _create(self, kind: TagKind, name: str, key: str) -> Tag:
        tag = Tag(org_id=self.org_id, kind=kind, name=name, keys=[key])
        try:
            await tag.insert()
        except DuplicateKeyError:
            existing = await Tag.find_one({"org_id": self.org_id, "kind": kind, "keys": key})
            if existing is None:
                raise
            return existing
        return tag


def _replace(field: str, old: list[PydanticObjectId], new: PydanticObjectId) -> dict[str, Any]:
    without_old = {"$setDifference": [f"${field}", old]}
    return {"$set": {field: {"$setUnion": [without_old, [new]]}}}


async def update_tag(
    mongo: AsyncMongoClient[dict[str, Any]],
    tenant: Tenant,
    tag_id: PydanticObjectId,
    name: str,
    aliases: list[str],
) -> Tag:
    """Rename a tag and set its aliases.

    Any other tag already using one of these names is merged into this one, so
    adding the alias "JS" to JavaScript moves everyone tagged "JS".
    """
    tag = await tenant.get(Tag, tag_id)
    main_key = tag_key(name)
    unique = {tag_key(alias): alias for alias in aliases}
    unique.pop(main_key, None)
    others = await tenant.find(
        Tag, {"_id": {"$ne": tag_id}, "kind": tag.kind, "keys": {"$in": [main_key, *unique]}}
    ).to_list()
    for other in others:
        # Keep what the merged tags were known as, or the next sync would recreate them.
        for alias in (other.name, *other.aliases):
            if tag_key(alias) != main_key:
                unique.setdefault(tag_key(alias), alias)

    tag.name = name
    tag.aliases = sorted(unique.values(), key=str.casefold)
    tag.keys = [main_key, *unique]
    merged = [other.oid for other in others]
    users = User.get_pymongo_collection()
    try:
        async with mongo.start_session() as session, await session.start_transaction():
            if merged:
                await Tag.get_pymongo_collection().delete_many(
                    {"_id": {"$in": merged}}, session=session
                )
                for field in ("workday_tags", "self_tags"):
                    await users.update_many(
                        {"org_id": tenant.org_id, field: {"$in": merged}},
                        [_replace(field, merged, tag.oid)],
                        session=session,
                    )
            await tag.save(session=session)
    except DuplicateKeyError as exc:
        raise HTTPException(
            status.HTTP_409_CONFLICT, "Tags changed at the same time. Try again."
        ) from exc
    await tenant.audit("tag.update", tag_id)
    return tag
