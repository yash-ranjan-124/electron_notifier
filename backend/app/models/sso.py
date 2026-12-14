from pymongo import ASCENDING, IndexModel

from app.models.base import TenantDocument


class SsoConnection(TenantDocument):
    """An organization's own OpenID Connect provider."""

    issuer: str
    client_id: str
    credentials: str  # the client secret, encrypted with app.core.crypto
    required: bool = False  # everyone but administrators must use it

    class Settings:
        name = "sso_connections"
        indexes = [IndexModel([("org_id", ASCENDING)], unique=True)]
