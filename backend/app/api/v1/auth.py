import logging

from beanie import PydanticObjectId
from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response, status
from pydantic import BaseModel, EmailStr, Field

from app.api.deps import ACCESS_COOKIE, CSRF_COOKIE, REFRESH_COOKIE, ResourcesDep, TenantDep
from app.api.types import Password
from app.core.config import Settings
from app.core.rate_limit import limit
from app.core.resources import Resources
from app.core.security import create_access_token, csrf_token, hash_password, verify_password
from app.models.organization import Organization
from app.models.user import Role, Session, TokenPurpose, User
from app.services import auth

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/auth", tags=["auth"])

ACCESS_PATH = "/api"
REFRESH_PATH = "/api/v1/auth"


class AccountRequest(BaseModel):
    organization: str = Field(max_length=50)
    email: EmailStr


class LoginRequest(AccountRequest):
    password: str = Field(max_length=128)


class TokenRequest(BaseModel):
    token: str = Field(max_length=100)


class SetPasswordRequest(TokenRequest):
    password: Password


class Me(BaseModel):
    id: PydanticObjectId
    name: str
    email: str
    role: Role
    organization: str


def _set_cookies(
    response: Response, settings: Settings, session: Session, refresh_token: str | None
) -> None:
    secure = settings.is_production
    max_age = settings.session_days * 24 * 60 * 60
    response.set_cookie(
        ACCESS_COOKIE,
        create_access_token(settings, session.oid),
        max_age=settings.access_token_minutes * 60,
        path=ACCESS_PATH,
        httponly=True,
        secure=secure,
        samesite="lax",
    )
    # Readable by the web app, which echoes it in a header.
    response.set_cookie(
        CSRF_COOKIE,
        csrf_token(settings, session.oid),
        max_age=max_age,
        path="/",
        secure=secure,
        samesite="lax",
    )
    if refresh_token is not None:
        response.set_cookie(
            REFRESH_COOKIE,
            refresh_token,
            max_age=max_age,
            path=REFRESH_PATH,
            httponly=True,
            secure=secure,
            samesite="lax",
        )


async def sign_in_response(response: Response, resources: Resources, user: User) -> None:
    session, token = await auth.start_session(resources.settings, user)
    _set_cookies(response, resources.settings, session, token)


def client_ip(request: Request) -> str:
    """Behind a proxy this needs FORWARDED_ALLOW_IPS; see docs/operations.md."""
    return request.client.host if request.client else "unknown"


async def _limit_attempts(
    request: Request, resources: Resources, action: str, body: AccountRequest
) -> None:
    account = f"{body.organization.strip().lower()}:{auth.normalize_email(body.email)}"
    per_ip = resources.settings.sign_in_limit_per_ip
    await limit(resources.redis, f"{action}:ip:{client_ip(request)}", per_ip)
    await limit(resources.redis, f"{action}:account:{account}", 10)


async def _email_link(resources: Resources, body: AccountRequest, purpose: TokenPurpose) -> None:
    try:
        user = await auth.find_user(body.organization, body.email)
        if user is not None and not await auth.must_use_sso(user):
            await auth.send_link(resources, user, purpose)
    except Exception:
        logger.exception("Could not send a %s link", purpose)


@router.post("/login", status_code=status.HTTP_204_NO_CONTENT)
async def login(
    body: LoginRequest, request: Request, response: Response, resources: ResourcesDep
) -> None:
    await _limit_attempts(request, resources, "login", body)
    user = await auth.find_user(body.organization, body.email)
    valid = await verify_password(body.password, user.password_hash if user else None)
    if user is None or not valid:
        raise HTTPException(
            status.HTTP_401_UNAUTHORIZED, "Organization, email or password is incorrect"
        )
    await _refuse_if_sso_only(user)
    await sign_in_response(response, resources, user)


async def _refuse_if_sso_only(user: User) -> None:
    if await auth.must_use_sso(user):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN, "Your organization signs in with single sign-on"
        )


# The two link endpoints always answer the same way and look the account up after
# responding, so they do not reveal who has one.
@router.post("/magic-link", status_code=status.HTTP_202_ACCEPTED)
async def magic_link(
    body: AccountRequest, request: Request, resources: ResourcesDep, tasks: BackgroundTasks
) -> None:
    await _limit_attempts(request, resources, "link", body)
    tasks.add_task(_email_link, resources, body, TokenPurpose.SIGN_IN)


@router.post("/password-reset", status_code=status.HTTP_202_ACCEPTED)
async def password_reset(
    body: AccountRequest, request: Request, resources: ResourcesDep, tasks: BackgroundTasks
) -> None:
    await _limit_attempts(request, resources, "link", body)
    tasks.add_task(_email_link, resources, body, TokenPurpose.SET_PASSWORD)


async def _use_link(token: str, purpose: TokenPurpose) -> User:
    user = await auth.use_token(token, purpose)
    if user is None:
        raise HTTPException(
            status.HTTP_400_BAD_REQUEST, "This link has expired or was already used"
        )
    await _refuse_if_sso_only(user)
    return user


@router.post("/verify", status_code=status.HTTP_204_NO_CONTENT)
async def verify(body: TokenRequest, response: Response, resources: ResourcesDep) -> None:
    await sign_in_response(response, resources, await _use_link(body.token, TokenPurpose.SIGN_IN))


@router.post("/set-password", status_code=status.HTTP_204_NO_CONTENT)
async def set_password(
    body: SetPasswordRequest, response: Response, resources: ResourcesDep
) -> None:
    user = await _use_link(body.token, TokenPurpose.SET_PASSWORD)
    password_hash = await hash_password(body.password)
    await User.find_one({"_id": user.oid}).update({"$set": {"password_hash": password_hash}})
    await auth.revoke_access(user)
    await sign_in_response(response, resources, user)


@router.post("/refresh", status_code=status.HTTP_204_NO_CONTENT)
async def refresh(request: Request, response: Response, resources: ResourcesDep) -> None:
    rotated = await auth.rotate_session(request.cookies.get(REFRESH_COOKIE, ""))
    if rotated is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to continue")
    session, token = rotated
    _set_cookies(response, resources.settings, session, token)


@router.post("/logout", status_code=status.HTTP_204_NO_CONTENT)
async def logout(response: Response, tenant: TenantDep) -> None:
    await tenant.find(Session, {"_id": tenant.session_id}).delete()
    response.delete_cookie(ACCESS_COOKIE, path=ACCESS_PATH)
    response.delete_cookie(CSRF_COOKIE, path="/")
    response.delete_cookie(REFRESH_COOKIE, path=REFRESH_PATH)


@router.get("/me")
async def me(tenant: TenantDep) -> Me:
    user = tenant.user
    org = await Organization.get(tenant.org_id)
    return Me(
        id=user.oid,
        name=user.name,
        email=user.email,
        role=user.role,
        organization=org.name if org else "",
    )
