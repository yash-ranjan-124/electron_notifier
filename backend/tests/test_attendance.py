from typing import Any

import pytest
from fastapi import FastAPI

from app.models.event import Attendance, Response
from app.models.user import Role, User
from app.services.events import complete_ended_events
from tests.conftest import Browser, Org, make_user, sign_in
from tests.test_notifications import (
    ANN,
    BEN,
    CAL,
    DAY,
    answer,
    change,
    pass_time,
    people,
    publish,
)

pytestmark = pytest.mark.integration

__all__ = ["people"]  # a fixture


async def started(admin: Browser, **changes: Any) -> dict[str, Any]:
    """An event that began an hour ago and ends in an hour."""
    event = await publish(admin, days=1, **changes)
    await pass_time(DAY * 25 / 24)
    return event


async def code_of(admin: Browser, event: dict[str, Any]) -> str:
    response = await admin.post(f"/events/{event['id']}/check-in-code")
    assert response.status_code == 200, response.text
    return str(response.json()["code"])


async def test_checking_in_with_the_code(
    running_app: FastAPI, admin: Browser, acme: Org, people: dict[str, User]
) -> None:
    event = await started(admin)
    code = await code_of(admin, event)
    assert await code_of(admin, event) == code
    ann = await sign_in(running_app, acme, ANN)
    mine = f"/me/events/{event['id']}"
    before = (await ann.get(mine)).json()
    assert (before["attended"], before["check_in_open"]) == (False, True)
    assert code not in str(before)

    url = f"{mine}/check-in"
    assert (await ann.post(url, json={"code": "WRONG1"})).status_code == 422
    typed = f" {code[:3].lower()}-{code[3:]} "
    assert (await ann.post(url, json={"code": typed})).json()["attended"] is True
    assert (await ann.post(url, json={"code": code})).status_code == 200
    assert await Attendance.count() == 1

    replaced = await admin.post(f"/events/{event['id']}/check-in-code", params={"replace": True})
    assert replaced.json()["code"] != code
    assert (await ann.post(url, json={"code": code})).status_code == 422


async def test_codes_cannot_be_guessed(
    running_app: FastAPI, admin: Browser, acme: Org, people: dict[str, User]
) -> None:
    event = await started(admin)
    code = await code_of(admin, event)
    ann = await sign_in(running_app, acme, ANN)
    url = f"/me/events/{event['id']}/check-in"
    for _ in range(10):
        assert (await ann.post(url, json={"code": "WRONG1"})).status_code == 422
    assert (await ann.post(url, json={"code": code})).status_code == 429


async def test_check_in_is_open_only_around_the_event(
    running_app: FastAPI, admin: Browser, acme: Org, people: dict[str, User]
) -> None:
    event = await publish(admin, days=1, online_url="https://meet.example.com/x")
    code = await code_of(admin, event)
    ann = await sign_in(running_app, acme, ANN)
    url = f"/me/events/{event['id']}"
    mark = {"user_id": str(people[ANN].id), "attended": True}
    assert (await ann.post(f"{url}/check-in", json={"code": code})).status_code == 409
    assert (await ann.post(f"{url}/join")).status_code == 409
    assert (await admin.put(f"/events/{event['id']}/attendance", json=mark)).status_code == 409

    # Half an hour after the end. The event is completed, but people can still check in.
    await pass_time(DAY * 26.5 / 24)
    assert await complete_ended_events() == 1
    assert (await ann.post(f"{url}/check-in", json={"code": code})).status_code == 200

    await pass_time(DAY)
    assert (await ann.post(f"{url}/check-in", json={"code": code})).status_code == 409
    # Managers can still correct the list.
    mark["attended"] = False
    assert (await admin.put(f"/events/{event['id']}/attendance", json=mark)).status_code == 204
    assert await Attendance.count() == 0


async def test_opening_the_online_link_counts(
    running_app: FastAPI, admin: Browser, acme: Org, people: dict[str, User]
) -> None:
    on_site = await publish(admin, days=1)
    online = await started(admin, online_url="https://meet.example.com/x")
    ann = await sign_in(running_app, acme, ANN)
    assert (await ann.post(f"/me/events/{on_site['id']}/join")).status_code == 409
    assert (await ann.post(f"/me/events/{online['id']}/join")).json()["attended"] is True


async def test_the_attendance_list(admin: Browser, globex: Org, people: dict[str, User]) -> None:
    event = await started(admin)
    url = f"/events/{event['id']}/attendance"
    await answer(event, people[ANN], Response.GOING)
    await answer(event, people[BEN], Response.DECLINED)
    page = (await admin.get(url)).json()
    assert [item["email"] for item in page["items"]] == [ANN]

    [found] = (await admin.get(url, params={"search": "CAL"})).json()["items"]
    assert found["response"] is None
    for user_id in (found["user_id"], str(people[ANN].id)):
        body = {"user_id": user_id, "attended": True}
        assert (await admin.put(url, json=body)).status_code == 204
    page = (await admin.get(url)).json()
    assert [item["email"] for item in page["items"]] == [ANN, CAL]
    assert (page["attended"], page["going"], page["walk_ins"]) == (2, 1, 1)
    assert page["items"][1]["method"] == "manual"

    stranger = await make_user(globex, Role.EMPLOYEE, "stranger@example.com")
    body = {"user_id": str(stranger.id), "attended": True}
    assert (await admin.put(url, json=body)).status_code == 404


@pytest.mark.parametrize(
    "text",
    [
        "Name,Email\nAnn,ANN@example.com\nBen, ben@example.com \n,who@example.com\n"
        "Ann,ann@example.com",
        "﻿Name;E-mail\r\nAnn;ann@example.com\r\nBen;ben@example.com\r\nWho;who@example.com\r\n",
        'Worker_ID\tName\nW1\t"Ann, A"\nW2\tBen\nwho@example.com\t\n\n',
    ],
)
async def test_import(admin: Browser, people: dict[str, User], text: str) -> None:
    await change(people[ANN], external_id="W1")
    await change(people[BEN], external_id="W2")
    event = await started(admin)
    url = f"/events/{event['id']}/attendance/import"
    first = (await admin.post(url, json={"csv": text})).json()
    assert first == {
        "added": 2,
        "already": 0,
        "unknown_count": 1,
        "unknown": ["who@example.com"],
    }
    again = (await admin.post(url, json={"csv": text})).json()
    assert (again["added"], again["already"]) == (0, 2)


@pytest.mark.parametrize("text", ["", "Name\nAnn", "ann@example.com\nben@example.com"])
async def test_import_needs_a_known_column(
    admin: Browser, people: dict[str, User], text: str
) -> None:
    event = await started(admin)
    response = await admin.post(f"/events/{event['id']}/attendance/import", json={"csv": text})
    assert response.status_code == 422
    assert "Email or Worker_ID" in response.json()["detail"]


async def test_drafts_and_cancelled_events_have_no_attendance(
    admin: Browser, people: dict[str, User]
) -> None:
    event = await started(admin)
    await admin.post(f"/events/{event['id']}/cancel", json={"version": 2})
    url = f"/events/{event['id']}"
    body = {"user_id": str(people[ANN].id), "attended": True}
    assert (await admin.put(f"{url}/attendance", json=body)).status_code == 409
    assert (await admin.post(f"{url}/check-in-code")).status_code == 409
