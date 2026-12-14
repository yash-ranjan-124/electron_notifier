import hmac
from collections.abc import Callable, Coroutine
from typing import Annotated, Any

from fastapi import Depends, HTTPException, Request, status

from app.core.resources import Resources
from app.core.security import csrf_token, read_access_token
from app.core.tenancy import Tenant
from app.models.user import ADMINS, EVENT_MANAGERS, Role
from app.services.auth import load_session

ACCESS_COOKIE = "access_token"
REFRESH_COOKIE = "refresh_token"
CSRF_COOKIE = "csrf_token"
CSRF_HEADER = "X-CSRF-Token"


def get_resources(request: Request) -> Resources:
    resources: Resources = request.app.state.resources
    return resources


ResourcesDep = Annotated[Resources, Depends(get_resources)]


async def get_tenant(request: Request, resources: ResourcesDep) -> Tenant:
    settings = resources.settings
    session_id = read_access_token(settings, request.cookies.get(ACCESS_COOKIE, ""))
    user = await load_session(session_id) if session_id else None
    if session_id is None or user is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to continue")
    if request.method not in ("GET", "HEAD"):
        sent = request.headers.get(CSRF_HEADER, "")
        if not hmac.compare_digest(sent.encode(), csrf_token(settings, session_id).encode()):
            raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid CSRF token")
    return Tenant(user=user, session_id=session_id)


TenantDep = Annotated[Tenant, Depends(get_tenant)]


def _require(roles: frozenset[Role]) -> Callable[[Tenant], Coroutine[Any, Any, Tenant]]:
    async def check(tenant: TenantDep) -> Tenant:
        if tenant.user.role not in roles:
            raise HTTPException(status.HTTP_403_FORBIDDEN, "You do not have access to this")
        return tenant

    return check


AdminDep = Annotated[Tenant, Depends(_require(ADMINS))]
EventManagerDep = Annotated[Tenant, Depends(_require(EVENT_MANAGERS))]
PlatformAdminDep = Annotated[Tenant, Depends(_require(frozenset({Role.PLATFORM_ADMIN})))]
