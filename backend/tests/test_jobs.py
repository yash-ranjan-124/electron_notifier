import asyncio
from datetime import timedelta

import pytest

from app.core import jobs
from app.core.resources import Resources
from app.models.base import utcnow
from app.models.job import Job, JobStatus
from tests.conftest import Org

pytestmark = pytest.mark.integration


async def the_job() -> Job:
    job = await Job.find_one()
    assert job is not None
    return job


async def do_nothing(_: Resources, job: Job) -> None: ...


async def test_a_due_job_runs_once(resources: Resources, acme: Org) -> None:
    ran: list[object] = []

    async def handler(_: Resources, job: Job) -> None:
        ran.append(job.payload["n"])

    await jobs.enqueue(acme.organization.oid, "test", {"n": 1})
    later = utcnow() + timedelta(hours=1)
    await jobs.enqueue(acme.organization.oid, "test", {"n": 2}, run_at=later)
    results = await asyncio.gather(*(jobs.run_next(resources, {"test": handler}) for _ in range(4)))
    assert sorted(results) == [False, False, False, True]
    assert ran == [1]


async def test_dedupe_key(resources: Resources, acme: Org) -> None:
    org_id = acme.organization.oid
    for key, release in (("keep", False), ("reuse", True)):
        assert await jobs.enqueue(org_id, "test", dedupe_key=key, release_key=release)
        assert not await jobs.enqueue(org_id, "test", dedupe_key=key, release_key=release)
        assert await jobs.run_next(resources, {"test": do_nothing})
        assert await jobs.enqueue(org_id, "test", dedupe_key=key) is release


async def test_retries_then_fails(resources: Resources, acme: Org) -> None:
    async def handler(_: Resources, job: Job) -> None:
        raise RuntimeError("boom")

    await jobs.enqueue(acme.organization.oid, "test", max_attempts=2)
    await jobs.run_next(resources, {"test": handler})
    job = await the_job()
    assert (job.status, job.last_error) == (JobStatus.PENDING, "boom")
    assert job.run_at > utcnow()
    await Job.find_all().update({"$set": {"run_at": utcnow()}})
    await jobs.run_next(resources, {"test": handler})
    assert (await the_job()).status is JobStatus.FAILED


async def test_permanent_errors_are_not_retried(resources: Resources, acme: Org) -> None:
    async def handler(_: Resources, job: Job) -> None:
        raise jobs.PermanentJobError("no point")

    await jobs.enqueue(acme.organization.oid, "test")
    await jobs.run_next(resources, {"test": handler})
    assert (await the_job()).status is JobStatus.FAILED


async def test_a_dead_workers_job_is_taken_over(resources: Resources, acme: Org) -> None:
    await jobs.enqueue(acme.organization.oid, "test")
    abandoned = await jobs.claim()
    assert abandoned is not None
    assert await jobs.claim() is None
    await Job.find_all().update({"$set": {"lease_until": utcnow() - timedelta(seconds=1)}})
    taken = await jobs.claim()
    assert taken is not None and taken.id == abandoned.id and taken.attempts == 2

    # The first worker wakes up late. It must not be able to finish the job.
    await jobs.run(resources, abandoned, {"test": do_nothing})
    assert (await the_job()).status is JobStatus.RUNNING


async def test_losing_the_lease_stops_the_work(
    resources: Resources, acme: Org, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(jobs, "LEASE", timedelta(milliseconds=150))
    finished = False

    async def handler(_: Resources, job: Job) -> None:
        nonlocal finished
        await Job.find_all().update({"$set": {"lease_token": "someone else"}})
        await asyncio.sleep(5)
        finished = True

    await jobs.enqueue(acme.organization.oid, "test")
    await asyncio.wait_for(jobs.run_next(resources, {"test": handler}), timeout=3)
    assert not finished
