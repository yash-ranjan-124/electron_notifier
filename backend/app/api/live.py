from http.cookies import SimpleCookie
from typing import Any

import socketio

from app.api.deps import ACCESS_COOKIE
from app.core.config import Settings
from app.core.live import redis_manager, user_room
from app.core.security import read_access_token
from app.services.auth import load_session

PATH = "/api/socket.io"


def create_socket_app(settings: Settings) -> Any:
    server = socketio.AsyncServer(
        async_mode="asgi",
        client_manager=redis_manager(settings, write_only=False),
        cors_allowed_origins=[settings.app_url.rstrip("/"), *settings.cors_origins],
        transports=["websocket"],  # long polling would need sticky load balancing
    )

    async def connect(sid: str, environ: dict[str, Any], auth: Any = None) -> None:
        # The room comes from the session, so nobody can listen to someone else's.
        cookie = SimpleCookie(environ.get("HTTP_COOKIE", "")).get(ACCESS_COOKIE)
        session_id = read_access_token(settings, cookie.value) if cookie else None
        user = await load_session(session_id) if session_id else None
        if user is None:
            raise socketio.exceptions.ConnectionRefusedError("Sign in to continue")
        await server.enter_room(sid, user_room(user.oid))

    server.on("connect", connect)
    return socketio.ASGIApp(server, socketio_path=PATH)
