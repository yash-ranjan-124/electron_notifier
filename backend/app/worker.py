"""Background worker entry point: python -m app.worker

Runs queued jobs (Workday syncs and notifications), starts scheduled syncs, marks ended
events as completed and prepares recommendations.
"""

import asyncio
import logging

from app.core.config import get_settings
from app.core.jobs import Handler, run_forever
from app.core.resources import open_resources
from app.recommender.vectors import prepare_forever
from app.services.events import complete_ended_events
from app.services.notifications import DELIVER_JOB, FANOUT_JOB, handle_deliver, handle_fanout
from app.services.sync import JOB_TYPE as SYNC_JOB
from app.services.sync import handle_sync_job, schedule_due_syncs

logger = logging.getLogger(__name__)

RETRY_SECONDS = 3
TICK_SECONDS = 60
PARALLEL_JOBS = 8

HANDLERS: dict[str, Handler] = {
    SYNC_JOB: handle_sync_job,
    FANOUT_JOB: handle_fanout,
    DELIVER_JOB: handle_deliver,
}


async def tick() -> None:
    if count := await complete_ended_events():
        logger.info("Marked %d events as completed", count)
    await schedule_due_syncs()


async def tick_forever() -> None:
    while True:
        try:
            await tick()
        except Exception:
            logger.exception("Scheduled work failed")
        await asyncio.sleep(TICK_SECONDS)


async def run() -> None:
    async with open_resources(get_settings()) as resources:
        while not all((await resources.check()).values()):  # noqa: ASYNC110 - external services
            await asyncio.sleep(RETRY_SECONDS)
        await resources.init_models()
        logger.info("Worker ready")
        async with asyncio.TaskGroup() as group:
            group.create_task(tick_forever())
            group.create_task(prepare_forever(resources, TICK_SECONDS))
            for _ in range(PARALLEL_JOBS):
                group.create_task(run_forever(resources, HANDLERS))


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        logger.info("Worker stopped")
