from enum import StrEnum

from pymongo import ASCENDING, IndexModel

from app.models.base import TenantDocument


class TagKind(StrEnum):
    SKILL = "skill"
    INTEREST = "interest"
    GROUP = "group"


def tag_key(name: str) -> str:
    return " ".join(name.split()).casefold()


class Tag(TenantDocument):
    kind: TagKind
    name: str
    aliases: list[str] = []
    keys: list[str]  # tag_key of the name and every alias; no two tags of a kind may share one

    class Settings:
        name = "tags"
        indexes = [
            IndexModel(
                [("org_id", ASCENDING), ("kind", ASCENDING), ("keys", ASCENDING)], unique=True
            )
        ]
