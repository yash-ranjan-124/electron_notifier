"""Talks to a real server with plain Engine.IO frames: 40 connects, 44 refuses, 42 is an event."""

import asyncio
from collections.abc import AsyncIterator

import pytest
import uvicorn
from fastapi import FastAPI
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import InvalidStatus

from app.core.resources import Resources
from tests.conftest import ORIGIN, Org, sign_in

pytestmark = pytest.mark.integration


@pytest.fixture
async def address(running_app: FastAPI, resources: Resources) -> AsyncIterator[str]:
    config = uvicorn.Config(running_app, port=0, lifespan="off", log_level="warning")
    server = uvicorn.Server(config)
    task = asyncio.create_task(server.serve())
    while not server.started:  # noqa: ASYNC110
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    yield f"ws://127.0.0.1:{port}/api/socket.io/?EIO=4&transport=websocket"
    server.should_exit = True
    await task


async def handshake(socket: ClientConnection) -> str:
    assert str(await socket.recv()).startswith("0")
    await socket.send("40")
    return str(await socket.recv())


async def test_only_the_person_hears_about_their_news(
    running_app: FastAPI, resources: Resources, acme: Org, globex: Org, address: str
) -> None:
    async def open_tab(org: Org) -> ClientConnection:
        browser = await sign_in(running_app, org)
        cookie = f"access_token={browser.cookies['access_token']}"
        return await connect(address, origin=ORIGIN, additional_headers={"Cookie": cookie})

    async with await open_tab(acme) as mine, await open_tab(globex) as other:
        assert (await handshake(mine)).startswith("40")
        assert (await handshake(other)).startswith("40")
        await resources.live.changed([acme.admin.oid])
        assert await asyncio.wait_for(mine.recv(), 5) == '42["changed"]'
        with pytest.raises(TimeoutError):
            await asyncio.wait_for(other.recv(), 0.3)


async def test_signed_out_tabs_are_refused(address: str) -> None:
    async with connect(address, origin=ORIGIN) as socket:
        assert (await handshake(socket)).startswith("44")


async def test_other_sites_are_refused(address: str) -> None:
    with pytest.raises(InvalidStatus):
        async with connect(address, origin="https://evil.example"):
            pass
