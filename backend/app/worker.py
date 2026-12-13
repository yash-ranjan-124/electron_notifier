"""Background worker entry point: python -m app.worker

For now it only waits for its dependencies. The job runner arrives in Phase 2.
"""

import asyncio
import logging

from app.core.config import get_settings
from app.core.resources import open_resources

logger = logging.getLogger(__name__)

RETRY_SECONDS = 3


async def run() -> None:
    async with open_resources(get_settings()) as resources:
        while not all((await resources.check()).values()):  # noqa: ASYNC110 - polling external services
            await asyncio.sleep(RETRY_SECONDS)
        logger.info("Worker ready; no job handlers registered yet")
        await asyncio.Event().wait()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        logger.info("Worker stopped")
