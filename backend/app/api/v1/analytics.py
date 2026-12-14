"""The analytics dashboard. Figures about fewer than five people are left out."""

from datetime import date, datetime
from typing import Annotated, Literal

from beanie import PydanticObjectId
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel

from app.api.deps import EventManagerDep
from app.models.event import EventStatus
from app.models.organization import Organization
from app.services import analytics

router = APIRouter(prefix="/analytics", tags=["analytics"])

MAX_DAYS = 3 * 366
MAX_EVENTS = 50

FromDay = Annotated[date, Query(alias="from", ge=date(2000, 1, 1), le=date(2100, 1, 1))]
ToDay = Annotated[date, Query(alias="to", ge=date(2000, 1, 1), le=date(2100, 1, 1))]


async def _report(
    tenant: EventManagerDep,
    start: FromDay,
    end: ToDay,
    category_id: PydanticObjectId | None = None,
    department: Annotated[str | None, Query(max_length=200)] = None,
) -> analytics.Report:
    """Covers the events that start on these days, in the organization's time zone."""
    if not 0 <= (end - start).days < MAX_DAYS:
        raise HTTPException(
            status.HTTP_422_UNPROCESSABLE_CONTENT,
            "The last day must be within three years after the first",
        )
    org = await Organization.get(tenant.org_id)
    chosen = analytics.Slice(start, end, category_id, department)
    return await analytics.build_report(tenant, chosen, org.timezone if org else "UTC")


ReportDep = Annotated[analytics.Report, Depends(_report)]


class FiguresOut(BaseModel):
    """Described at app.services.analytics.Figures."""

    told: int
    clicked: int
    interested: int
    told_attended: int
    going: int
    going_held: int
    kept: int
    attended: int
    walk_ins: int
    unsubscribed: int


class EventFigures(BaseModel):
    id: PydanticObjectId
    title: str
    category: str | None
    starts_at_local: datetime
    status: EventStatus
    figures: FiguresOut | None


class DepartmentFigures(BaseModel):
    name: str | None
    figures: FiguresOut


class TagFigures(BaseModel):
    name: str
    events: int
    figures: FiguresOut


class PeriodFigures(BaseModel):
    start: date
    events: int
    figures: FiguresOut | None


class ChannelFigures(BaseModel):
    channel: analytics.ChannelName
    delivered: int
    clicked: int


class Overview(BaseModel):
    event_count: int
    total: FiguresOut | None  # None when it covers too few people to show
    events: list[EventFigures]  # the latest ones; the export has all
    departments: list[DepartmentFigures]
    hidden_departments: int
    tags: list[TagFigures]
    period: Literal["week", "month"]
    trend: list[PeriodFigures]
    channels: list[ChannelFigures]
    unsubscribed_topics: dict[str, int]


def _figures(figures: analytics.Figures | None) -> FiguresOut | None:
    return FiguresOut.model_validate(figures, from_attributes=True) if figures else None


@router.get("/overview")
async def overview(report: ReportDep) -> Overview:
    return Overview(
        event_count=len(report.events),
        total=_figures(report.total.figures),
        events=[
            EventFigures(
                id=row.event.oid,
                title=row.event.title,
                category=row.category,
                starts_at_local=row.event.starts_at_local,
                status=row.event.status,
                figures=_figures(row.figures),
            )
            for row in report.events[:MAX_EVENTS]
        ],
        departments=[
            DepartmentFigures(name=row.name, figures=figures)
            for row in report.departments
            if (figures := _figures(row.figures))
        ],
        hidden_departments=sum(row.figures is None for row in report.departments),
        tags=[
            TagFigures(name=row.name, events=row.events, figures=figures)
            for row in report.tags
            if (figures := _figures(row.figures))
        ],
        period=report.period,
        trend=[
            PeriodFigures(start=row.start, events=row.events, figures=_figures(row.figures))
            for row in report.trend
        ],
        channels=[
            ChannelFigures(channel=row.channel, delivered=row.delivered, clicked=row.clicked)
            for row in report.channels
        ],
        unsubscribed_topics=report.unsubscribed_topics,
    )


@router.get("/export")
async def export(report: ReportDep, start: FromDay, end: ToDay) -> Response:
    """One row per event, as CSV."""
    return Response(
        analytics.to_csv(report).encode("utf-8-sig"),  # the mark makes Excel read it as UTF-8
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="events-{start}-to-{end}.csv"'},
    )
