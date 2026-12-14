"""What texts mean, as vectors. Each text is sent to the model once and then remembered.

Only tag names and event texts are ever sent, never anything about a person.
"""

import asyncio
import hashlib
import logging
from typing import Any

import numpy as np
from numpy.typing import NDArray
from pymongo import UpdateOne

from app.core.ai import Ai, AiUnavailableError
from app.core.resources import Resources
from app.models.base import utcnow
from app.models.event import Event, EventStatus
from app.models.recommendation import TextVector
from app.models.tag import Tag, TagKind

logger = logging.getLogger(__name__)

type Vector = NDArray[np.float32]

BATCH = 64
MAX_TEXT = 2000
MAX_REMEMBERED = 5000
MIN_TAGS = 8  # with fewer there is no telling what is usual

# In this process; the database has them all.
_remembered: dict[str, Vector] = {}


# The best of the wordings tried with app.recommender.evaluate. nomic-embed-text was trained
# with such prefixes.
def event_text(title: str, description: str) -> str:
    return f"clustering: {title}. {description}"[:MAX_TEXT]


def tag_text(name: str) -> str:
    return f"clustering: an event about {name}"


def closeness(event: Vector, tags: NDArray[np.float32]) -> NDArray[np.float32]:
    """How much closer each tag (a row) is to the event than tags usually are, about -0.2 to 0.2.

    Plain cosines cannot be compared: some tags are near to every text, and some texts are
    near to every tag. So each tag's average nearness to the other tags is taken off first,
    and then the event's average.
    """
    count = len(tags)
    usual = (tags @ tags.sum(axis=0) - 1) / (count - 1)
    above = tags @ event - usual
    return np.asarray(above - above.mean(), dtype=np.float32)


def _key(ai: Ai, text: str) -> str:
    return hashlib.sha256(f"{ai.embed_model}\n{text}".encode()).hexdigest()


def _remember(key: str, vector: Vector) -> None:
    if len(_remembered) >= MAX_REMEMBERED:
        _remembered.clear()
    _remembered[key] = vector


async def find_vectors(ai: Ai, texts: list[str], *, ask: bool = True) -> dict[str, Vector]:
    """Unit vectors by text. Texts without one are left out: callers must do without.

    With ask=False the model is not used, so the caller never waits for it.
    """
    keys = {_key(ai, text): text for text in texts}
    found = {key: _remembered[key] for key in keys if key in _remembered}
    if missing := [key for key in keys if key not in found]:
        for item in await TextVector.find({"key": {"$in": missing}}).to_list():
            found[item.key] = np.frombuffer(item.vector, dtype=np.float32)
            _remember(item.key, found[item.key])
    missing = [key for key in keys if key not in found]
    if ask:
        for start in range(0, len(missing), BATCH):
            batch = missing[start : start + BATCH]
            try:
                fresh = await ai.embed([keys[key] for key in batch])
            except AiUnavailableError:
                break
            found.update(await _store(batch, fresh))
    return {keys[key]: vector for key, vector in found.items()}


async def _store(keys: list[str], raw: list[list[float]]) -> dict[str, Vector]:
    vectors: dict[str, Vector] = {}
    for key, values in zip(keys, raw, strict=True):
        vector = np.asarray(values, dtype=np.float32)
        length = float(np.linalg.norm(vector))
        if length > 0 and np.isfinite(length):
            vectors[key] = vector / length
            _remember(key, vectors[key])
    writes = [
        UpdateOne(
            {"key": key},
            {"$setOnInsert": {"vector": vector.tobytes(), "created_at": utcnow()}},
            upsert=True,
        )
        for key, vector in vectors.items()
    ]
    if writes:
        await TextVector.get_pymongo_collection().bulk_write(writes, ordered=False)
    return vectors


async def prepare_vectors(resources: Resources) -> None:
    """Run by the worker, so that pages find the vectors they need without waiting."""
    ahead: dict[str, Any] = {
        "status": EventStatus.PUBLISHED,
        "ends_at": {"$gt": utcnow()},
    }
    events = await Event.find(ahead).to_list()
    orgs = list({event.org_id for event in events})
    tags = await Tag.find({"org_id": {"$in": orgs}, "kind": {"$ne": TagKind.GROUP}}).to_list()
    texts = {event_text(event.title, event.description) for event in events}
    texts |= {tag_text(tag.name) for tag in tags}
    await find_vectors(resources.ai, sorted(texts))


async def prepare_forever(resources: Resources, seconds: float) -> None:
    while True:
        try:
            await prepare_vectors(resources)
        except Exception:
            logger.exception("Preparing recommendations failed")
        await asyncio.sleep(seconds)


def forget() -> None:
    """For tests."""
    _remembered.clear()
