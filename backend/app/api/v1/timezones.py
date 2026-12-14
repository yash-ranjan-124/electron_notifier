from functools import lru_cache
from importlib import resources

from fastapi import APIRouter

from app.api.deps import TenantDep

router = APIRouter(tags=["timezones"])


@lru_cache
def current_timezones() -> list[str]:
    """Current zone names. Browsers list outdated ones, such as Asia/Calcutta."""
    table = resources.files("tzdata").joinpath("zoneinfo/zone.tab").read_text("utf-8")
    rows = (line.split("\t") for line in table.splitlines() if not line.startswith("#"))
    return ["UTC", *sorted(row[2] for row in rows)]


@router.get("/timezones")
async def list_timezones(_: TenantDep) -> list[str]:
    return current_timezones()
