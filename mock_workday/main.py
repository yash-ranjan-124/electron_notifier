"""Stand-in for a Workday tenant, for development and tests only.

Serves an OAuth token endpoint and one custom report (RaaS), shaped like
docs/workday-setup.md describes. The /mock endpoints change the data or make
the next requests fail.
"""

import random
import secrets
import time
from base64 import b64decode
from datetime import UTC, datetime
from typing import Annotated, Any
from urllib.parse import parse_qs

from fastapi import FastAPI, Header, HTTPException, Request, Response
from pydantic import BaseModel

CLIENT_ID = "mock-client"
CLIENT_SECRET = "mock-secret"
REFRESH_TOKEN = "mock-refresh-token"
TOKEN_SECONDS = 3600
WORKER_COUNT = 500

FIRST = "Aarav Maya Liam Sofia Noah Priya Omar Chen Elena Kofi Yuki Ines Ravi Anna Zoe".split()
LAST = "Sharma Garcia Smith Okafor Tanaka Novak Khan Silva Martin Larsen Mensah Rossi Patel".split()
OFFICES = [
    ("Bengaluru", "Asia/Kolkata", "en_IN"),
    ("London", "Europe/London", "en_GB"),
    ("New York", "America/New_York", "en_US"),
    ("Berlin", "Europe/Berlin", "de_DE"),
]
DEPARTMENTS: dict[str, tuple[str, list[str]]] = {
    "Engineering": (
        "Software Engineer",
        "Python,JavaScript,JS,React,Security".split(","),
    ),
    "Data": ("Data Analyst", "Python,SQL,Machine Learning,Statistics,Power BI".split(",")),
    "Marketing": ("Marketing Manager", "Copywriting,SEO,Branding,Public Speaking".split(",")),
    "People": ("HR Partner", "Coaching,Recruiting,Public Speaking,Employment Law".split(",")),
    "Finance": ("Accountant", "Excel,Forecasting,SQL,Audit".split(",")),
}
INTERESTS = "Running,Photography,Cooking,Chess,Hiking,Music,Volunteering,Gaming,Yoga".split(",")
GROUPS = "Women in Tech,Green Team,New Parents,Toastmasters,Mentors".split(",")


def make_workers() -> list[dict[str, Any]]:
    rng = random.Random(42)
    workers = []
    for number in range(1, WORKER_COUNT + 1):
        first, last = rng.choice(FIRST), rng.choice(LAST)
        city, zone, locale = rng.choice(OFFICES)
        department = rng.choice(list(DEPARTMENTS))
        title, skills = DEPARTMENTS[department]
        workers.append(
            {
                "Worker_ID": f"W{number:05}",
                "Email": f"{first}.{last}.{number}@example.com".lower(),
                "Full_Name": f"{first} {last}",
                "Active_Status": "1",
                "Department": department,
                "Location": city,
                "Job_Title": title,
                # Workday returns multi-value fields either as text or as nested rows.
                "Skills": "; ".join(rng.sample(skills, rng.randint(1, 3))),
                "Interests": [{"Interest": i} for i in rng.sample(INTERESTS, rng.randint(0, 3))],
                "Groups": "; ".join(rng.sample(GROUPS, rng.choice([0, 0, 1, 2]))),
                "Time_Zone": zone,
                "Locale": locale,
                "Last_Updated": "2026-01-01T00:00:00+00:00",
            }
        )
    return workers


class Faults(BaseModel):
    """How many of the next requests fail, and what is wrong with the data."""

    expire_tokens: bool = False
    rate_limited: int = 0
    server_errors: int = 0
    malformed_rows: int = 0
    truncate: bool = False


class State:
    def __init__(self) -> None:
        self.workers = make_workers()
        self.tokens: dict[str, float] = {}
        self.faults = Faults()


app = FastAPI(title="Mock Workday")
state = State()


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/ccx/oauth2/{tenant}/token")
async def token(request: Request, authorization: Annotated[str, Header()] = "") -> dict[str, Any]:
    form = parse_qs((await request.body()).decode())
    try:
        credentials = b64decode(authorization.removeprefix("Basic ")).decode()
    except ValueError:
        credentials = ""
    if credentials != f"{CLIENT_ID}:{CLIENT_SECRET}":
        raise HTTPException(401, "invalid_client")
    if form.get("grant_type") != ["refresh_token"] or form.get("refresh_token") != [REFRESH_TOKEN]:
        raise HTTPException(400, "invalid_grant")
    access_token = secrets.token_urlsafe(24)
    state.tokens[access_token] = time.monotonic() + TOKEN_SECONDS
    return {"access_token": access_token, "token_type": "Bearer", "expires_in": TOKEN_SECONDS}


@app.get("/ccx/service/customreport2/{tenant}/{owner}/{report}")
async def report(
    format: str = "xml",
    Updated_Since: str | None = None,
    authorization: Annotated[str, Header()] = "",
) -> Response:
    faults = state.faults
    if faults.expire_tokens:
        state.tokens.clear()
        faults.expire_tokens = False
    if state.tokens.get(authorization.removeprefix("Bearer "), 0) < time.monotonic():
        raise HTTPException(401, "invalid access token")
    if faults.rate_limited:
        faults.rate_limited -= 1
        raise HTTPException(429, "slow down", headers={"Retry-After": "0"})
    if faults.server_errors:
        faults.server_errors -= 1
        raise HTTPException(503, "maintenance")
    if format != "json":
        raise HTTPException(400, "only format=json is mocked")

    rows = state.workers
    if Updated_Since:
        since = datetime.fromisoformat(Updated_Since)
        rows = [w for w in rows if datetime.fromisoformat(w["Last_Updated"]) >= since]
    rows = [
        {**worker, "Email": "not-an-email"} if index < faults.malformed_rows else worker
        for index, worker in enumerate(rows)
    ]
    body = Report(Report_Entry=rows).model_dump_json()
    return Response(
        body[: len(body) // 2] if faults.truncate else body, media_type="application/json"
    )


class Report(BaseModel):
    Report_Entry: list[dict[str, Any]]


@app.post("/mock/reset")
async def reset() -> None:
    state.__init__()  # type: ignore[misc]


@app.post("/mock/faults")
async def set_faults(faults: Faults) -> None:
    state.faults = faults


@app.patch("/mock/workers/{worker_id}")
async def change_worker(worker_id: str, changes: dict[str, Any]) -> dict[str, Any]:
    for worker in state.workers:
        if worker["Worker_ID"] == worker_id:
            worker.update(changes, Last_Updated=datetime.now(UTC).isoformat())
            return worker
    raise HTTPException(404, "no such worker")


@app.delete("/mock/workers")
async def remove_workers(count: int) -> int:
    """Drop the last workers from the report, as when people leave."""
    del state.workers[len(state.workers) - count :]
    return len(state.workers)
