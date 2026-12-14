import hmac
import logging
from typing import Annotated
from urllib.parse import urlencode

from fastapi import APIRouter, HTTPException, Query, Request, status
from fastapi.responses import RedirectResponse
from pydantic import BaseModel, Field, SecretStr

from app.api.deps import AdminDep, ResourcesDep
from app.api.v1.auth import client_ip, sign_in_response
from app.core.crypto import encrypt
from app.core.rate_limit import limit
from app.core.resources import Resources
from app.models.organization import Organization
from app.models.sso import SsoConnection
from app.services import sso

logger = logging.getLogger(__name__)
router = APIRouter(tags=["single sign-on"])

STATE_COOKIE = "sso_state"
STATE_PATH = "/api/v1/auth/sso"


class SsoSettings(BaseModel):
    configured: bool
    issuer: str = ""
    client_id: str = ""
    required: bool = False
    redirect_uri: str  # to register at the provider


class SsoUpdate(BaseModel):
    issuer: str = Field(min_length=1, max_length=500)
    client_id: str = Field(min_length=1, max_length=500)
    # Left out to keep the stored one.
    client_secret: SecretStr | None = Field(default=None, min_length=1, max_length=2000)
    required: bool = False


def _settings(resources: Resources, connection: SsoConnection | None) -> SsoSettings:
    uri = sso.redirect_uri(resources.settings)
    if connection is None:
        return SsoSettings(configured=False, redirect_uri=uri)
    return SsoSettings(
        configured=True,
        issuer=connection.issuer,
        client_id=connection.client_id,
        required=connection.required,
        redirect_uri=uri,
    )


@router.get("/org/sso")
async def read(tenant: AdminDep, resources: ResourcesDep) -> SsoSettings:
    return _settings(resources, await tenant.find(SsoConnection).first_or_none())


@router.put("/org/sso")
async def save(body: SsoUpdate, tenant: AdminDep, resources: ResourcesDep) -> SsoSettings:
    existing = await tenant.find(SsoConnection).first_or_none()
    moved = existing is None or (existing.issuer, existing.client_id) != (
        body.issuer,
        body.client_id,
    )
    if body.client_secret is None and moved:
        # Or a changed address could be used to collect the stored secret.
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, "Enter the client secret")
    try:
        await sso.discover(resources, body.issuer)
    except sso.SsoError as exc:
        raise HTTPException(status.HTTP_422_UNPROCESSABLE_CONTENT, str(exc)) from exc

    connection = existing or SsoConnection(
        org_id=tenant.org_id, issuer="", client_id="", credentials=""
    )
    connection.issuer, connection.client_id = body.issuer, body.client_id
    connection.required = body.required
    if body.client_secret is not None:
        secret = {"secret": body.client_secret.get_secret_value()}
        connection.credentials = encrypt(resources.settings, tenant.org_id, secret)
    await connection.save()
    if moved:
        await sso.forget_subjects(tenant.org_id)
    await tenant.audit("sso.update", connection.oid)
    return _settings(resources, connection)


@router.delete("/org/sso", status_code=status.HTTP_204_NO_CONTENT)
async def remove(tenant: AdminDep) -> None:
    await tenant.find(SsoConnection).delete()
    await sso.forget_subjects(tenant.org_id)
    await tenant.audit("sso.delete")


def _to_login(resources: Resources, error: str, organization: str = "") -> RedirectResponse:
    query = {"sso_error": error} | ({"org": organization} if organization else {})
    url = f"{resources.settings.app_url.rstrip('/')}/login?{urlencode(query)}"
    return RedirectResponse(url, status.HTTP_303_SEE_OTHER)


@router.get("/auth/sso/start")
async def start(
    request: Request,
    resources: ResourcesDep,
    organization: Annotated[str, Query(max_length=50)],
) -> RedirectResponse:
    per_ip = resources.settings.sign_in_limit_per_ip
    await limit(resources.redis, f"sso:ip:{client_ip(request)}", per_ip)
    slug = organization.strip().lower()
    org = await Organization.find_one({"slug": slug})
    connection = await SsoConnection.find_one({"org_id": org.oid}) if org else None
    if connection is None:
        return _to_login(resources, "not_configured", slug)
    try:
        url, state = await sso.start(resources, connection)
    except sso.SsoError as exc:
        logger.warning("Single sign-on could not start for %s: %s", slug, exc)
        return _to_login(resources, exc.code, slug)
    response = RedirectResponse(url, status.HTTP_303_SEE_OTHER)
    # Ties the answer to this browser, so nobody can be signed in to another's account.
    response.set_cookie(
        STATE_COOKIE,
        state,
        max_age=sso.STATE_SECONDS,
        path=STATE_PATH,
        httponly=True,
        secure=resources.settings.is_production,
        samesite="lax",
    )
    return response


@router.get("/auth/sso/callback")
async def callback(
    request: Request,
    resources: ResourcesDep,
    state: Annotated[str, Query(max_length=200)] = "",
    code: Annotated[str, Query(max_length=4000)] = "",
    error: Annotated[str, Query(max_length=200)] = "",
) -> RedirectResponse:
    expected = request.cookies.get(STATE_COOKIE, "")
    if not state or not hmac.compare_digest(state.encode(), expected.encode()):
        response = _to_login(resources, "expired")
    elif error or not code:
        response = _to_login(resources, "refused")
    else:
        try:
            user = await sso.finish(resources, state, code)
        except sso.SsoError as exc:
            logger.warning("Single sign-on failed: %s", exc)
            response = _to_login(resources, exc.code)
        else:
            home = resources.settings.app_url.rstrip("/") + "/"
            response = RedirectResponse(home, status.HTTP_303_SEE_OTHER)
            await sign_in_response(response, resources, user)
    response.delete_cookie(STATE_COOKIE, path=STATE_PATH)
    return response
