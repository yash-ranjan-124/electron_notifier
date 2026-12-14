from pymongo import ASCENDING, IndexModel

from app.models.base import StoredDocument

KEEP_SECONDS = 180 * 24 * 3600


class TextVector(StoredDocument):
    """What a tag name or an event's text means to the model. Holds no text and no person."""

    key: str  # hash of the model's name and the text
    vector: bytes  # 32-bit floats

    class Settings:
        name = "text_vectors"
        indexes = [
            IndexModel([("key", ASCENDING)], unique=True),
            IndexModel([("created_at", ASCENDING)], expireAfterSeconds=KEEP_SECONDS),
        ]
