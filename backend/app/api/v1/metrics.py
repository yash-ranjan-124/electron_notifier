"""Figures for a monitoring system, in the Prometheus text format."""

import hmac
from datetime import timedelta

from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import PlainTextResponse

from app.api.deps import ResourcesDep
from app.api.http import REQUESTS
from app.core.resources import Resources
from app.models.base import utcnow
from app.models.job import Job, JobStatus
from app.models.notification import Delivery, DeliveryStatus
from app.models.workday import SyncRun, SyncStatus
from app.services.alerts import HEARTBEAT_KEY

router = APIRouter(tags=["metrics"])


async def _lines(resources: Resources) -> list[str]:
    now = utcnow()
    day = now - timedelta(days=1)
    lines = [
        f'event_notifier_jobs{{status="{state.value}"}} '
        f"{await Job.find({'status': state.value}).count()}"
        for state in (JobStatus.PENDING, JobStatus.RUNNING, JobStatus.FAILED)
    ]
    due = (
        await Job.find({"status": JobStatus.PENDING.value, "run_at": {"$lte": now}})
        .sort("run_at")
        .first_or_none()
    )
    waiting = (now - due.run_at).total_seconds() if due else 0
    failed = await Delivery.find(
        {"status": DeliveryStatus.FAILED.value, "finished_at": {"$gte": day}}
    ).count()
    syncs = await SyncRun.find(
        {"status": SyncStatus.FAILED.value, "started_at": {"$gte": day}}
    ).count()
    beat = await resources.redis.get(HEARTBEAT_KEY)
    age = now.timestamp() - float(beat) if beat else -1
    lines += [
        f"event_notifier_oldest_due_job_seconds {waiting:.0f}",
        f"event_notifier_deliveries_failed_day {failed}",
        f"event_notifier_syncs_failed_day {syncs}",
        f"event_notifier_worker_heartbeat_age_seconds {age:.0f}",
    ]
    lines += [
        f'event_notifier_http_requests_total{{method="{method}",route="{route}",status="{code}"}} '
        f"{count}"
        for (method, route, code), count in sorted(REQUESTS.items())
    ]
    return lines


@router.get("/metrics")
async def metrics(request: Request, resources: ResourcesDep) -> PlainTextResponse:
    token = resources.settings.metrics_token.get_secret_value()
    if not token:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "Not Found")
    sent = request.headers.get("Authorization", "")
    if not hmac.compare_digest(sent.encode(), f"Bearer {token}".encode()):
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Sign in to continue")
    return PlainTextResponse("\n".join(await _lines(resources)) + "\n")
