"""Publishes one event to many employees and times it, against a running API and worker.

    python -m scripts.load_test --url http://localhost:5173 --people 10000

Creates an organization with made-up people and deletes it afterwards. It sends one email
each, so point the server at a test mail server. Refuses to run in production.
"""

import argparse
import asyncio
import secrets
import sys
import time
from typing import Any

from httpx2 import AsyncClient

from app.core.config import get_settings
from app.core.resources import open_resources
from app.core.security import hash_password
from app.models.tag import Tag, TagKind
from app.models.user import Role, User
from app.services.organizations import create_organization
from app.services.privacy import delete_organization

LIMIT_SECONDS = 30 * 60


async def run(url: str, people: int, keep: bool) -> None:
    settings = get_settings()
    if settings.is_production:
        sys.exit("The load test creates fake people and is disabled in production.")
    slug = f"loadtest-{secrets.token_hex(3)}"
    password = secrets.token_urlsafe(16)

    async with open_resources(settings) as resources:
        await resources.init_models()
        org, _ = await create_organization(
            resources.mongo,
            name="Load Test",
            slug=slug,
            timezone="UTC",
            admin_name="Load Admin",
            admin_email="admin@load.example",
            password_hash=await hash_password(password),
        )
        try:
            tag = Tag(org_id=org.oid, kind=TagKind.SKILL, name="Python", keys=["python"])
            await tag.insert()
            for start in range(0, people, 1000):
                await User.insert_many(
                    [
                        User(
                            org_id=org.oid,
                            name=f"Person {i}",
                            email=f"person{i}@load.example",
                            role=Role.EMPLOYEE,
                            workday_tags=[tag.oid],
                        )
                        for i in range(start, min(start + 1000, people))
                    ]
                )
            account = {"organization": slug, "email": "admin@load.example", "password": password}
            await _publish(url, account, people)
        finally:
            if not keep:
                await delete_organization(org)


async def _publish(url: str, account: dict[str, str], people: int) -> None:
    async with AsyncClient(base_url=f"{url.rstrip('/')}/api/v1", timeout=120) as client:
        (await client.post("/auth/login", json=account)).raise_for_status()

        async def call(method: str, path: str, **body: object) -> tuple[dict[str, Any], float]:
            headers = {"X-CSRF-Token": client.cookies.get("csrf_token") or ""}
            started = time.monotonic()
            response = await client.request(method, path, json=body or None, headers=headers)
            if response.status_code == 401:  # the access cookie lasts 15 minutes
                (await client.post("/auth/refresh", headers=headers)).raise_for_status()
                return await call(method, path, **body)
            response.raise_for_status()
            return response.json(), time.monotonic() - started

        event = {
            "title": "Load test",
            "tags": ["Python"],
            "venue": "Room 1",
            "starts_at_local": "2099-07-15T18:00",
            "ends_at_local": "2099-07-15T20:00",
            "timezone": "UTC",
            "reminder_minutes": [1440],
        }
        created, _ = await call("POST", "/events", **event)
        preview, seconds = await call(
            "POST", "/events/audience-preview", tags=["Python"], audience={"mode": "matching"}
        )
        print(f"audience preview: {preview['count']} people in {seconds:.2f} s")

        started = time.monotonic()
        _, seconds = await call("POST", f"/events/{created['id']}/publish", version=1)
        print(f"publish request:  {seconds:.2f} s")

        announced_at = None
        slowest = 0.0
        while True:
            activity, seconds = await call("GET", f"/events/{created['id']}/activity")
            slowest = max(slowest, seconds)
            email = activity["deliveries"]["email"]
            elapsed = time.monotonic() - started
            done = email["sent"] + email["failed"] + email["skipped"]
            if announced_at is None and activity["announced"] >= people:
                announced_at = elapsed
                print(f"in-app notices:   all {people} after {elapsed:.1f} s")
            if done >= people:
                break
            if elapsed > LIMIT_SECONDS:
                sys.exit(f"Gave up: {done} of {people} emails after {elapsed:.0f} s")
            await asyncio.sleep(2)
        rate = people / elapsed
        print(
            f"emails:           {email['sent']} sent, {email['failed']} failed, "
            f"{email['skipped']} skipped after {elapsed:.1f} s ({rate:.0f} a second)"
        )
        print(f"slowest request while sending: {slowest:.2f} s")


def main() -> None:
    parser = argparse.ArgumentParser(prog="scripts.load_test")
    parser.add_argument("--url", default=get_settings().app_url)
    parser.add_argument("--people", type=int, default=10_000)
    parser.add_argument("--keep", action="store_true", help="do not delete the organization")
    args = parser.parse_args()
    asyncio.run(run(args.url, args.people, args.keep))


if __name__ == "__main__":
    main()
