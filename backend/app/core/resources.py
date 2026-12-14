"""Connections shared by the API and worker processes."""

import asyncio
import logging
from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from typing import Any

from beanie import init_beanie
from httpx2 import AsyncClient
from pymongo import AsyncMongoClient
from redis.asyncio import Redis

from app.channels.email import Mailer, SmtpMailer
from app.channels.web_push import Pusher, WebPusher
from app.core.ai import Ai, OllamaAi
from app.core.config import Settings
from app.core.live import Live, RedisLive
from app.models import DOCUMENT_MODELS

logger = logging.getLogger(__name__)

CHECK_TIMEOUT_SECONDS = 2


class Resources:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.mongo: AsyncMongoClient[dict[str, Any]] = AsyncMongoClient(
            settings.mongo_url, tz_aware=True, serverSelectionTimeoutMS=5000
        )
        self.db = self.mongo[settings.mongo_database]
        self.redis: Redis = Redis.from_url(settings.redis_url)
        self.mailer: Mailer = SmtpMailer(settings)
        self.http = AsyncClient(timeout=30)
        self.pusher: Pusher = WebPusher(settings, self.http)
        self.live: Live = RedisLive(settings)
        self.ai: Ai = OllamaAi(settings, self.http)

    async def init_models(self) -> None:
        """Bind the document models to this database and create their indexes."""
        await init_beanie(database=self.db, document_models=DOCUMENT_MODELS)

    async def check(self) -> dict[str, bool]:
        """Report which dependencies are reachable."""
        mongo_ok, redis_ok = await asyncio.gather(
            _reachable("mongodb", self.mongo.admin.command("ping")),
            _reachable("redis", self.redis.ping()),
        )
        return {"mongodb": mongo_ok, "redis": redis_ok}

    async def close(self) -> None:
        await self.live.close()
        await self.http.aclose()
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
