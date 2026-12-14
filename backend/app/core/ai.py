"""Talks to the local language model. Nothing here sends data outside our own servers."""

import json
import logging
from time import monotonic
from typing import Any, Protocol

from httpx2 import AsyncClient, HTTPError

from app.core.config import Settings

logger = logging.getLogger(__name__)

EMBED_SECONDS = 60
CHOOSE_SECONDS = 120  # the first request after a pause also loads the model
PAUSE_SECONDS = 30


class AiUnavailableError(Exception):
    """Callers must go on without AI."""


class Ai(Protocol):
    embed_model: str

    async def embed(self, texts: list[str]) -> list[list[float]]: ...

    async def choose(self, instructions: str, text: str, options: list[str]) -> list[str]:
        """Picks the options that suit the text. The answer may still hold anything."""
        ...


class OllamaAi:
    def __init__(self, settings: Settings, http: AsyncClient) -> None:
        self.url = settings.ollama_url.rstrip("/")
        self.embed_model = settings.ollama_embed_model
        self.chat_model = settings.ollama_chat_model
        self.http = http
        self.paused_until = 0.0

    async def embed(self, texts: list[str]) -> list[list[float]]:
        body = {"model": self.embed_model, "input": texts}
        answer = await self._post("/api/embed", body, EMBED_SECONDS)
        vectors = answer.get("embeddings")
        if not isinstance(vectors, list) or len(vectors) != len(texts):
            raise AiUnavailableError("The model returned the wrong number of vectors")
        return vectors

    async def choose(self, instructions: str, text: str, options: list[str]) -> list[str]:
        chosen = {"type": "array", "items": {"type": "string", "enum": options}, "maxItems": 5}
        body = {
            "model": self.chat_model,
            "messages": [
                {"role": "system", "content": instructions},
                {"role": "user", "content": text},
            ],
            "format": {"type": "object", "properties": {"chosen": chosen}, "required": ["chosen"]},
            "options": {"temperature": 0, "num_predict": 200},
            "stream": False,
            "think": False,
        }
        answer = await self._post("/api/chat", body, CHOOSE_SECONDS)
        try:
            names = json.loads(answer["message"]["content"])["chosen"]
            return [str(name) for name in names]
        except (KeyError, TypeError, ValueError) as exc:
            raise AiUnavailableError("The model's answer is not usable") from exc

    async def _post(self, path: str, body: dict[str, Any], seconds: int) -> dict[str, Any]:
        if not self.url:
            raise AiUnavailableError("AI is switched off")
        if monotonic() < self.paused_until:
            raise AiUnavailableError("AI failed a moment ago")
        try:
            response = await self.http.post(f"{self.url}{path}", json=body, timeout=seconds)
            response.raise_for_status()
            answer: dict[str, Any] = response.json()
            return answer
        except (HTTPError, ValueError) as exc:
            # Without a pause, every page would wait for the same timeout.
            self.paused_until = monotonic() + PAUSE_SECONDS
            logger.warning("AI is unavailable: %s: %s", type(exc).__name__, exc)
            raise AiUnavailableError(str(exc)) from exc
