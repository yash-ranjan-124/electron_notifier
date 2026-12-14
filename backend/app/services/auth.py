from datetime import timedelta

from beanie import PydanticObjectId

from app.core.config import Settings
from app.core.resources import Resources
from app.core.security import hash_token, new_token
from app.models.base import utcnow
from app.models.organization import Organization
from app.models.sso import SsoConnection
from app.models.user import ADMINS, EmailToken, Session, TokenPurpose, User

# Two tabs can refresh at once with the same token. Reuse within this time is not theft.
ROTATION_GRACE = timedelta(seconds=10)

TOKEN_LIFETIME = {
    TokenPurpose.SIGN_IN: timedelta(minutes=15),
    TokenPurpose.SET_PASSWORD: timedelta(hours=24),
}


def normalize_email(email: str) -> str:
    return email.strip().lower()


async def find_user(org_slug: str, email: str) -> User | None:
    org = await Organization.find_one({"slug": org_slug.strip().lower()})
    if org is None:
        return None
    return await User.find_one({"org_id": org.oid, "email": normalize_email(email), "active": True})


async def must_use_sso(user: User) -> bool:
    """Administrators keep a password, to get back in if the provider is set up wrongly."""
    if user.role in ADMINS:
        return False
    required = {"org_id": user.org_id, "required": True}
    return await SsoConnection.find_one(required) is not None


async def start_session(settings: Settings, user: User) -> tuple[Session, str]:
    token, token_hash = new_token()
    session = Session(
        org_id=user.org_id,
        user_id=user.oid,
        token_hash=token_hash,
        expires_at=utcnow() + timedelta(days=settings.session_days),
    )
    await session.insert()
    return session, token


async def rotate_session(token: str) -> tuple[Session, str | None] | None:
    """Swap a refresh token for a new one.

    The new token is None when another tab has just rotated it: that tab
    already received the replacement. Later reuse means the token was copied,
    so the session ends.
    """
    old_hash = hash_token(token)
    replacement, new_hash = new_token()
    now = utcnow()
    session = await Session.find_and_update(
        {"token_hash": old_hash, "expires_at": {"$gt": now}},
        {"$set": {"token_hash": new_hash, "previous_hash": old_hash, "rotated_at": now}},
    )
    if session is not None:
        return session, replacement

    reused = await Session.find_one({"previous_hash": old_hash, "expires_at": {"$gt": now}})
    if reused is None:
        return None
    if reused.rotated_at is not None and now - reused.rotated_at <= ROTATION_GRACE:
        return reused, None
    await reused.delete()
    return None


async def load_session(session_id: PydanticObjectId) -> User | None:
    session = await Session.find_one({"_id": session_id, "expires_at": {"$gt": utcnow()}})
    if session is None:
        return None
    return await User.find_one({"_id": session.user_id, "org_id": session.org_id, "active": True})


async def revoke_access(user: User) -> None:
    """Sign the user out everywhere and cancel their unused links."""
    await Session.find({"user_id": user.oid}).delete()
    await EmailToken.find({"user_id": user.oid}).delete()


async def send_link(resources: Resources, user: User, purpose: TokenPurpose) -> None:
    token, token_hash = new_token()
    lifetime = TOKEN_LIFETIME[purpose]
    await EmailToken(
        org_id=user.org_id,
        user_id=user.oid,
        purpose=purpose,
        token_hash=token_hash,
        expires_at=utcnow() + lifetime,
    ).insert()

    # The token sits after '#', so browsers never send it to a server or in a Referer header.
    base = resources.settings.app_url.rstrip("/")
    if purpose is TokenPurpose.SIGN_IN:
        subject, path, action, duration = "Your sign-in link", "verify", "sign in", "15 minutes"
    else:
        subject, path = "Set your password", "set-password"
        action, duration = "set your password", "24 hours"
    await resources.mailer.send(
        user.email,
        subject,
        f"Hello {user.name},\n\nOpen this link to {action}:\n\n{base}/{path}#{token}\n\n"
        f"It works once and expires in {duration}. "
        "If you did not expect this email, you can ignore it.\n",
    )


async def use_token(token: str, purpose: TokenPurpose) -> User | None:
    """Consume a link. Deleting it in one step means it cannot be used twice."""
    raw = await EmailToken.get_pymongo_collection().find_one_and_delete(
        {"token_hash": hash_token(token), "purpose": purpose.value, "expires_at": {"$gt": utcnow()}}
    )
    if raw is None:
        return None
    return await User.find_one({"_id": raw["user_id"], "org_id": raw["org_id"], "active": True})
