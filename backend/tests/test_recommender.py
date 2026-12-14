from collections.abc import Iterator
from datetime import timedelta
from typing import Any

import pytest
from fastapi import FastAPI
from httpx2 import AsyncClient, MockTransport, Request, Response

from app.core.ai import AiUnavailableError, OllamaAi
from app.core.config import Settings
from app.core.resources import Resources
from app.models.base import utcnow
from app.models.event import Attendance, CheckInMethod, EventStatus
from app.models.notification import Notification
from app.models.recommendation import TextVector
from app.models.tag import Tag, TagKind
from app.models.user import Role, User
from app.recommender import vectors
from app.recommender.suggest import suggest_tags
from app.recommender.vectors import prepare_vectors
from tests.conftest import Browser, FakeMailer, Org, make_user, sign_in
from tests.test_analytics import add_event, add_person
from tests.test_notifications import change, publish, work

pytestmark = pytest.mark.integration

TAGS = ["Python", "SQL", "Chess", "Yoga", "Cooking", "Music", "Audit", "Hiking", "SEO"]
# Texts with a word of the same group point the same way.
GROUPS = [["python", "sql", "pandas"], *([tag.lower()] for tag in TAGS[2:])]


class FakeAi:
    embed_model = "fake"

    def __init__(self) -> None:
        self.texts: list[str] = []
        self.answer: list[str] | None = []
        self.down = False

    async def embed(self, texts: list[str]) -> list[list[float]]:
        if self.down:
            raise AiUnavailableError
        self.texts += texts
        return [
            [0.2, *(float(any(word in text.lower() for word in group)) for group in GROUPS)]
            for text in texts
        ]

    async def choose(self, instructions: str, text: str, options: list[str]) -> list[str]:
        if self.down or self.answer is None:
            raise AiUnavailableError
        return self.answer


@pytest.fixture
def ai(resources: Resources) -> Iterator[FakeAi]:
    original, fake = resources.ai, FakeAi()
    resources.ai = fake
    vectors._remembered.clear()
    yield fake
    resources.ai = original
    vectors._remembered.clear()


@pytest.fixture
async def people(acme: Org) -> dict[str, User]:
    """Pia knows Python, Sam SQL, Ed has the group New Parents and Yoga, Hal likes Hiking."""
    org_id = acme.organization.oid
    ids = {}
    for name in [*TAGS, "Python parents"]:
        kind = TagKind.GROUP if "parents" in name else TagKind.SKILL
        tag = Tag(org_id=org_id, kind=kind, name=name, keys=[name.casefold()])
        await tag.insert()
        ids[name] = tag.oid
    found = {}
    for name, tags in {
        "pia": ["Python"],
        "sam": ["SQL"],
        "ed": ["Python parents", "Yoga"],
        "hal": ["Hiking"],
    }.items():
        found[name] = await make_user(acme, Role.EMPLOYEE, f"{name}@example.com")
        await change(found[name], workday_tags=[ids[tag] for tag in tags])
    return found


RECOMMENDED: dict[str, Any] = {"audience": {"mode": "recommended"}, "tags": ["Python"]}


async def liked_python_before(org: Org, user: User) -> None:
    past = await add_event(org, "Earlier", utcnow() - timedelta(days=10), tags=["python"])
    await Attendance(
        org_id=org.organization.oid,
        event_id=past.oid,
        user_id=user.oid,
        method=CheckInMethod.CODE,
    ).insert()


# --- Announcements ---


async def test_recommended_audience(
    resources: Resources,
    admin: Browser,
    acme: Org,
    mailer: FakeMailer,
    people: dict[str, User],
    ai: FakeAi,
) -> None:
    await liked_python_before(acme, people["hal"])
    body = {"title": "Pandas", **RECOMMENDED}
    preview = (await admin.post("/events/audience-preview", json=body)).json()
    # Sam's SQL is related, but the model's guess alone sends nobody a message.
    assert [(person["name"], person["basis"]) for person in preview["sample"]] == [
        ("pia", "tags"),
        ("hal", "history"),
    ]
    assert (preview["count"], preview["without_ai"]) == (2, False)

    await publish(admin, title="Pandas", **RECOMMENDED)
    await work(resources)
    texts = {to: text for to, _, text in mailer.sent}
    assert set(texts) == {"pia@example.com", "hal@example.com"}
    assert "Matches your profile: Python." in texts["pia@example.com"]
    assert "Similar to events you responded to or went to." in texts["hal@example.com"]


async def test_publishing_works_without_ai(
    resources: Resources,
    admin: Browser,
    acme: Org,
    mailer: FakeMailer,
    people: dict[str, User],
    ai: FakeAi,
) -> None:
    ai.down = True
    preview = (await admin.post("/events/audience-preview", json=RECOMMENDED)).json()
    assert (preview["count"], preview["without_ai"]) == (1, True)
    await publish(admin, **RECOMMENDED)
    await work(resources)
    assert [to for to, _, _ in mailer.sent] == ["pia@example.com"]


async def test_a_few_people_are_tried_out(
    resources: Resources,
    admin: Browser,
    mailer: FakeMailer,
    people: dict[str, User],
    ai: FakeAi,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("app.recommender.scoring.TRY_OUT", 1.0)
    await publish(admin, title="Pandas", **RECOMMENDED)
    await work(resources)
    # One for Pia's one. Sam is the nearest; Ed's group must not give them away.
    found = await Notification.find_all().to_list()
    assert {(item.user_id, item.basis.value) for item in found} == {
        (people["pia"].oid, "tags"),
        (people["sam"].oid, "explore"),
    }
    assert (
        "outside your usual interests"
        in dict((to, text) for to, _, text in mailer.sent)["sam@example.com"]
    )
    assert not any("parents" in text for text in ai.texts)


async def test_limits_and_mutes_win_over_scores(
    running_app: FastAPI,
    admin: Browser,
    acme: Org,
    people: dict[str, User],
    ai: FakeAi,
) -> None:
    python = await Tag.find_one({"name": "Python"})
    assert python
    for name in ("pia", "hal"):
        await liked_python_before(acme, people[name])
    await change(people["hal"], department="Sales")
    pia = await sign_in(running_app, acme, "pia@example.com")
    await pia.put("/me/preferences", json={"muted_tags": [str(python.oid)]})
    everywhere = (await admin.post("/events/audience-preview", json=RECOMMENDED)).json()
    assert [person["name"] for person in everywhere["sample"]] == ["hal"]
    limited = {"mode": "recommended", "departments": ["Finance"]}
    body = {**RECOMMENDED, "audience": limited}
    assert (await admin.post("/events/audience-preview", json=body)).json()["count"] == 0


# --- The feed ---


async def test_feed_is_ranked_and_explained(
    running_app: FastAPI,
    resources: Resources,
    admin: Browser,
    acme: Org,
    people: dict[str, User],
    ai: FakeAi,
) -> None:
    await publish(admin, days=2, title="Pandas", tags=["Python"])
    await publish(admin, days=3, title="Town hall", tags=[], audience={"mode": "everyone"})
    await publish(admin, days=9, title="Query clinic", tags=["SQL"])
    await publish(admin, days=1, title="Chess night", tags=["Chess"])
    sam = await sign_in(running_app, acme, "sam@example.com")

    async def feed() -> list[tuple[str, str | None, list[str]]]:
        items = (await sam.get("/me/events")).json()["items"]
        return [(item["title"], item["basis"], item["matching_tags"]) for item in items]

    # Pages do not wait for the model; until the worker has asked it, only tags count.
    assert await feed() == [("Query clinic", "tags", ["SQL"]), ("Town hall", None, [])]
    assert ai.texts == []
    await prepare_vectors(resources)
    asked = len(ai.texts)
    assert await feed() == [
        ("Query clinic", "tags", ["SQL"]),
        ("Pandas", "related", ["SQL"]),
        ("Town hall", None, []),
    ]
    await prepare_vectors(resources)
    vectors._remembered.clear()
    await prepare_vectors(resources)
    assert len(ai.texts) == asked  # each text is sent once
    assert await TextVector.count() == asked


async def test_own_clicks_count_only_in_the_feed(
    running_app: FastAPI,
    admin: Browser,
    acme: Org,
    people: dict[str, User],
    ai: FakeAi,
) -> None:
    for number in range(3):
        past = await add_event(acme, f"P{number}", utcnow() - timedelta(days=3), tags=["Python"])
        await add_person(past, people["hal"], "C")
    event = await publish(admin, **RECOMMENDED)
    hal = await sign_in(running_app, acme, "hal@example.com")
    assert [item["basis"] for item in (await hal.get("/me/events")).json()["items"]] == ["history"]
    assert (await hal.get(f"/me/events/{event['id']}")).json()["basis"] == "history"
    # Otherwise the sample would show managers who opened what.
    preview = (await admin.post("/events/audience-preview", json=RECOMMENDED)).json()
    assert [person["name"] for person in preview["sample"]] == ["pia"]


async def test_old_and_cancelled_events_do_not_count(
    running_app: FastAPI, admin: Browser, acme: Org, people: dict[str, User], ai: FakeAi
) -> None:
    for days, status in ((200, EventStatus.COMPLETED), (3, EventStatus.CANCELLED)):
        past = await add_event(
            acme, "Past", utcnow() - timedelta(days=days), tags=["Python"], status=status
        )
        await add_person(past, people["hal"], "GP")
    await publish(admin, **RECOMMENDED)
    hal = await sign_in(running_app, acme, "hal@example.com")
    assert (await hal.get("/me/events")).json()["total"] == 0


# --- Suggesting tags ---


async def test_suggested_tags_come_from_the_organizations_list(
    admin: Browser, rival: Browser, people: dict[str, User], ai: FakeAi
) -> None:
    async def suggest(browser: Browser, title: str) -> tuple[list[str], str]:
        response = await browser.post("/events/suggest-tags", json={"title": title})
        assert response.status_code == 200, response.text
        return response.json()["tags"], response.json()["source"]

    ai.answer = ["python", "Invented", "SQL", "Python", "Python parents"]
    assert await suggest(admin, "Pandas") == (["Python", "SQL"], "model")
    assert await suggest(rival, "Pandas") == ([], "words")

    ai.answer = None  # only the chat model is missing
    tags, source = await suggest(admin, "Pandas")
    assert (sorted(tags), source) == (["Python", "SQL"], "similar")

    ai.down = True
    vectors._remembered.clear()
    await TextVector.find_all().delete()
    assert await suggest(admin, "Chess, not cooking-free SEOs") == (["Chess", "Cooking"], "words")


async def test_only_managers_can_ask_for_tags(running_app: FastAPI, acme: Org) -> None:
    await make_user(acme, Role.EMPLOYEE, "emp@example.com")
    employee = await sign_in(running_app, acme, "emp@example.com")
    response = await employee.post("/events/suggest-tags", json={"title": "Pandas"})
    assert response.status_code == 403


async def test_no_tags_means_nothing_to_ask() -> None:
    assert await suggest_tags(FakeAi(), "Title", "", []) == ([], "words")


# --- Ollama ---


async def test_ollama_requests_and_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    requests: list[str] = []
    replies: list[Response] = []

    def reply(request: Request) -> Response:
        requests.append(request.url.path)
        return replies.pop(0)

    async with AsyncClient(transport=MockTransport(reply)) as http:
        ai = OllamaAi(Settings(ollama_url="http://ollama:11434"), http)
        replies.append(Response(200, json={"embeddings": [[1.0], [2.0]]}))
        assert await ai.embed(["a", "b"]) == [[1.0], [2.0]]
        replies.append(Response(200, json={"message": {"content": '{"chosen": ["a"]}'}}))
        assert await ai.choose("", "", ["a"]) == ["a"]
        replies.append(Response(200, json={"message": {"content": "Sure! Here"}}))
        with pytest.raises(AiUnavailableError):
            await ai.choose("", "", ["a"])
        replies.append(Response(500))
        with pytest.raises(AiUnavailableError):
            await ai.embed(["a"])
        # While it is down, nobody waits for it.
        with pytest.raises(AiUnavailableError):
            await ai.embed(["a"])
        assert requests == ["/api/embed", "/api/chat", "/api/chat", "/api/embed"]

        off = OllamaAi(Settings(ollama_url=""), http)
        with pytest.raises(AiUnavailableError):
            await off.embed(["a"])
