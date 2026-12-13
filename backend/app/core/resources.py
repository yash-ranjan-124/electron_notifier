"""Connections shared by the API and worker processes."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from typing import Any

from pymongo import AsyncMongoClient
from redis.asyncio import Redis

from app.core.config import Settings

logger = logging.getLogger(__name__)

CHECK_TIMEOUT_SECONDS = 2


class Resources:
    def __init__(self, settings: Settings) -> None:
        self.mongo: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(
            settings.mongo_url, tz_aware=True, serverSelectionTimeoutMS=5000
        )
        self.db = self.mongo[settings.mongo_database]
        self.redis: Redis = Redis.from_url(settings.redis_url)

    async def check(self) -> dict[str, bool]:
        """Report which dependencies are reachable."""
        mongo_ok, redis_ok = await asyncio.gather(
            _reachable("mongodb", self.mongo.admin.command("ping")),
            _reachable("redis", self.redis.ping()),
        )
        return {"mongodb": mongo_ok, "redis": redis_ok}

    async def close(self) -> None:
        await self.redis.aclose()
        await self.mongo.close()


async def _reachable(name: str, ping: Awaitable[Any]) -> bool:
    try:
        async with asyncio.timeout(CHECK_TIMEOUT_SECONDS):
            await ping
    except Exception as exc:
        logger.warning("%s is unreachable: %s", name, type(exc).__name__)
        return False
    return True


@asynccontextmanager
async def open_resources(settings: Settings) -> AsyncIterator[Resources]:
    resources = Resources(settings)
    try:
        yield resources
    finally:
        await resources.close()
