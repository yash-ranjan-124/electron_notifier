"""How well an event suits a person, from three signals:

overlap     tags the person and the event share
similarity  how close in meaning the person's other tags are (needs the local model)
history     what the person did with earlier events like this one

In tests only about half of the tags that the model found close were right. So similarity
orders people and fills their own "For you" list, but alone never sends anyone a message.
The exception is the few people an event is tried out on.

Group membership only counts as an exact tag. Guessing from it could expose something private.
"""

import math
from collections import defaultdict
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, Self

import numpy as np
from beanie import PydanticObjectId

from app.core.ai import Ai
from app.models.base import utcnow
from app.models.event import Attendance, Audience, Event, EventResponse, EventStatus, Response
from app.models.notification import Basis, EngagementEvent, EngagementType
from app.models.tag import Tag, TagKind, tag_key
from app.models.user import User
from app.recommender import vectors as v
from app.recommender.vectors import closeness, event_text, find_vectors, tag_text
from app.services.audience import BATCH_SIZE, Matcher, Recipient, people_in_batches

# Starting values, checked with app.recommender.evaluate. Tune them on real data.
OVERLAP, SIMILARITY, HISTORY = 0.5, 0.3, 0.2
CLOSE = 0.05  # closeness from which a tag counts as related to an event
VERY_CLOSE = 0.12  # the most that counts
NEARLY = 0.02  # from here an event can be tried out on someone
TRY_OUT = 0.05  # extra people, as a share of the audience
ENOUGH_HISTORY = 0.4

PAST = timedelta(days=180)
HALF_LIFE_DAYS = 90
MAX_PAST_EVENTS = 500
ATTENDED, WENT, LIKED, OPENED = 1.0, 0.7, 0.5, 0.2
SAME_CATEGORY = 0.3


@dataclass(frozen=True)
class Subject:
    """An event, saved or still being written."""

    title: str
    description: str
    tags: list[str]
    audience: Audience
    category_id: PydanticObjectId | None = None

    @classmethod
    def of(cls, event: Event) -> Self:
        return cls(event.title, event.description, event.tags, event.audience, event.category_id)


@dataclass(frozen=True)
class Match:
    score: float  # 0 to 1
    basis: Basis | None  # None: nothing speaks for it
    tags: list[str]  # the person's tags behind it
    nearest: float = 0.0  # closeness of the person's nearest tag


class Scorer:
    """One event, ready to be compared with people."""

    def __init__(
        self,
        matcher: Matcher,
        topic: Subject,
        closeness: dict[PydanticObjectId, float] | None,
        history: dict[PydanticObjectId, float],
        names: dict[PydanticObjectId, str],
    ) -> None:
        self.matcher = matcher
        self.topic = topic
        self.closeness = closeness  # by tag; None without the model
        self.history = history  # by person, 0 to 1
        self.names = names

    def score(self, user: User, muted: list[PydanticObjectId]) -> Match | None:
        """None if the rules keep this person out. Those always win over any score."""
        shared = self.matcher.shared_tags(user, muted)
        if shared is None:
            return None
        overlap = min(1.0, len(shared) / max(1, len(self.topic.tags)))
        history = self.history.get(user.oid, 0.0)
        own = {*user.workday_tags, *user.self_tags} - set(muted)
        near = sorted(((self._closeness(tag), tag) for tag in own), reverse=True)
        nearest = near[0][0] if near else 0.0
        similarity = min(1.0, max(0.0, nearest / VERY_CLOSE))
        if self.closeness is None:
            score = (1 - HISTORY) * overlap + HISTORY * history
        else:
            score = OVERLAP * overlap + SIMILARITY * similarity + HISTORY * history

        if shared:
            return Match(score, Basis.TAGS, shared, nearest)
        if history >= ENOUGH_HISTORY:
            return Match(score, Basis.HISTORY, [], nearest)
        if nearest >= CLOSE:
            close = [self.names[tag] for value, tag in near if value >= CLOSE]
            return Match(score, Basis.RELATED, list(dict.fromkeys(close))[:2], nearest)
        return Match(score, None, [], nearest)

    def _closeness(self, tag: PydanticObjectId) -> float:
        return (self.closeness or {}).get(tag, 0.0)


def _likeness(past: Event, topic: Subject, canonical: dict[str, str]) -> float:
    """How much two events have in common, 0 to 1."""
    one, other = (
        {canonical.get(tag_key(tag), tag_key(tag)) for tag in tags}
        for tags in (past.tags, topic.tags)
    )
    shared = len(one & other) / len(one | other) if one & other else 0.0
    same = past.category_id is not None and past.category_id == topic.category_id
    return max(shared, SAME_CATEGORY if same else 0.0)


async def _actions(
    past: list[PydanticObjectId], user_id: PydanticObjectId | None
) -> dict[tuple[PydanticObjectId, PydanticObjectId], float]:
    """The strongest thing each person did with each event."""
    query: dict[str, Any] = {"event_id": {"$in": past}}
    sources: list[tuple[Any, dict[str, Any], float]] = [
        (EventResponse, {"response": Response.INTERESTED.value}, LIKED),
        (EventResponse, {"response": Response.GOING.value}, WENT),
        (Attendance, {}, ATTENDED),
    ]
    if user_id is not None:
        query["user_id"] = user_id
        # Only for someone's own list. In an announcement it could show managers who clicked.
        clicks = {"type": EngagementType.CLICK.value, "suspected_bot": False}
        sources.insert(0, (EngagementEvent, clicks, OPENED))
    found: dict[tuple[PydanticObjectId, PydanticObjectId], float] = {}
    for model, only, weight in sources:
        rows = model.get_pymongo_collection().find(
            {**query, **only}, {"_id": 0, "event_id": 1, "user_id": 1}
        )
        async for row in rows:
            found[row["event_id"], row["user_id"]] = weight
    return found


async def _histories(
    org_id: PydanticObjectId,
    topics: list[Subject],
    canonical: dict[str, str],
    user_id: PydanticObjectId | None,
) -> list[dict[PydanticObjectId, float]]:
    """For each event, how much people liked similar ones."""
    now = utcnow()
    query = {
        "org_id": org_id,
        "status": {"$ne": EventStatus.CANCELLED},
        "ends_at": {"$gt": now - PAST, "$lte": now},
    }
    past = await Event.find(query).sort("-ends_at").limit(MAX_PAST_EVENTS).to_list()
    likeness = [
        {event.oid: value for event in past if (value := _likeness(event, topic, canonical))}
        for topic in topics
    ]
    needed = {event_id for row in likeness for event_id in row}
    if not needed:
        return [{} for _ in topics]
    fading = {
        event.oid: 0.5 ** ((now - event.ends_at).total_seconds() / 86400 / HALF_LIFE_DAYS)
        for event in past
    }
    by_event = defaultdict(list)
    for (event_id, person), weight in (await _actions(list(needed), user_id)).items():
        by_event[event_id].append((person, weight * fading[event_id]))
    result = []
    for row in likeness:
        sums: dict[PydanticObjectId, float] = defaultdict(float)
        for event_id, alike in row.items():
            for person, weight in by_event[event_id]:
                sums[person] += weight * alike
        result.append({person: 1 - math.exp(-value) for person, value in sums.items()})
    return result


async def load_scorers(
    ai: Ai,
    org_id: PydanticObjectId,
    topics: list[Subject],
    *,
    user: User | None = None,
    ask: bool = True,
) -> list[Scorer]:
    """One for each event. With a user, only that person can be scored.

    ask=False never waits for the model and uses the vectors that are there.
    """
    tags = await Tag.find({"org_id": org_id}).to_list()
    canonical = {key: tag_key(tag.name) for tag in tags for key in tag.keys}
    names = {tag.oid: tag.name for tag in tags}
    comparable = [tag for tag in tags if tag.kind is not TagKind.GROUP]
    texts = {tag_text(tag.name) for tag in comparable}
    texts |= {event_text(topic.title, topic.description) for topic in topics}
    vectors = await find_vectors(ai, sorted(texts), ask=ask)
    histories = await _histories(org_id, topics, canonical, user.oid if user else None)

    comparable = [tag for tag in comparable if tag_text(tag.name) in vectors]
    scorers = []
    for topic, history in zip(topics, histories, strict=True):
        about = vectors.get(event_text(topic.title, topic.description))
        near = None
        if about is not None and len(comparable) >= v.MIN_TAGS:
            rows = np.stack([vectors[tag_text(tag.name)] for tag in comparable])
            values = closeness(about, rows)
            near = {tag.oid: float(value) for tag, value in zip(comparable, values, strict=True)}
        matcher = Matcher(tags, topic.tags, topic.audience)
        scorers.append(Scorer(matcher, topic, near, history, names))
    return scorers


async def recommended_people(scorer: Scorer, org_id: PydanticObjectId) -> list[Recipient]:
    """People who share a tag or liked similar events, best first, plus a few to try it out on.

    Without those few, people would only ever hear about what they already like.
    """
    chosen: list[tuple[float, Recipient]] = []
    nearly: list[tuple[float, Recipient]] = []
    async for batch in people_in_batches(org_id, scorer.matcher.place_query()):
        for user, own in batch:
            match = scorer.score(user, own.muted_tags)
            if match is None:
                continue
            if match.basis in (Basis.TAGS, Basis.HISTORY):
                person = Recipient(user, match.tags, own, match.basis)
                chosen.append((match.score, person))
            elif match.nearest >= NEARLY:
                nearly.append((match.nearest, Recipient(user, [], own, Basis.EXPLORE)))
    chosen.sort(key=lambda item: (-item[0], item[1].user.oid))
    nearly.sort(key=lambda item: (-item[0], item[1].user.oid))
    extra = round(len(chosen) * TRY_OUT)
    return [person for _, person in chosen + nearly[:extra]]


async def announcement_batches(ai: Ai, event: Event) -> AsyncIterator[list[Recipient]]:
    [scorer] = await load_scorers(ai, event.org_id, [Subject.of(event)])
    people = await recommended_people(scorer, event.org_id)
    for start in range(0, len(people), BATCH_SIZE):
        yield people[start : start + BATCH_SIZE]
