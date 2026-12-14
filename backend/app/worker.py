"""Background worker entry point: python -m app.worker

For now it marks ended events as completed. The job runner arrives in Phase 2.
"""

import asyncio
import logging

from app.core.config import get_settings
from app.core.resources import open_resources
from app.services.events import complete_ended_events

logger = logging.getLogger(__name__)

RETRY_SECONDS = 3
TICK_SECONDS = 60


async def run() -> None:
    async with open_resources(get_settings()) as resources:
        while not all((await resources.check()).values()):  # noqa: ASYNC110 - external services
            await asyncio.sleep(RETRY_SECONDS)
        await resources.init_models()
        logger.info("Worker ready")
        while True:
            try:
                if count := await complete_ended_events():
                    logger.info("Marked %d events as completed", count)
            except Exception:
                logger.exception("Could not complete ended events")
            await asyncio.sleep(TICK_SECONDS)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        logger.info("Worker stopped")
