from typing import Any

from pymongo import AsyncMongoClient

from app.models.organization import Organization
from app.models.user import Role, User
from app.services.auth import normalize_email


async def create_organization(
    mongo: AsyncMongoClient[dict[str, Any]],
    *,
    name: str,
    slug: str,
    timezone: str,
    admin_name: str,
    admin_email: str,
    admin_role: Role = Role.ORG_ADMIN,
    password_hash: str | None = None,
) -> tuple[Organization, User]:
    """Create an organization together with its first admin, or neither."""
    org = Organization(name=name, slug=slug, timezone=timezone)
    async with mongo.start_session() as session, await session.start_transaction():
        await org.insert(session=session)
        admin = User(
            org_id=org.oid,
            name=admin_name,
            email=normalize_email(admin_email),
            role=admin_role,
            password_hash=password_hash,
        )
        await admin.insert(session=session)
    return org, admin
