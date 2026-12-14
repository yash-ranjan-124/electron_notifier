import hashlib
import hmac
import json
import re
from base64 import b64encode
from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
from fastapi import FastAPI
from pydantic import SecretStr

from app.core.resources import Resources
from app.models.base import utcnow
from app.models.notification import (
    Delivery,
    DeliveryStatus,
    EngagementEvent,
    Notification,
    Preferences,
)
from app.models.user import User
from tests.conftest import Browser, FakeMailer, FakePusher, Org, new_browser, sign_in
from tests.test_notifications import ANN, people, publish, subscribe, work

pytestmark = pytest.mark.integration

__all__ = ["people"]  # a fixture


@pytest.fixture(autouse=True)
def show_small_groups(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.services.analytics.MIN_GROUP", 1)


EDGE = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Edg/140.0"}


async def delivered(ago: timedelta = timedelta(minutes=5)) -> Delivery:
    await Delivery.find_all().update({"$set": {"finished_at": utcnow() - ago}})
    delivery = await Delivery.find_one()
    assert delivery is not None
    return delivery


async def clicks() -> list[tuple[str, bool]]:
    found = await EngagementEvent.find({"type": "click"}).to_list()
    return sorted((str(item.channel), item.suspected_bot) for item in found)


# --- Clicks ---


async def test_email_clicks(
    running_app: FastAPI,
    resources: Resources,
    admin: Browser,
    mailer: FakeMailer,
    people: dict[str, User],
) -> None:
    event = await publish(admin)
    await work(resources)
    match = re.search(r"http://test/api/v1(/t/\S+)", mailer.sent[0][2])
    assert match
    link = match.group(1)
    nobody = new_browser(running_app)

    # A scanner opens the link the moment it arrives, then one that names itself.
    await nobody.get(link, headers=EDGE)
    await delivered()
    await nobody.get(link, headers={"User-Agent": "Proofpoint URL Defense"})
    assert await clicks() == [("email", True)]
    activity = f"/events/{event['id']}/activity"
    assert (await admin.get(activity)).json()["clicked"] == 0

    for _ in range(2):
        response = await nobody.get(link, headers=EDGE)
        assert response.status_code == 303
        assert response.headers["location"] == f"http://test/events/{event['id']}?org=acme"
    assert await clicks() == [("email", False), ("email", True)]
    assert (await admin.get(activity)).json()["clicked"] == 1

    broken = await nobody.get(f"{link}x", headers=EDGE)
    assert broken.headers["location"] == "http://test"
    # A link for one purpose does not work for another.
    unsubscribe = mailer.token()
    assert (await nobody.get(f"/t/{unsubscribe}")).headers["location"] == "http://test"
    assert (await nobody.post(link.replace("/t/", "/unsubscribe/"))).status_code == 404


async def test_push_and_in_app_clicks(
    running_app: FastAPI,
    resources: Resources,
    admin: Browser,
    acme: Org,
    pusher: FakePusher,
    people: dict[str, User],
) -> None:
    await subscribe(people[ANN], "browser")
    event = await publish(admin)
    await work(resources)
    track = pusher.sent[0][1]["track"].removeprefix("/api/v1")
    assert (await new_browser(running_app).post(track)).status_code == 204
    ann = await sign_in(running_app, acme, ANN)
    notification = await Notification.find_one()
    assert notification is not None
    await ann.post(f"/me/notifications/{notification.id}/read")
    assert await clicks() == [("in_app", False), ("push", False)]
    # One person, however many ways they got there.
    assert (await admin.get(f"/events/{event['id']}/activity")).json()["clicked"] == 1


# --- Reports from email providers ---

SIGNING_KEY = "mailgun-test-key"


@pytest.fixture
def sendgrid_key(resources: Resources) -> Iterator[ec.EllipticCurvePrivateKey]:
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(Encoding.DER, PublicFormat.SubjectPublicKeyInfo)
    settings = resources.settings
    resources.settings = settings.model_copy(
        update={
            "sendgrid_public_key": b64encode(public).decode(),
            "mailgun_signing_key": SecretStr(SIGNING_KEY),
        }
    )
    yield key
    resources.settings = settings


def sendgrid(key: ec.EllipticCurvePrivateKey, *events: dict[str, Any]) -> dict[str, Any]:
    body = json.dumps(events).encode()
    signature = key.sign(b"1700000000" + body, ec.ECDSA(SHA256()))
    return {
        "content": body,
        "headers": {
            "X-Twilio-Email-Event-Webhook-Timestamp": "1700000000",
            "X-Twilio-Email-Event-Webhook-Signature": b64encode(signature).decode(),
        },
    }


def mailgun(event: dict[str, Any], key: str = SIGNING_KEY) -> dict[str, Any]:
    digest = hmac.new(key.encode(), b"1700000000token", hashlib.sha256).hexdigest()
    signature = {"timestamp": "1700000000", "token": "token", "signature": digest}
    return {"json": {"signature": signature, "event-data": event}}


def mailgun_failure(delivery: Delivery, message: str) -> dict[str, Any]:
    return {
        "event": "failed",
        "severity": "permanent",
        "reason": "bounce",
        "recipient": ANN,
        "message": {"headers": {"message-id": f"{delivery.oid}@example.com"}},
        "delivery-status": {"code": 550, "message": message},
    }


async def stored() -> tuple[Delivery, User]:
    delivery, user = await Delivery.find_one(), await User.find_one({"email": ANN})
    assert delivery and user
    return delivery, user


async def test_sendgrid_bounces(
    running_app: FastAPI,
    resources: Resources,
    admin: Browser,
    mailer: FakeMailer,
    people: dict[str, User],
    sendgrid_key: ec.EllipticCurvePrivateKey,
) -> None:
    await publish(admin)
    await work(resources)
    delivery = await delivered()
    assert mailer.headers[0]["Message-ID"] == f"<{delivery.oid}@example.com>"
    bounce = {
        "email": ANN.upper(),
        "event": "bounce",
        "type": "blocked",
        "smtp-id": f"<{delivery.oid}@example.com>",
        "reason": "try later",
    }
    nobody = new_browser(running_app)
    url = "/webhooks/email/sendgrid"
    opened = {"email": ANN, "event": "open"}
    ok = await nobody.post(url, **sendgrid(sendgrid_key, opened, bounce))
    assert ok.status_code == 204
    assert (await stored())[0].status is DeliveryStatus.SENT

    hard = {**bounce, "type": "bounce", "bounce_classification": "Invalid Address"}
    for _ in range(2):
        assert (await nobody.post(url, **sendgrid(sendgrid_key, hard))).status_code == 204
    delivery, user = await stored()
    assert (delivery.status, delivery.detail) == (DeliveryStatus.FAILED, "Bounced: try later")
    assert user.bounced_email == ANN


async def test_a_bounce_without_our_message_id(
    running_app: FastAPI,
    people: dict[str, User],
    sendgrid_key: ec.EllipticCurvePrivateKey,
) -> None:
    hard = {
        "email": ANN,
        "event": "bounce",
        "type": "bounce",
        "bounce_classification": "Invalid Address",
        "smtp-id": "<14c5d75ce93.dfd.64b469@ismtpd-555>",
    }
    complaint = {"email": ANN, "event": "spamreport", "smtp-id": ""}
    nobody = new_browser(running_app)
    await nobody.post("/webhooks/email/sendgrid", **sendgrid(sendgrid_key, hard, complaint))
    user = await User.find_one({"email": ANN})
    preferences = await Preferences.find_one({"user_id": people[ANN].oid})
    assert user is not None and user.bounced_email == ANN
    assert preferences is not None and len(preferences.email_off) == 3


async def test_mailgun_reports(
    running_app: FastAPI,
    resources: Resources,
    admin: Browser,
    mailer: FakeMailer,
    people: dict[str, User],
    sendgrid_key: ec.EllipticCurvePrivateKey,
) -> None:
    await publish(admin)
    await work(resources)
    delivery = await delivered()
    nobody = new_browser(running_app)
    url = "/webhooks/email/mailgun"
    # Refused as spam: this message failed, but the address is fine.
    await nobody.post(url, **mailgun(mailgun_failure(delivery, "5.7.1 looks like spam")))
    delivery, user = await stored()
    assert (delivery.status, user.bounced_email) == (DeliveryStatus.FAILED, None)
    await nobody.post(url, **mailgun(mailgun_failure(delivery, "5.1.1 no such user")))
    assert (await stored())[1].bounced_email == ANN

    complaint = {**mailgun_failure(delivery, ""), "event": "complained"}
    for _ in range(2):
        assert (await nobody.post(url, **mailgun(complaint))).status_code == 204
    preferences = await Preferences.find_one()
    assert preferences is not None and len(preferences.email_off) == 3
    assert await EngagementEvent.find({"type": "unsubscribe"}).count() == 1


async def test_reports_must_be_signed(
    running_app: FastAPI,
    people: dict[str, User],
    sendgrid_key: ec.EllipticCurvePrivateKey,
) -> None:
    nobody = new_browser(running_app)
    other_key = ec.generate_private_key(ec.SECP256R1())
    event = {"email": ANN, "event": "spamreport"}
    tampered = sendgrid(sendgrid_key, event) | {"content": b"[]"}
    url = "/webhooks/email/sendgrid"
    for request in (sendgrid(other_key, event), tampered, {"json": [event]}):
        assert (await nobody.post(url, **request)).status_code == 403
    url = "/webhooks/email/mailgun"
    for request in (mailgun(event, key="guess"), {"json": []}, {"content": b"hello"}):
        assert (await nobody.post(url, **request)).status_code == 403
    assert await Preferences.count() == 0


async def test_unconfigured_providers_do_not_exist(running_app: FastAPI, acme: Org) -> None:
    nobody = new_browser(running_app)
    for provider in ("sendgrid", "mailgun", "other"):
        response = await nobody.post(f"/webhooks/email/{provider}", json=[])
        assert response.status_code == 404
