"""Decides who an event is for."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from typing import Any, Self

from beanie import PydanticObjectId

from app.models.event import Audience, EventResponse, Response
from app.models.notification import Basis, Preferences
from app.models.tag import Tag, tag_key
from app.models.user import User

BATCH_SIZE = 500


@dataclass(frozen=True)
class Recipient:
    user: User
    tags: list[str]  # the person's tags that led to it
    preferences: Preferences
    basis: Basis = Basis.TAGS


class Matcher:
    """Compares one event with people. The feed and the announcement both use it."""

    def __init__(self, tags: list[Tag], event_tags: list[str], audience: Audience) -> None:
        keys = {tag_key(name): name for name in event_tags}
        self.audience = audience
        self.names = {tag.oid: tag.name for tag in tags if not keys.keys().isdisjoint(tag.keys)}
        known = {key for tag in tags for key in tag.keys}
        self.unknown = [name for key, name in keys.items() if key not in known]

    @classmethod
    async def load(
        cls, org_id: PydanticObjectId, event_tags: list[str], audience: Audience
    ) -> Self:
        keys = [tag_key(name) for name in event_tags]
        tags = await Tag.find({"org_id": org_id, "keys": {"$in": keys}}).to_list()
        return cls(tags, event_tags, audience)

    def match(self, user: User, muted: list[PydanticObjectId]) -> list[str] | None:
        """The tags in common, or None if the event is not for this person."""
        shared = self.shared_tags(user, muted)
        return None if self.audience.mode == "matching" and not shared else shared

    def shared_tags(self, user: User, muted: list[PydanticObjectId]) -> list[str] | None:
        """The tags in common, or None if a place limit or mute keeps the person out."""
        audience = self.audience
        if audience.departments and user.department not in audience.departments:
            return None
        if audience.locations and user.location not in audience.locations:
            return None
        wanted = self.names.keys() - set(muted)
        shared = wanted.intersection((*user.workday_tags, *user.self_tags))
        if self.names and not self.unknown and not wanted:
            return None  # they muted everything this event is about
        # A skill and an interest can have the same name.
        return sorted({self.names[tag_id] for tag_id in shared}, key=str.casefold)

    def query(self) -> dict[str, Any]:
        """Narrows the search; match() makes the decision."""
        query = self.place_query()
        if self.audience.mode == "matching":
            ids = {"$in": list(self.names)}
            query["$or"] = [{"workday_tags": ids}, {"self_tags": ids}]
        return query

    def place_query(self) -> dict[str, Any]:
        query: dict[str, Any] = {"active": True}
        if self.audience.departments:
            query["department"] = {"$in": self.audience.departments}
        if self.audience.locations:
            query["location"] = {"$in": self.audience.locations}
        return query


async def load_preferences(users: list[User]) -> dict[PydanticObjectId, Preferences]:
    saved = await Preferences.find({"user_id": {"$in": [user.oid for user in users]}}).to_list()
    found = {item.user_id: item for item in saved}
    return {
        user.oid: found.get(user.oid) or Preferences(org_id=user.org_id, user_id=user.oid)
        for user in users
    }


async def people_in_batches(
    org_id: PydanticObjectId, only: dict[str, Any]
) -> AsyncIterator[list[tuple[User, Preferences]]]:
    last: PydanticObjectId | None = None
    while True:
        after = {"_id": {"$gt": last}} if last else {}
        query = {"org_id": org_id, **only, **after}
        users = await User.find(query).sort("_id").limit(BATCH_SIZE).to_list()
        if not users:
            return
        last = users[-1].oid
        preferences = await load_preferences(users)
        yield [(user, preferences[user.oid]) for user in users]


async def matching_people(
    org_id: PydanticObjectId, matcher: Matcher
) -> AsyncIterator[list[Recipient]]:
    """Everyone an event is for, in batches."""
    async for people in people_in_batches(org_id, matcher.query()):
        batch = []
        for user, own in people:
            tags = matcher.match(user, own.muted_tags)
            if tags is not None:
                batch.append(Recipient(user, tags, own))
        if batch:
            yield batch


async def responders(
    event_id: PydanticObjectId, responses: frozenset[Response]
) -> AsyncIterator[list[Recipient]]:
    """People who answered an event with one of these responses, in batches."""
    last: PydanticObjectId | None = None
    wanted = [response.value for response in responses]
    while True:
        after = {"_id": {"$gt": last}} if last else {}
        query = {"event_id": event_id, "response": {"$in": wanted}, **after}
        found = await EventResponse.find(query).sort("_id").limit(BATCH_SIZE).to_list()
        if not found:
            return
        last = found[-1].oid
        ids = [item.user_id for item in found]
        users = await User.find({"_id": {"$in": ids}, "active": True}).to_list()
        preferences = await load_preferences(users)
        if users:
            yield [Recipient(user, [], preferences[user.oid]) for user in users]
