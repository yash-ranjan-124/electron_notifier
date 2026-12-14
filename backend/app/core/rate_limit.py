from fastapi import HTTPException, status
from redis.asyncio import Redis

WINDOW_SECONDS = 15 * 60


async def limit(redis: Redis, key: str, maximum: int, window: int = WINDOW_SECONDS) -> None:
    """Count an attempt and raise 429 once there are too many in the window."""
    name = f"rate:{key}"
    async with redis.pipeline(transaction=True) as pipe:
        pipe.incr(name)
        pipe.expire(name, window, nx=True)
        pipe.ttl(name)
        count, _, ttl = await pipe.execute()
    if count > maximum:
        raise HTTPException(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "Too many attempts. Try again later.",
            headers={"Retry-After": str(max(ttl, 1))},
        )
