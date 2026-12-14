import json
from typing import Any

import jwt
import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from httpx2 import AsyncClient, MockTransport, Request, Response

from app.channels.base import DeliveryRefusedError, SubscriptionGoneError
from app.channels.web_push import (
    TemporaryPushError,
    WebPusher,
    check_subscription,
    decode,
    encode,
    encrypt,
    private_key,
    public_bytes,
)
from app.core.config import Settings

# The example in RFC 8291, section 5 and appendix A.
AUTH = "BTBZMqHH6r4Tts7J_aSIgg"
RECEIVER = "BCVxsr7N_eNgVRqvHtD0zTZsEc6-VV-JvLexhqUzORcxaOzi6-AYWXvTBHm4bjyPjs7Vd8pZGH6SRpkNtoIAiw4"
SENDER_PRIVATE = "yfWPiYE-n46HLnH0KqZOF1fJJU3MYrct3AELtAQ-oRw"
SALT = "DGv6ra1nlYgDCS1FRnbzlw"
ENCRYPTED = (
    "DGv6ra1nlYgDCS1FRnbzlwAAEABBBP4z9KsN6nGRTbVYI_c7VJSPQTBtkgcy27mlmlMoZIIg"
    "Dll6e3vCYLocInmYWAmS6TlzAC8wEqKK6PBru3jl7A_yl95bQpu6cVPTpK4Mqgkf1CXztLVB"
    "St2Ks3oZwbuwXPXLWyouBWLVWGNWQexSgSxsj_Qulcy4a-fN"
)
ENDPOINT = "https://fcm.googleapis.com/fcm/send/abc"


def test_encryption_matches_the_rfc_example() -> None:
    body = encrypt(
        b"When I grow up, I want to be a watermelon",
        RECEIVER,
        AUTH,
        salt=decode(SALT),
        sender=private_key(SENDER_PRIVATE),
    )
    assert encode(body) == ENCRYPTED


@pytest.mark.parametrize(
    ("endpoint", "allowed"),
    [
        (ENDPOINT, True),
        ("https://wns2-pn1p.notify.windows.com/w/?token=x", True),
        ("https://web.push.apple.com/x", True),
        ("http://fcm.googleapis.com/x", False),
        ("https://fcm.googleapis.com.evil.example/x", False),
        ("https://evilfcm.googleapis.com/x", False),
        ("https://user@fcm.googleapis.com/x", False),
        ("https://fcm.googleapis.com:6379/x", False),
        ("https://169.254.169.254/latest", False),
        ("https://localhost/x", False),
    ],
)
def test_only_known_push_services(endpoint: str, allowed: bool) -> None:
    if allowed:
        check_subscription(Settings(), endpoint, RECEIVER, AUTH)
    else:
        with pytest.raises(ValueError, match="not supported"):
            check_subscription(Settings(), endpoint, RECEIVER, AUTH)


@pytest.mark.parametrize(("p256dh", "auth"), [("AAAA", AUTH), ("", AUTH), (RECEIVER, "AAAA")])
def test_unusable_keys(p256dh: str, auth: str) -> None:
    with pytest.raises(ValueError):
        check_subscription(Settings(), ENDPOINT, p256dh, auth)


async def send(status: int, seen: list[Request]) -> None:
    def respond(request: Request) -> Response:
        seen.append(request)
        return Response(status)

    async with AsyncClient(transport=MockTransport(respond)) as http:
        pusher = WebPusher(Settings(), http)
        await pusher.send(ENDPOINT, RECEIVER, AUTH, {"title": "Hi"}, 60)


async def test_the_request_identifies_us() -> None:
    seen: list[Request] = []
    await send(201, seen)
    headers = seen[0].headers
    assert (headers["ttl"], headers["content-encoding"]) == ("60", "aes128gcm")
    token, key = headers["authorization"].removeprefix("vapid t=").split(", k=")
    public = ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decode(key))
    claims: dict[str, Any] = jwt.decode(
        token, public, algorithms=["ES256"], audience="https://fcm.googleapis.com"
    )
    assert claims["sub"].startswith("mailto:")
    assert json.dumps({"title": "Hi"}).encode() not in seen[0].content


@pytest.mark.parametrize(
    ("status", "error"),
    [
        (410, SubscriptionGoneError),
        (404, SubscriptionGoneError),
        (429, TemporaryPushError),
        (503, TemporaryPushError),
        (403, DeliveryRefusedError),
        (302, DeliveryRefusedError),
    ],
)
async def test_answers(status: int, error: type[Exception]) -> None:
    with pytest.raises(error):
        await send(status, [])


async def test_push_can_be_switched_off() -> None:
    async with AsyncClient() as http:
        assert WebPusher(Settings(vapid_private_key=""), http).public_key is None


def test_public_key_is_what_browsers_expect() -> None:
    assert encode(public_bytes(private_key(SENDER_PRIVATE))).startswith("BP4z9KsN6nGRTbVY")
