"""LLM provider interface; the current client remains in src.llm.client."""

from typing import Protocol


class LLMProvider(Protocol):
    async def chat(self, messages: list[dict[str, str]]) -> str: ...
