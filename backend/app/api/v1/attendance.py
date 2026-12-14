"""Attendance, as event managers see it."""

import re
from datetime import datetime
from typing import Annotated, Any

from beanie import PydanticObjectId
from fastapi import APIRouter, Query, status
from pydantic import BaseModel, Field

from app.api.deps import EventManagerDep
from app.models.event import Attendance, CheckInMethod, Event, EventResponse, Response
from app.models.user import User
from app.services import attendance

router = APIRouter(prefix="/events/{event_id}", tags=["attendance"])


class CheckInCode(BaseModel):
    code: str


class Attendee(BaseModel):
    user_id: PydanticObjectId
    name: str
    email: str
    department: str | None
    response: Response | None
    attended_at: datetime | None
    method: CheckInMethod | None


class AttendancePage(BaseModel):
    items: list[Attendee]
    total: int
    attended: int
    going: int
    walk_ins: int  # attended without having said they would


class MarkIn(BaseModel):
    user_id: PydanticObjectId
    attended: bool


class ImportIn(BaseModel):
    csv: str = Field(max_length=2_000_000)


class ImportOut(BaseModel):
    added: int
    already: int
    unknown_count: int
    unknown: list[str]


@router.post("/check-in-code")
async def check_in_code(
    event_id: PydanticObjectId, tenant: EventManagerDep, replace: bool = False
) -> CheckInCode:
    return CheckInCode(code=await attendance.check_in_code(tenant, event_id, replace=replace))


@router.get("/attendance")
async def read(
    event_id: PydanticObjectId,
    tenant: EventManagerDep,
    search: Annotated[str, Query(max_length=100)] = "",
    page: Annotated[int, Query(ge=1)] = 1,
    size: Annotated[int, Query(ge=1, le=100)] = 50,
) -> AttendancePage:
    """Those who said yes or were there. A search covers everyone, to add walk-ins."""
    event = await tenant.get(Event, event_id)
    answers = {
        item.user_id: item.response
        for item in await tenant.find(EventResponse, {"event_id": event.oid}).to_list()
    }
    present = {
        item.user_id: item
        for item in await tenant.find(Attendance, {"event_id": event.oid}).to_list()
    }
    going = {user_id for user_id, answer in answers.items() if answer is Response.GOING}

    query: dict[str, Any]
    if text := search.strip():
        pattern = {"$regex": re.escape(text), "$options": "i"}
        query = {"$or": [{"name": pattern}, {"email": pattern}], "active": True}
    else:
        yes = {user_id for user_id, answer in answers.items() if answer is not Response.DECLINED}
        query = {"_id": {"$in": list(yes | present.keys())}}
    found = tenant.find(User, query)
    total = await found.count()
    users = await found.sort("name", "_id").skip((page - 1) * size).limit(size).to_list()
    items = []
    for user in users:
        record = present.get(user.oid)
        items.append(
            Attendee(
                user_id=user.oid,
                name=user.name,
                email=user.email,
                department=user.department,
                response=answers.get(user.oid),
                attended_at=record.created_at if record else None,
                method=record.method if record else None,
            )
        )
    return AttendancePage(
        items=items,
        total=total,
        attended=len(present),
        going=len(going),
        walk_ins=len(present.keys() - going),
    )


@router.put("/attendance", status_code=status.HTTP_204_NO_CONTENT)
async def mark(event_id: PydanticObjectId, body: MarkIn, tenant: EventManagerDep) -> None:
    event = await tenant.get(Event, event_id)
    user = await tenant.get(User, body.user_id)
    attendance.check_can_record(event)
    if body.attended:
        await attendance.record(event, [user], CheckInMethod.MANUAL)
    else:
        await tenant.find(Attendance, {"event_id": event.oid, "user_id": user.oid}).delete()
    await tenant.audit("event.attendance.mark", event.oid)


@router.post("/attendance/import")
async def import_attendance(
    event_id: PydanticObjectId, body: ImportIn, tenant: EventManagerDep
) -> ImportOut:
    event = await tenant.get(Event, event_id)
    attendance.check_can_record(event)
    result = await attendance.import_csv(tenant, event, body.csv)
    return ImportOut.model_validate(result, from_attributes=True)
