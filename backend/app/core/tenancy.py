"""The only way request handlers reach an organization's data.

A Tenant is built from the verified session, never from request input, so a
query cannot cross organizations by forgetting a filter.
"""

from dataclasses import dataclass

from beanie import PydanticObjectId
from beanie.odm.queries.find import FindMany
from fastapi import HTTPException, status
from pymongo.asynchronous.client_session import AsyncClientSession

from app.models.audit import AuditLog
from app.models.base import Query, TenantDocument
from app.models.user import User


@dataclass(frozen=True)
class Tenant:
    user: User
    session_id: PydanticObjectId

    @property
    def org_id(self) -> PydanticObjectId:
        return self.user.org_id

    def find[T: TenantDocument](self, model: type[T], query: Query | None = None) -> FindMany[T]:
        return model.find({**(query or {}), "org_id": self.org_id})

    async def get[T: TenantDocument](self, model: type[T], document_id: PydanticObjectId) -> T:
        """Another organization's document gives the same 404 as a missing one."""
        document = await model.find_one({"_id": document_id, "org_id": self.org_id})
        if document is None:
            raise HTTPException(status.HTTP_404_NOT_FOUND, f"{model.__name__} not found")
        return document

    async def audit(
        self,
        action: str,
        target_id: PydanticObjectId | None = None,
        session: AsyncClientSession | None = None,
    ) -> None:
        await AuditLog(
            org_id=self.org_id, actor_id=self.user.oid, action=action, target_id=target_id
        ).insert(session=session)
