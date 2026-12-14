from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.live import PATH as SOCKET_PATH
from app.api.live import create_socket_app
from app.api.v1 import (
    analytics,
    attendance,
    auth,
    categories,
    events,
    health,
    me,
    organizations,
    tags,
    timezones,
    tracking,
    unsubscribe,
    users,
    workday,
)
from app.core.config import Settings, get_settings
from app.core.resources import open_resources


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        async with open_resources(settings) as resources:
            await resources.init_models()
            app.state.resources = resources
            yield

    app = FastAPI(title="Event Notifier", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    v1 = APIRouter(prefix="/api/v1")
    modules = (
        health,
        auth,
        organizations,
        timezones,
        users,
        tags,
        workday,
        categories,
        events,
        attendance,
        analytics,
        me,
        tracking,
        unsubscribe,
    )
    for module in modules:
        v1.include_router(module.router)
    app.include_router(v1)
    app.mount(SOCKET_PATH, create_socket_app(settings))
    return app


app = create_app()
