"""Background worker entry point: python -m app.worker

Runs queued jobs (Workday syncs and notifications), starts scheduled syncs, marks ended
events as completed and prepares recommendations.
"""

import asyncio
import logging
from datetime import timedelta

from app.core.config import get_settings
from app.core.jobs import Handler, run_forever
from app.core.logs import setup_logging
from app.core.resources import Resources, open_resources
from app.models.base import utcnow
from app.recommender.vectors import prepare_forever
from app.services.alerts import HEARTBEAT_KEY, send_alerts
from app.services.events import complete_ended_events
from app.services.notifications import DELIVER_JOB, FANOUT_JOB, handle_deliver, handle_fanout
from app.services.privacy import apply_retention
from app.services.sync import JOB_TYPE as SYNC_JOB
from app.services.sync import handle_sync_job, schedule_due_syncs

logger = logging.getLogger(__name__)

RETRY_SECONDS = 3
TICK_SECONDS = 60
RETENTION_EVERY = timedelta(days=1)
PARALLEL_JOBS = 8

HANDLERS: dict[str, Handler] = {
    SYNC_JOB: handle_sync_job,
    FANOUT_JOB: handle_fanout,
    DELIVER_JOB: handle_deliver,
}


async def tick(resources: Resources) -> None:
    if count := await complete_ended_events():
        logger.info("Marked %d events as completed", count)
    await schedule_due_syncs()
    now = utcnow()
    await resources.redis.set(HEARTBEAT_KEY, str(now.timestamp()))
    await send_alerts(resources, now)
    seconds = int(RETENTION_EVERY.total_seconds())
    if await resources.redis.set("retention:ran", "1", nx=True, ex=seconds):
        await apply_retention(now)


async def tick_forever(resources: Resources) -> None:
    while True:
        try:
            await tick(resources)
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
            group.create_task(tick_forever(resources))
            group.create_task(prepare_forever(resources, TICK_SECONDS))
            for _ in range(PARALLEL_JOBS):
                group.create_task(run_forever(resources, HANDLERS))


if __name__ == "__main__":
    setup_logging(get_settings().log_format)
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        logger.info("Worker stopped")
