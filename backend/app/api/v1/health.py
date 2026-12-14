from fastapi import APIRouter, Request, Response, status
from pydantic import BaseModel

from app.core.resources import Resources

router = APIRouter(prefix="/health", tags=["health"])


class Readiness(BaseModel):
    ready: bool
    dependencies: dict[str, bool]


@router.get("/live")
async def live() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/ready")
async def ready(request: Request, response: Response) -> Readiness:
    resources: Resources = request.app.state.resources
    dependencies = await resources.check()
    is_ready = all(dependencies.values())
    if not is_ready:
        response.status_code = status.HTTP_503_SERVICE_UNAVAILABLE
    return Readiness(ready=is_ready, dependencies=dependencies)
