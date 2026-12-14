from datetime import UTC, datetime
from typing import Any, Self, cast

from beanie import Document, PydanticObjectId, UpdateResponse
from pydantic import Field

Query = dict[str, Any]


def utcnow() -> datetime:
    return datetime.now(UTC)


class StoredDocument(Document):
    created_at: datetime = Field(default_factory=utcnow)

    @property
    def oid(self) -> PydanticObjectId:
        """The id of a document that has been saved."""
        if self.id is None:
            raise RuntimeError(f"{type(self).__name__} has not been saved")
        return self.id

    @classmethod
    async def find_and_update(cls, query: Query, update: Query) -> Self | None:
        """Update one document in a single step and return its new state."""
        updated = await cls.find_one(query).update(
            update, response_type=UpdateResponse.NEW_DOCUMENT
        )
        return cast(Self | None, updated)


class TenantDocument(StoredDocument):
    """Belongs to one organization. Read these through app.core.tenancy.Tenant."""

    org_id: PydanticObjectId
