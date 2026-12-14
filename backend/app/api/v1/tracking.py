"""Links in messages, and reports from email providers. Neither comes with a session."""

from typing import Annotated

from fastapi import APIRouter, Header, HTTPException, Request, status
from fastapi.responses import RedirectResponse

from app.api.deps import ResourcesDep
from app.channels.email_reports import InvalidReportError, read_reports, reader_for
from app.core.resources import Resources
from app.core.security import LinkPurpose, read_link_token
from app.models.notification import Delivery
from app.models.organization import Organization
from app.services.engagement import apply_report, record_delivery_click

router = APIRouter(tags=["tracking"])


async def _find(resources: Resources, token: str) -> Delivery | None:
    delivery_id = read_link_token(resources.settings, LinkPurpose.CLICK, token)
    return await Delivery.get(delivery_id) if delivery_id else None


@router.get("/t/{token}")
async def open_link(
    token: str, resources: ResourcesDep, user_agent: Annotated[str, Header()] = ""
) -> RedirectResponse:
    """Goes to the event. The address comes from our data, never from the link."""
    target = resources.settings.app_url.rstrip("/")
    if delivery := await _find(resources, token):
        await record_delivery_click(delivery, user_agent)
        org = await Organization.get(delivery.org_id)
        target += f"/events/{delivery.event_id}" + (f"?org={org.slug}" if org else "")
    return RedirectResponse(
        target,
        status.HTTP_303_SEE_OTHER,
        headers={"Cache-Control": "no-store", "Referrer-Policy": "no-referrer"},
    )


@router.post("/t/{token}", status_code=status.HTTP_204_NO_CONTENT)
async def report_push_click(
    token: str, resources: ResourcesDep, user_agent: Annotated[str, Header()] = ""
) -> None:
    """The service worker opens the event itself and only reports the click."""
    if delivery := await _find(resources, token):
        await record_delivery_click(delivery, user_agent)


@router.post("/webhooks/email/{provider}", status_code=status.HTTP_204_NO_CONTENT)
async def email_report(provider: str, request: Request, resources: ResourcesDep) -> None:
    """Bounces and spam complaints."""
    settings = resources.settings
    reader = reader_for(settings, provider)
    if reader is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "This provider is not set up")
    try:
        reports = read_reports(reader, settings, request.headers, await request.body())
    except InvalidReportError as exc:
        raise HTTPException(status.HTTP_403_FORBIDDEN, "Invalid report") from exc
    for report in reports:
        await apply_report(report)
