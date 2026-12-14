"""Reads workers from a Workday custom report exposed as a web service (RaaS).

The report's columns are described in docs/workday-setup.md.
"""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any
from urllib.parse import urlsplit

import ijson
from email_validator import EmailNotValidError, validate_email
from httpx2 import URL, AsyncClient, HTTPError, Response, Timeout

from app.api.types import TIMEZONES
from app.connectors.base import ConnectionResult, ConnectorError, RowProblem, WorkerRecord
from app.core.config import Settings

REQUIRED = ("Worker_ID", "Email", "Full_Name", "Active_Status")
ATTEMPTS = 4
MAX_WAIT_SECONDS = 60
MAX_TEXT = 200
MAX_VALUES = 200
# Large reports can take minutes to produce their first byte.
REPORT_TIMEOUT = Timeout(30, read=300)
TRUE = {"1", "true", "yes", "y", "active"}
FALSE = {"0", "false", "no", "n", "inactive", "terminated"}


def check_url(settings: Settings, url: str) -> None:
    """Only let organizations point us at Workday, never at our own network."""
    parts = urlsplit(url)
    host = (parts.hostname or "").lower()
    if parts.username or parts.password or parts.fragment:
        raise ValueError("The address must not contain credentials or a fragment")
    if not settings.is_production and host in settings.workday_mock_hosts:
        return
    if parts.scheme != "https" or parts.port not in (None, 443):
        raise ValueError("The address must use https")
    if not host.endswith(tuple(f".{domain}" for domain in settings.workday_domains)):
        raise ValueError(f"The address must be on {' or '.join(settings.workday_domains)}")


@dataclass(frozen=True)
class WorkdayConfig:
    token_url: str
    report_url: str
    client_id: str
    client_secret: str = field(repr=False)
    refresh_token: str = field(repr=False)


class _Reader:
    """Gives ijson the async read() it expects."""

    def __init__(self, response: Response) -> None:
        self.chunks = response.aiter_bytes()

    async def read(self, size: int = -1) -> bytes:
        if size == 0:
            return b""
        return await anext(self.chunks, b"")


class WorkdayRaasConnector:
    def __init__(self, http: AsyncClient, settings: Settings, config: WorkdayConfig) -> None:
        for url in (config.token_url, config.report_url):
            try:
                check_url(settings, url)
            except ValueError as exc:
                raise ConnectorError(str(exc)) from exc
        self.http = http
        self.config = config
        self.access_token: str | None = None

    async def test_connection(self) -> ConnectionResult:
        try:
            async for row in self._rows(None):
                columns = row if isinstance(row, dict) else {}
                missing = [name for name in REQUIRED if name not in columns]
                if missing:
                    return ConnectionResult(
                        ok=False,
                        message="Connected, but the report lacks required columns",
                        missing_columns=missing,
                    )
                return ConnectionResult(ok=True, message="Connected. The report looks right.")
        except ConnectorError as exc:
            return ConnectionResult(ok=False, message=str(exc))
        return ConnectionResult(
            ok=False,
            message="Connected, but the report has no rows. Check that it is shared with the "
            "integration user and that its filters return workers.",
        )

    async def fetch_workers(
        self, updated_since: datetime | None
    ) -> AsyncIterator[WorkerRecord | RowProblem]:
        number = 0
        async for row in self._rows(updated_since):
            number += 1
            yield parse_row(number, row)

    async def _rows(self, updated_since: datetime | None) -> AsyncIterator[Any]:
        params = {"format": "json"}
        if updated_since is not None:
            params["Updated_Since"] = updated_since.isoformat()
        async with self._open_report(params) as response:
            try:
                async for row in ijson.items_async(_Reader(response), "Report_Entry.item"):
                    yield row
            except ijson.JSONError as exc:
                # Also what a connection cut off half way looks like.
                raise ConnectorError(
                    "The report is not complete, valid JSON", retryable=True
                ) from exc
            except HTTPError as exc:
                raise ConnectorError("The report download was interrupted", retryable=True) from exc

    @asynccontextmanager
    async def _open_report(self, params: dict[str, str]) -> AsyncIterator[Response]:
        # Keeps any prompts already in the address the customer pasted.
        url = URL(self.config.report_url).copy_merge_params(params)
        renewed = False
        attempt = 1
        while True:
            if self.access_token is None:
                self.access_token = await self._fetch_token()
            request = self.http.build_request(
                "GET",
                url,
                headers={"Authorization": f"Bearer {self.access_token}"},
                timeout=REPORT_TIMEOUT,
            )
            try:
                response = await self.http.send(request, stream=True, follow_redirects=False)
            except HTTPError as exc:
                await self._pause(attempt, None, "Workday could not be reached", exc)
                attempt += 1
                continue
            try:
                status = response.status_code
                if status == 200:
                    yield response
                    return
                if status == 401 and not renewed:
                    self.access_token, renewed = None, True
                    continue
                if status == 429 or status >= 500:
                    reason = f"Workday is not available (HTTP {status})"
                    await self._pause(attempt, response, reason)
                    attempt += 1
                    continue
                raise ConnectorError(_explain_report_error(status))
            finally:
                await response.aclose()

    async def _fetch_token(self) -> str:
        config = self.config
        attempt = 1
        while True:
            try:
                response = await self.http.post(
                    config.token_url,
                    data={"grant_type": "refresh_token", "refresh_token": config.refresh_token},
                    auth=(config.client_id, config.client_secret),
                    follow_redirects=False,
                )
            except HTTPError as exc:
                await self._pause(attempt, None, "Workday could not be reached", exc)
                attempt += 1
                continue
            if response.status_code == 429 or response.status_code >= 500:
                reason = f"Workday sign-in is not available (HTTP {response.status_code})"
                await self._pause(attempt, response, reason)
                attempt += 1
                continue
            if response.status_code != 200:
                raise ConnectorError(
                    "Workday rejected the credentials. Check the client ID, client secret and "
                    "refresh token."
                )
            try:
                token = response.json()["access_token"]
            except (ValueError, KeyError, TypeError) as exc:
                raise ConnectorError("The token address did not return an access token") from exc
            return str(token)

    async def _pause(
        self, attempt: int, response: Response | None, reason: str, cause: Exception | None = None
    ) -> None:
        if attempt >= ATTEMPTS:
            raise ConnectorError(reason, retryable=True) from cause
        wait = float(2 ** (attempt - 1))
        retry_after = response.headers.get("Retry-After", "") if response else ""
        if retry_after.isdigit():
            wait = float(retry_after)
        await asyncio.sleep(min(wait, MAX_WAIT_SECONDS))


def _explain_report_error(status: int) -> str:
    if status in (401, 403):
        return "The integration user may not run the report. Share it with that user in Workday."
    if status == 404:
        return "The report was not found. Check its address."
    return f"Workday refused the report request (HTTP {status})"


def parse_row(number: int, row: Any) -> WorkerRecord | RowProblem:
    if not isinstance(row, dict):
        return RowProblem(number, None, "The row is not an object")
    external_id = _text(row.get("Worker_ID"))
    if external_id is None:
        return RowProblem(number, None, "Worker_ID is empty")
    try:
        name = _text(row.get("Full_Name"))
        if name is None:
            raise ValueError("Full_Name is empty")
        timezone = _text(row.get("Time_Zone"))
        return WorkerRecord(
            external_id=external_id,
            email=_email(row.get("Email")),
            name=name,
            active=_flag(row.get("Active_Status")),
            department=_text(row.get("Department")),
            location=_text(row.get("Location")),
            job_title=_text(row.get("Job_Title")),
            timezone=timezone if timezone in TIMEZONES else None,
            locale=_text(row.get("Locale")),
            skills=_values(row.get("Skills")),
            interests=_values(row.get("Interests")),
            groups=_values(row.get("Groups")),
        )
    except ValueError as exc:
        return RowProblem(number, external_id, str(exc))


def _text(value: Any) -> str | None:
    if value is None or isinstance(value, (dict, list)):
        return None
    return " ".join(str(value).split())[:MAX_TEXT] or None


def _email(value: Any) -> str:
    text = _text(value)
    if text is None:
        raise ValueError("Email is empty")
    try:
        validate_email(text, check_deliverability=False)
    except EmailNotValidError as exc:
        raise ValueError("Email is not valid") from exc
    return text.lower()


def _flag(value: Any) -> bool:
    text = (_text(value) or "").lower()
    if text in TRUE:
        return True
    if text in FALSE:
        return False
    # Guessing here could deactivate someone by mistake.
    raise ValueError("Active_Status must be 1 or 0")


def _values(value: Any) -> list[str]:
    """Read 'A; B', ['A', 'B'] or [{'Skill': 'A'}, {'Skill': 'B'}]."""
    items: list[Any]
    if isinstance(value, str):
        items = value.split(";")
    elif isinstance(value, list):
        items = [next(iter(i.values()), None) if isinstance(i, dict) else i for i in value]
    else:
        items = []
    unique = {text.casefold(): text for item in items if (text := _text(item))}
    return list(unique.values())[:MAX_VALUES]
