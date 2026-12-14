"""Tells open browser tabs that something changed, over Socket.IO.

Messages carry no content: the tab fetches it through the API, which checks access.
Redis passes them between processes, so the worker can reach tabs connected to any API process.
"""

import logging
from collections.abc import Iterable
from typing import Any, Protocol

import socketio
from beanie import PydanticObjectId

from app.core.config import Settings

logger = logging.getLogger(__name__)


def user_room(user_id: PydanticObjectId) -> str:
    return f"user:{user_id}"


def redis_manager(settings: Settings, *, write_only: bool) -> Any:
    channel = f"live:{settings.mongo_database}"
    return socketio.AsyncRedisManager(settings.redis_url, channel=channel, write_only=write_only)


class Live(Protocol):
    async def changed(self, user_ids: Iterable[PydanticObjectId]) -> None: ...

    async def close(self) -> None: ...


class RedisLive:
    def __init__(self, settings: Settings) -> None:
        self.manager = redis_manager(settings, write_only=True)

    async def changed(self, user_ids: Iterable[PydanticObjectId]) -> None:
        """Best effort: tabs also check for news on their own."""
        try:
            await self.manager.emit("changed", None, room=[user_room(i) for i in user_ids])
        except Exception:
            logger.exception("Could not signal open tabs")

    async def close(self) -> None:
        if self.manager.redis is not None:
            await self.manager.redis.aclose()
