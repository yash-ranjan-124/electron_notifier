import asyncio
from datetime import UTC, datetime

import pytest
from pydantic import ValidationError

from app.channels.email import SmtpMailer
from app.core.config import Settings
from app.services.events import local_to_utc


def test_production_refuses_the_development_secret() -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        Settings(environment="production", _env_file=None)  # type: ignore[call-arg]


@pytest.mark.parametrize(
    ("local", "utc"),
    [
        (datetime(2027, 1, 15, 9), datetime(2027, 1, 15, 9, tzinfo=UTC)),
        (datetime(2027, 7, 15, 9), datetime(2027, 7, 15, 8, tzinfo=UTC)),
        # 01:30 happens twice when clocks go back; the first one is used.
        (datetime(2027, 10, 31, 1, 30), datetime(2027, 10, 31, 0, 30, tzinfo=UTC)),
    ],
)
def test_local_time_follows_daylight_saving(local: datetime, utc: datetime) -> None:
    assert local_to_utc(local, "Europe/London") == utc


def test_skipped_local_time_is_rejected() -> None:
    with pytest.raises(ValueError, match="does not exist"):
        local_to_utc(datetime(2027, 3, 28, 1, 30), "Europe/London")


async def test_long_unsubscribe_links_are_readable_by_mail_programs() -> None:
    received: list[bytes] = []

    async def smtp_server(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        writer.write(b"220 test\r\n")
        while line := await reader.readline():
            received.append(line)
            if line.startswith(b"DATA"):
                writer.write(b"354 go\r\n")
                received.append(await reader.readuntil(b"\r\n.\r\n"))
            writer.write(b"250 ok\r\n")
        writer.close()

    link = f"<https://events.example.com/api/v1/unsubscribe/{'x' * 200}>"
    async with await asyncio.start_server(smtp_server, "127.0.0.1", 0) as server:
        port = server.sockets[0].getsockname()[1]
        mailer = SmtpMailer(Settings(smtp_host="127.0.0.1", smtp_port=port))
        await mailer.send("b@example.com", "Café", "Hi", "<p>Hi</p>", {"List-Unsubscribe": link})
    sent = b"".join(received)
    assert b"MAIL FROM:<events@example.com>" in sent
    assert b"RCPT TO:<b@example.com>" in sent
    assert f"List-Unsubscribe: {link}\r\n".encode() in sent
