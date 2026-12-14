from datetime import datetime
from enum import StrEnum

from beanie import PydanticObjectId
from pymongo import ASCENDING, IndexModel

from app.models.base import TenantDocument


class Role(StrEnum):
    PLATFORM_ADMIN = "platform_admin"
    ORG_ADMIN = "org_admin"
    EVENT_MANAGER = "event_manager"
    EMPLOYEE = "employee"


ADMINS = frozenset({Role.PLATFORM_ADMIN, Role.ORG_ADMIN})
EVENT_MANAGERS = ADMINS | {Role.EVENT_MANAGER}


class User(TenantDocument):
    email: str  # always lower case
    name: str
    role: Role = Role.EMPLOYEE
    active: bool = True
    password_hash: str | None = None
    disabled_by_admin: bool = False  # a Workday sync must not reactivate them
    external_id: str | None = None  # Workday worker ID
    department: str | None = None
    location: str | None = None
    job_title: str | None = None
    timezone: str | None = None
    locale: str | None = None
    sso_subject: str | None = None  # their permanent ID at the organization's provider
    bounced_email: str | None = None  # an address that refused our mail as non-existent
    # Kept apart, so a sync never overwrites what an employee chose.
    workday_tags: list[PydanticObjectId] = []
    self_tags: list[PydanticObjectId] = []

    class Settings:
        name = "users"
        indexes = [
            IndexModel([("org_id", ASCENDING), ("email", ASCENDING)], unique=True),
            IndexModel(
                [("org_id", ASCENDING), ("external_id", ASCENDING)],
                unique=True,
                partialFilterExpression={"external_id": {"$type": "string"}},
            ),
            IndexModel(
                [("org_id", ASCENDING), ("sso_subject", ASCENDING)],
                unique=True,
                partialFilterExpression={"sso_subject": {"$type": "string"}},
            ),
            IndexModel([("email", ASCENDING)]),  # bounce reports name only the address
            IndexModel([("org_id", ASCENDING), ("workday_tags", ASCENDING)]),
            IndexModel([("org_id", ASCENDING), ("self_tags", ASCENDING)]),
        ]


class Session(TenantDocument):
    """A signed-in browser. Deleting it signs that browser out."""

    user_id: PydanticObjectId
    token_hash: str
    previous_hash: str | None = None
    rotated_at: datetime | None = None
    expires_at: datetime

    class Settings:
        name = "sessions"
        indexes = [
            IndexModel([("token_hash", ASCENDING)], unique=True),
            IndexModel([("previous_hash", ASCENDING)]),
            IndexModel([("user_id", ASCENDING)]),
            IndexModel([("expires_at", ASCENDING)], expireAfterSeconds=0),
        ]


class TokenPurpose(StrEnum):
    SIGN_IN = "sign_in"
    SET_PASSWORD = "set_password"  # noqa: S105


class EmailToken(TenantDocument):
    """A single-use link sent by email. Only the hash is stored."""

    user_id: PydanticObjectId
    purpose: TokenPurpose
    token_hash: str
    expires_at: datetime

    class Settings:
        name = "email_tokens"
        indexes = [
            IndexModel([("token_hash", ASCENDING)], unique=True),
            IndexModel([("user_id", ASCENDING)]),
            IndexModel([("expires_at", ASCENDING)], expireAfterSeconds=0),
        ]
