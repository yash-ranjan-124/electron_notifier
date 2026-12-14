from beanie import PydanticObjectId
from pymongo import ASCENDING, DESCENDING, IndexModel

from app.models.base import TenantDocument


class AuditLog(TenantDocument):
    actor_id: PydanticObjectId
    action: str
    target_id: PydanticObjectId | None = None

    class Settings:
        name = "audit_logs"
        indexes = [IndexModel([("org_id", ASCENDING), ("created_at", DESCENDING)])]
